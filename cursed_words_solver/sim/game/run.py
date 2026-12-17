"""Full-run simulator: ``Game`` drives nodes and exposes a typed action API.

Phases (``Game.phase``):

- ``encounter``  submit / skip / reroll / place consumable / Twinkle Toes swap / sell /
                 reorder; ``michael_draft`` and ``forced_sell`` are encounter sub-states
- ``shop``       buy (sticker/stamp/tile) / hippo-feed / freeze / reroll / sell /
                 reorder / leave
- ``boss_draft`` pick one of the floor's bosses
- ``pin_reward`` upgrade the pin's left / right side (ID Card: both)
- ``done``       ``Game.won`` says how the run ended

Every rule comes from the decompiled game (see docs/game-research/sim-game.md).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from cursed_words_solver.sim.game import archetypes
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.challenges import (
    active_challenges,
    check_combination,
    forced_character,
    make_challenge,
    quest_class,
    set_active_challenges,
    starting_items,
    starting_tiles,
)
from cursed_words_solver.sim.game.core import KeyedRng, Rng, Tile
from cursed_words_solver.sim.game.encounter import Encounter, SubmitResult
from cursed_words_solver.sim.game.items import Item, make_item
from cursed_words_solver.sim.game.player import (
    ENCOUNTER_NODES,
    MICHAEL_STAGE,
    SHOP_NODES,
    Node,
    Player,
    character_rows,
    resolve_character,
)
from cursed_words_solver.sim.game.shop import Shop, can_sell, sell_item

class _DefaultUnlocked(frozenset):
    """Pickled by name: clones share the constant, so its iteration order never changes."""

    __slots__ = ()

    def __reduce__(self):
        return "DEFAULT_UNLOCKED"


DEFAULT_UNLOCKED = _DefaultUnlocked({
    "WetDennis", "NinaNix", "HayleyBayles", "SamGambit", "BonesTheDog", "Octacles",
    "NathaServo", "PrismaticBean", "SandySaguaro", "SockHead", "Spike",
    # DLC
    "BonesTheDog2", "Octacles2", "NinaNix2", "SamGambit2", "HayleyBayles2", "WetDennis2",
    "NathaServo2", "SandySaguaro2", "Spike2", "SockHead2", "PrismaticBean2",
})


@lru_cache(maxsize=1)
def _character_aliases() -> dict[str, str]:
    """Display names and nicknames of ``run_catalog.json`` -> game class. Markup in the DLC
    names (dice and zodiac glyphs, colour tags) makes the raw ``name`` unusable."""
    out: dict[str, str] = {}
    for cls, row in character_rows().items():
        for n in (cls, row.get("display_name") or "", *(row.get("aliases") or ())):
            out["".join(ch for ch in n.lower() if ch.isalnum())] = cls
    return out


def character_class(key: str) -> str:
    """Game class of a character from its class, display name ("Rodman 2"), nickname or pin."""
    cls = _character_aliases().get("".join(ch for ch in key.lower() if ch.isalnum()))
    return cls or resolve_character(key)


@dataclass
class RunConfig:
    character: str = "WetDennis"
    ascension: int = 0
    challenge: str | None = None
    seed: int | str = 0
    # Shop Advice starter item only appears before a character's first crown win.
    character_never_won: bool = False
    # Characters already unlocked: secret bosses only appear for locked ones.
    unlocked_characters: frozenset[str] = DEFAULT_UNLOCKED
    wordlist: Path | None = None
    # Target build for build-conditioned AI ("" = none, "Red" or "Red+Blue"; ``rl/targets.py``).
    # An AI input only: the simulation never reads it.
    target_build: str = ""
    # Keyed RNG (evals): the real game draws from ``core.KeyedRng(f"run|{seed}")`` instead of
    # ``Rng(seed)``, so every node entry / encounter setup / grid (and reroll) / shop stock (and
    # restock) / boss-draft and Michael-draft roll restarts from a sub-key of its position in the
    # run. Two policies on one keyed seed then see the same grid / shop wherever they reach the
    # same position (common random numbers past their first different action). Off = the game's
    # own single stream, bit-identical to before.
    keyed_rng: bool = False
    # Build-a-Quest: several quests at once, in selection order (``challenge`` alone may also
    # name several, joined with "+"). ``chaotic`` is the menu switch that lifts most exclusions.
    challenges: tuple[str, ...] = ()
    chaotic: bool = False
    # ``GameStatics.IsExcludingArchetypes``: a run meets 7 of the 12 archetypes (game default).
    exclude_archetypes: bool = True
    # The game's "disable DLC content" setting, as on a save without the DLC: base items, base
    # unlocks (5 archetypes, so none excluded), no DLC characters or quests.
    dlc_disabled: bool = False
    # Bulk unlocks of the save, in unlock order (None = all of them).
    bulk_unlocks: tuple[str, ...] | None = None

    def quests(self) -> tuple[str, ...]:
        """Game classes of the run's quests."""
        names = self.challenges or tuple(q for q in (self.challenge or "").split("+") if q.strip())
        return tuple(quest_class(q.strip()) for q in names)


@dataclass
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)


class _Words:
    """``Vocabulary.GetRandomWord`` over the game word list (lazy)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._by_len: dict[int, list[str]] | None = None

    def _load(self) -> dict[int, list[str]]:
        if self._by_len is None:
            from cursed_words_solver.config import resolve_wordlist

            path = self.path or resolve_wordlist(None)
            by_len: dict[int, list[str]] = {}
            try:
                with open(path, encoding="utf-8") as fh:
                    for line in fh:
                        w = line.strip().lower()
                        if w.isalpha():
                            by_len.setdefault(len(w), []).append(w)
            except OSError:
                pass
            self._by_len = by_len
        return self._by_len

    def random(self, rng: Rng, length: int) -> str | None:
        words = self._load().get(int(length))
        if not words:
            return None
        return words[rng.range(0, len(words))]


class Game:
    def __init__(self, config: RunConfig | None = None, **kw: Any) -> None:
        self.config = config or RunConfig(**kw)
        cfg = self.config
        self.rng = KeyedRng(f"run|{cfg.seed}") if cfg.keyed_rng else Rng(cfg.seed)
        names = cfg.quests()
        check_combination(names, chaotic=cfg.chaotic, dlc_disabled=cfg.dlc_disabled)
        quests = [make_challenge(q) for q in names]
        character = character_class(forced_character(quests) or cfg.character)
        if cfg.dlc_disabled and character_rows()[character].get("is_dlc"):
            raise ValueError(f"{character} needs the DLC")
        ascension = 0 if quests else int(cfg.ascension)
        self.player = Player(character, ascension, quests[0] if quests else None)
        self.player.run.dlc_disabled = cfg.dlc_disabled
        set_active_challenges(self.player.run, quests)
        self.words = _Words(cfg.wordlist)
        self.events: list[Event] = []
        self.encounter: Encounter | None = None
        self.shop: Shop | None = None
        self.won: bool | None = None
        self.end_reason = ""
        self._init_run()

    # -- setup ------------------------------------------------------------------

    def _init_run(self) -> None:
        """``GameStatics.InitialisePlayerForNewRun`` (a quest with its own character:
        ``EncounterController.Start``, same order) + ``GoToNextNodeAndGetSceneName``."""
        p, rng, run = self.player, self.rng, self.player.run
        quests = active_challenges(run)
        quest_names = {c.game_class for c in quests}
        # marks: no-ops on the game's own Rng; a keyed run (``RunConfig.keyed_rng``) pre-rolls
        # the starting items, every floor's boss draft (sub-key ("boss_drafts", 0); determinize
        # re-rolls under its own search key) and the challenge / crown setup from their own sub-keys
        rng.mark("run_setup", "items")
        p.set_character_items(rng)
        if "ColourSwap" in quest_names and p.pin is not None:
            # EncounterController.Start: a new pin, so the player holds no copy to take from
            pin, p.pin = p.pin, None
            pin.randomise_relevant_colours(p, rng)
            p.pin = pin
            run.available_colours = [C.RED, C.BLUE, C.VOID, C.SHINY, C.PURPLE, C.GOLD, C.WHITE, C.GREEN,
                                     C.CACTUS, C.PINK]
        rng.mark("boss_drafts", 0)
        run.generate_boss_drafts(rng, p)
        rng.mark("run_setup", "archetypes")
        archetypes.choose(run, p.character, rng, exclude=self.config.exclude_archetypes,
                          unlocks=self.config.bulk_unlocks)
        rng.mark("run_setup", "challenge")
        for t in starting_tiles(quests, rng):   # Player.PopulateInventoryFromChallenge
            p.add_tile(t)
        items, upgrades = starting_items(quests)
        for i, cls in enumerate(items):
            it = make_item(cls)
            it.selling_prevented = cls != "NestEgg"
            p.add_item(it, rng)
            for _ in range(upgrades[i] if i < len(upgrades) else 0):
                it.upgrade(0, rng=rng, player=p)
                it.times_upgraded += 1
        if run.asc(4):
            for _ in range(2):
                p.add_item(make_item("StampPadlock"), rng)
        if run.asc(6):
            for _ in range(2):
                p.add_item(make_item("StickerPadlock"), rng)
        if "DLCBeansUnlock" in quest_names and p.pin is not None:
            # EncounterController.Start at the first encounter: GlitchRelevantColours on the pin
            # (it has two components, so a held copy never matters); no RNG
            p.pin.relevant_colours = [C.GLITCH] * len(p.pin.relevant_colours)
        self._advance()

    def random_word(self, length: int) -> str | None:
        return self.words.random(self.rng, length)

    # -- node flow ---------------------------------------------------------------

    @property
    def phase(self) -> str:
        if self.won is not None:
            return "done"
        node = self.player.run.node
        if node in ENCOUNTER_NODES:
            return "encounter"
        if node in SHOP_NODES:
            return "shop"
        if node == Node.BOSS_DRAFT:
            return "boss_draft"
        if node == Node.BOSS_REWARD:
            return "pin_reward"
        return "done"

    def _advance(self) -> None:
        run = self.player.run
        self.rng.mark("leave", run.stage, run.node.name)   # no-op unless determinized (KeyedRng)
        node = run.advance(self.player, self.rng, set(self.config.unlocked_characters))
        self.rng.mark("node", run.stage, node.name)
        self.events.append(Event("node", {"stage": run.stage, "node": node.name}))
        self.encounter = None
        self.shop = None
        if node in ENCOUNTER_NODES:
            self.encounter = Encounter(self)
            self.encounter.start()
            if self.encounter.lost:
                self._end(False, self.encounter.lost_reason)
        elif node in SHOP_NODES:
            self.shop = Shop(self.player, self.rng, character_never_won=self.config.character_never_won)

    def _end(self, won: bool, reason: str) -> None:
        if not won and self.player.run.stage >= MICHAEL_STAGE:
            # Losing to Michael still wins the run: the game records the crown as beaten
            # when the fifth cursed boss falls (GoToNextSceneCoroutine), before Michael.
            won, reason = True, "michael_lost"
        self.won = won
        self.end_reason = reason
        self.events.append(Event("end", {"won": won, "reason": reason, "stage": self.player.run.stage}))

    def _after_encounter_action(self) -> None:
        enc = self.encounter
        if enc is None:
            return
        if enc.lost:
            self._end(False, enc.lost_reason or "out_of_grids")
        elif enc.run_won:
            self._end(True, "michael" if enc.michael is not None else "final_boss")
        elif enc.won:
            self._advance()

    # -- encounter actions -------------------------------------------------------------

    def submit(self, path: list[tuple[int, int]], words: list[str]) -> SubmitResult:
        enc = self._enc()
        res = enc.submit(path, words)
        self.events.append(Event("submit", {"words": res.words, "score": res.score, "remaining": res.remaining_target}))
        self._after_encounter_action()
        return res

    def skip(self) -> SubmitResult:
        res = self._enc().skip()
        self._after_encounter_action()
        return res

    def reroll_grid(self) -> bool:
        return self._enc().reroll()

    def place_consumable(self, rack_index: int, x: int, y: int) -> bool:
        return self._enc().place_consumable(rack_index, x, y)

    def twinkle_swap(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
        return self._enc().twinkle_swap(a, b)

    def choose_michael_boss(self, index: int) -> None:
        self._enc().choose_michael_draft(index)

    def _enc(self) -> Encounter:
        if self.encounter is None:
            raise RuntimeError(f"not in an encounter (phase {self.phase})")
        return self.encounter

    # -- shop actions ---------------------------------------------------------------

    def _shop(self) -> Shop:
        if self.shop is None:
            raise RuntimeError(f"not in a shop (phase {self.phase})")
        return self.shop

    def buy(self, kind: str, index: int, *, hippo: bool = False) -> bool:
        if kind == "tile":
            return self._shop().buy_tile(index)
        return self._shop().buy(kind, index, hippo=hippo)

    def freeze(self, kind: str, index: int) -> bool:
        return self._shop().toggle_freeze(kind, index)

    def reroll_shop(self) -> bool:
        return self._shop().reroll()

    def leave_shop(self) -> None:
        self._shop().leave()
        self._advance()

    # -- inventory actions (shop or encounter) -------------------------------------------

    def sell(self, kind: str, slot: int) -> int | None:
        arr = self.player.stickers if kind == "sticker" else self.player.stamps
        if not (0 <= slot < 5) or arr[slot] is None:
            return None
        item = arr[slot]
        if self.shop is not None:
            return self.shop.sell(item)
        if self.encounter is not None:
            return self.encounter.sell(item)
        return sell_item(self.player, item, self.rng)

    def move(self, kind: str, src: int, dst: int) -> bool:
        return self.player.move_item(kind, src, dst)

    def discard_tile(self, rack_index: int) -> bool:
        if 0 <= rack_index < 10 and self.player.consumables[rack_index] is not None:
            self.player.consumables[rack_index] = None
            return True
        return False

    # -- boss draft / reward -----------------------------------------------------------

    def boss_options(self) -> list:
        run = self.player.run
        return list(run.boss_drafts[run.stage - 1].options) if self.phase == "boss_draft" else []

    def choose_boss(self, index: int) -> None:
        if self.phase != "boss_draft":
            raise RuntimeError("not drafting a boss")
        boss = self.boss_options()[index]
        p = self.player
        p.active_bosses = [boss]
        if not boss.cursed and not p.has_faced_uncursed_boss:
            p.has_faced_uncursed_boss = True
        self.events.append(Event("boss", {"boss": boss.game_class, "cursed": boss.cursed, "mod": boss.floor_mod}))
        self._advance()

    def pin_options(self) -> list[str]:
        p = self.player
        if p.pin is None or len(p.pin.components) < 2:
            return ["skip"]
        return ["left", "right", "both"] if p.unpacked_of("IDCard") else ["left", "right"]

    def upgrade_pin(self, choice: str) -> None:
        """``BossRewardController.TakeUpgrade*``."""
        if self.phase != "pin_reward":
            raise RuntimeError("no pin reward pending")
        p = self.player
        if choice not in self.pin_options():
            raise ValueError(choice)
        pin = p.pin
        if pin is not None and choice != "skip":
            if choice == "both":
                pin.upgrade(-1, True, rng=self.rng, player=p)
            elif choice == "left":
                pin.upgrade(0, rng=self.rng, player=p)
            else:
                pin.upgrade(1, rng=self.rng, player=p)
            if choice != "left" and pin.game_class == "DepartmentStore":
                p.change_money(int(pin.var(1)))
            if choice in ("left", "both"):
                left = next((s for s in p.stickers if s is not None and s.game_class == "LeftHumanHand"), None)
                if left is not None:
                    idx = p.stickers.index(left)
                    if idx > 0 and p.stickers[idx - 1] is not None:
                        p.stickers[idx - 1].is_hb_favourite_sticker = True
                        p.stickers[idx - 1].upgrade(0)
        self.events.append(Event("pin", {"choice": choice}))
        self._advance()

    def __repr__(self) -> str:  # pragma: no cover
        run = self.player.run
        return f"<Game {self.player.character} crown {run.ascension} stage {run.stage} {run.node.name} ${self.player.money} {self.phase}>"
