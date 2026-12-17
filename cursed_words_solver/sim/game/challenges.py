"""``ChallengeRun`` (quests) port.

The quest classes are data (character, starting items / upgrades / tiles, banned
bosses: ``data/game/run_catalog.json``, reflected from the game). A run holds a *list* of them
(``run.active_challenges``; DLC Build-a-Quest), combined here as ``Player.cs`` does. The rules live where the game checks them:

- grid generation: RedLetterDay, RedPepperDay, EmptyGrid, Sudoku, CallOfTheVoid,
  MunchTime, SupplyAndDemand, UpAndUp (``gridgen.py``)
- word validity: Chromaphilia, Chromaphobia, Cursophobia, UpAndUp, SicilianDefense,
  Lexographer (engine search via ``challenge_game_class``)
- scoring: TwoWrongs, Bullseye, Lexographer, TheBonesRound, PlayingFavourites (engine)
- encounter: DoNotPassGo, Embargo, MunchTime loss (``encounter.py``)
- shop: Antiphilatelist, Masochist, InTheBeginning, DecisionParalysis, SecretSanta,
  Embargo, PlayingFavourites (``shop.py``)
- DLC: Key To The Basement, Containment Protocol, Oops All Glitch! (grid generation, pin and
  item colours); Containment Protocol (word validity: every required tile); Prickly Customer,
  Bargain Hunter (shop: ``ChallengeRun.purchase_price``)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Iterable, Sequence

from cursed_words_solver.paths import data_path
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.core import Rng, Tile


@dataclass
class ChallengeRun:
    game_class: str
    character: str | None = None  # forced character (None = player picks)
    starting_items: tuple[str, ...] = ()
    item_upgrades: tuple[int, ...] = ()
    elite: bool = False
    banned_bosses: dict[int, tuple[str, ...]] = field(default_factory=dict)
    # MunchTime state
    path: list[tuple[int, int]] = field(default_factory=list)
    munched: list[tuple[int, int]] = field(default_factory=list)
    # Bargain Hunter (DLCMegUnlock.CurrentPurchasePrice)
    purchase_price: int = 0
    # Containment Protocol (DLCHumanBoyUnlock.RequiredTiles)
    required_tiles: list[Tile] = field(default_factory=list)

    def starting_tiles(self) -> list[Tile]:
        """``GetChallengeRunStartingConsumableTiles`` (one quest; ``starting_tiles`` combines)."""
        if self.game_class == "Sudoku":
            out = []
            for i in range(1, 6):
                t = Tile()
                t.set_number(i)
                t.was_consumable = True
                out.append(t)
            return out
        return []


@lru_cache(maxsize=1)
def _catalog() -> dict[str, Any]:
    return json.loads(data_path("data", "game", "run_catalog.json").read_text(encoding="utf-8"))


def _load_quests() -> dict[str, dict]:
    cat = _catalog()
    rows = {r["type"]: r for r in cat["quests"]}
    out = {}
    for i, cls in enumerate(cat["quest_order"]):
        r = rows[cls]
        out[cls] = {
            "name": r["name"], "number": i + 1, "character": r["character"],
            "required_character": r["required_character"],
            "starting_items": tuple(r["starting_items"]), "item_upgrades": tuple(r["item_upgrades"]),
            "elite": bool(r["elite"]),
            "banned_bosses": {int(k): tuple(v) for k, v in r["banned_bosses"].items()},
        }
    return out


# ChallengeRuns order (quest number = index + 1); the 5 DLC quests come last.
QUESTS: dict[str, dict] = _load_quests()
DLC_QUESTS = ("CursedClubhouseChallenge", "DLCSandyUnlock", "DLCMegUnlock", "DLCHumanBoyUnlock", "DLCBeansUnlock")
BASE_QUESTS = tuple(q for q in QUESTS if q not in DLC_QUESTS)

# In-game names (melmod ``challenge_name``) -> class. Empty Grid's name is a blank.
QUEST_NAMES = {spec["name"]: cls for cls, spec in QUESTS.items() if spec["name"].strip()}


def _squash(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


_BY_SQUASHED = {_squash(n): c for n, c in [*QUEST_NAMES.items(), *((q, q) for q in QUESTS)]}


def quest_class(name: str) -> str:
    """Game class of a quest from its class or in-game name."""
    cls = name if name in QUESTS else QUEST_NAMES.get(name) or _BY_SQUASHED.get(_squash(name))
    if cls is None:
        raise KeyError(f"unknown quest {name!r}")
    return cls


def make_challenge(name: str | None) -> ChallengeRun | None:
    if not name:
        return None
    cls = quest_class(name)
    spec = QUESTS[cls]
    return ChallengeRun(
        game_class=cls,
        character=spec["character"],
        starting_items=spec["starting_items"],
        item_upgrades=spec["item_upgrades"],
        elite=spec["elite"],
        banned_bosses=dict(spec["banned_bosses"]),
    )


# ---------------------------------------------------------------------------- Build-a-Quest


def active_challenges(run: Any) -> list[ChallengeRun]:
    """The run's quests (``RunProgress.ActiveChallenges``); [] without one."""
    return list(run.active_challenges)


def set_active_challenges(run: Any, quests: Sequence[ChallengeRun]) -> None:
    """Install ``quests`` on the run."""
    run.active_challenges = list(quests)


@lru_cache(maxsize=1)
def exclusive_pairs() -> dict[frozenset[str], bool]:
    """``MutuallyExclusiveChallengeTypes``: pair -> allowed in chaotic mode."""
    return {frozenset((a, b)): bool(chaotic) for a, b, chaotic in _catalog()["mutually_exclusive"]}


def _slots(cls: str) -> tuple[int, int]:
    """Sticker and stamp slots a quest fills at the start, as the menu counts them."""
    from cursed_words_solver.sim.game.items import catalog_rows

    stickers = stamps = int(QUESTS[cls]["character"] == "SockHead")
    for item in QUESTS[cls]["starting_items"]:
        if catalog_rows()[item].get("components"):
            stickers += 1
        else:
            stamps += 1
    return stickers, stamps


def incompatible_challenges(selected: Iterable[str], *, chaotic: bool = False,
                            unlocked: Iterable[str] | None = None) -> set[str]:
    """``ChallengeRuns.GetIncompatibleChallenges``: quests that can't join ``selected``
    (the selected ones included)."""
    sel = [quest_class(q) for q in selected]
    forced = next((QUESTS[q]["character"] for q in sel if QUESTS[q]["character"]), None)
    used = [_slots(q) for q in sel]
    n_stickers, n_stamps = sum(a for a, _ in used), sum(b for _, b in used)
    pairs = exclusive_pairs()
    out = set()
    for q in (QUESTS if unlocked is None else unlocked):
        ch = QUESTS[q]["character"]
        a, b = _slots(q)
        if (
            q in sel
            or (forced and ch and ch != forced)
            or any(not (chaotic and pairs[key]) for s in sel if (key := frozenset((q, s))) in pairs)
            or n_stickers + a > 5
            or n_stamps + b > 5
        ):
            out.add(q)
    return out


def check_combination(quests: Sequence[str], *, chaotic: bool = False, dlc_disabled: bool = False) -> None:
    """Raise ``ValueError`` for a selection the Build-a-Quest menu does not allow."""
    classes = [quest_class(q) for q in quests]
    if dlc_disabled and (dlc := [q for q in classes if q in DLC_QUESTS]):
        raise ValueError(f"DLC quest without the DLC: {', '.join(dlc)}")
    for i, q in enumerate(classes):
        if i and q in incompatible_challenges(classes[:i], chaotic=chaotic):
            raise ValueError(f"{QUESTS[q]['name'].strip() or q} can't be combined with "
                             + ", ".join(QUESTS[c]["name"].strip() or c for c in classes[:i]))


def forced_character(quests: Iterable[ChallengeRun]) -> str | None:
    """``ChallengeRun.GetCharacterFromChallenges`` (None = the player picks)."""
    return next((c.character for c in quests if c.character), None)


def starting_items(quests: Iterable[ChallengeRun]) -> tuple[list[str], list[int]]:
    """``Player.GetStartingItemsFromChallenges``: items and upgrades joined by index."""
    items: list[str] = []
    upgrades: list[int] = []
    for c in quests:
        items.extend(c.starting_items)
        upgrades.extend(c.item_upgrades)
    return items, upgrades


def starting_tiles(quests: Sequence[ChallengeRun], rng: Rng) -> list[Tile]:
    """``Player.GetStartingConsumableTilesFromChallenges``."""
    names = {c.game_class for c in quests}
    tiles = [t for c in quests for t in c.starting_tiles()]
    if {"Sudoku", "TheBonesRound"} <= names:
        suit = C.random_card_suit(rng)
        for t in tiles:
            t.set_suit(suit)
    if {"Sudoku", "TwoWrongs"} <= names:
        for t in tiles:
            t.tile_type = C.VOID
    elif {"Sudoku", "Chromaphilia"} <= names:
        colour = C.RED if rng.range(0, 2) == 0 else C.BLUE
        for t in tiles:
            t.tile_type = colour
    return tiles[:5]
