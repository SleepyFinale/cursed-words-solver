"""``ItemPools`` / ``ScatteredItemPools`` port: shop sticker / stamp rolls, scattered item
rolls (fully unlocked profile, v5.17).

Archetype exclusion: the shop passes the excluded classes in its blacklists
(``ShopController``) and ``random_scattered_item`` filters them
(``ScatteredItemPools.GenerateHashSetOfAvailableItems``); the pool-specific pickers
(``random_red_build_item``, ...) ignore it, as in the game.

Not reproduced: the game instantiates every candidate class while filtering, and six Zodiac
items draw an element in their constructor, so its RNG stream advances by throwaway draws
there. They never affect a result; only the picked item's draw is made
(``roll_constructor``).
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Iterable

from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, POOLS
from cursed_words_solver.engine.model import ZODIAC_ORDER
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.core import Rng
from cursed_words_solver.sim.game.items import GENERATOR_TAGS, Item, catalog_rows, make_item

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.player import Player

RARE_STICKER_PERCENT = 10
RARE_STAMP_PERCENT = 13
LEGENDARY_PERCENT = 1
_EXCLUDED_RARITIES = frozenset({"Unique", "Weird"})


@lru_cache(maxsize=1)
def _pools() -> tuple[tuple[str, ...], tuple[str, ...], dict[str, tuple[str, ...]], dict[str, tuple[str, ...]], dict[str, str]]:
    stickers: list[str] = []
    stamps: list[str] = []
    by_tag_sticker: dict[str, list[str]] = {}
    by_tag_stamp: dict[str, list[str]] = {}
    rarity: dict[str, str] = {}
    for cls, row in catalog_rows().items():
        r = row.get("rarity") or "Common"
        rarity[cls] = r
        if r in _EXCLUDED_RARITIES:
            continue
        slot = row.get("slot")
        if slot == "sticker":
            stickers.append(cls)
            for t in row.get("tags") or ():
                by_tag_sticker.setdefault(t, []).append(cls)
        elif slot == "stamp":
            stamps.append(cls)
            for t in row.get("tags") or ():
                by_tag_stamp.setdefault(t, []).append(cls)
    return (
        tuple(stickers),
        tuple(stamps),
        {k: tuple(v) for k, v in by_tag_sticker.items()},
        {k: tuple(v) for k, v in by_tag_stamp.items()},
        rarity,
    )


def sticker_pool() -> tuple[str, ...]:
    return _pools()[0]


def stamp_pool() -> tuple[str, ...]:
    return _pools()[1]


def rarity_of(cls: str) -> str:
    return _pools()[4].get(cls, "Common")


def _multiplier(player: "Player", base: int) -> int:
    n = base
    for _ in player.unpacked_of("Genie"):
        n *= 3
    for snail in player.unpacked_of("Snail"):
        n = int(n * snail.rarity_multiplier())
    return n


def rare_sticker_percent(player: "Player") -> int:
    return _multiplier(player, RARE_STICKER_PERCENT)


def rare_stamp_percent(player: "Player") -> int:
    return _multiplier(player, RARE_STAMP_PERCENT)


def legendary_percent(player: "Player") -> int:
    return _multiplier(player, LEGENDARY_PERCENT)


def max_upgrade_count(player: "Player", item: Item, hippo: bool = False) -> int:
    """``GameStatics.GetMaxUpgradeCount(item, isHippoButton)``: the hippo button ignores every
    cap, and with the Department Store pin nothing else can be upgraded by a purchase."""
    if hippo:
        return 99_999_999
    if player.pin is not None and player.pin.game_class == "DepartmentStore":
        return 0
    return player.max_upgrade_count(item)


# ---------------------------------------------------------------------------- constructors

# Items that draw a state in their constructor and keep it (Horoscope, Medallion, Desert
# Island and Lucky Dice draw one too, but draw it again at the start of every grid).
_ELEMENT_KEYS = ("Water", "Air", "Fire", "Earth")  # Zodiac.ElementalSymbols order
ELEMENT_CYCLE = {"Fire": "Water", "Water": "Air", "Air": "Earth", "Earth": "Fire"}  # CycleElement
ELEMENT_ITEMS = frozenset({"ManInTheMoon", "NorthWind", "MoonRock", "Tsukimi", "NightLife"})
_ZOOLOGIST_KEYS = tuple(ZODIAC_ORDER[i] for i in (0, 3, 9, 4, 11, 7, 1))  # _usageEnumValues order
# Stickers whose choice follows the held copy (Moon Rock looks for itself among the
# stickers, but it is a stamp: it never follows).
_FOLLOWS_HELD = frozenset({"ManInTheMoon", "NorthWind", "Zoologist"})


def sync_with_held(item: Item, player: "Player") -> bool:
    """Copy the chosen element / sign of the held sticker of the same class, if any."""
    if item.game_class not in _FOLLOWS_HELD:
        return False
    key, flag = (("ChosenSign", "SignSetByInventory") if item.game_class == "Zoologist"
                 else ("ChosenElement", "ElementSetByInventory"))
    held = next((s for s in player.stickers_list(for_comparison=True) if s.game_class == item.game_class), None)
    if held is not None and held is not item:
        item.fields[key] = held.fields.get(key, item.fields.get(key))
    item.fields[flag] = held is not None
    return held is not None


def roll_constructor(item: Item, player: "Player | None", rng: Rng) -> Item:
    """Constructor draws of the Zodiac items above."""
    if item.game_class in ELEMENT_ITEMS:
        item.fields["ChosenElement"] = _ELEMENT_KEYS[rng.range(0, 4)]
    elif item.game_class == "Zoologist":
        item.fields["ChosenSign"] = _ZOOLOGIST_KEYS[rng.range(0, len(_ZOOLOGIST_KEYS))]
    else:
        if hasattr(item, "roll_state"):  # Horoscope, Medallion, Desert Island
            item.roll_state(rng)
        return item
    if player is not None:
        sync_with_held(item, player)
    return item


def create_item(cls: str, player: "Player | None", rng: Rng) -> Item:
    """``Activator.CreateInstance`` with the constructor's draws."""
    return roll_constructor(make_item(cls), player, rng)


def _unavailable(player: "Player | None") -> frozenset[str]:
    """DLC classes, for a run with the DLC switched off (``IsItemAvailableInNonDLC``)."""
    if player is None or not getattr(player.run, "dlc_disabled", False):
        return frozenset()
    return _dlc_classes()


@lru_cache(maxsize=1)
def _dlc_classes() -> frozenset[str]:
    return frozenset(c for c, row in catalog_rows().items() if row.get("is_dlc"))


def available_stickers(player: "Player | None") -> list[str]:
    """``GetAllAvailableStickers``: the sticker pool, without DLC classes when the DLC is off."""
    out = _unavailable(player)
    return [c for c in sticker_pool() if c not in out]


def _pick(rng: Rng, classes: list[str], player: "Player | None" = None) -> Item | None:
    if not classes:
        return None
    return create_item(classes[rng.range(0, len(classes))], player, rng)


def random_sticker(rng: Rng, player: "Player", blacklist: Iterable[str], rarity: str | None = None) -> Item | None:
    """``GetRandomSticker`` (± rarity)."""
    black = _unavailable(player).union(blacklist)
    src = [c for c in sticker_pool() if c not in black]
    if rarity is not None:
        return _pick(rng, [c for c in src if rarity_of(c) == rarity], player)
    if rng.range(0, 100) < rare_sticker_percent(player):
        rares = [c for c in src if rarity_of(c) == "Rare"]
        if rares:
            return _pick(rng, rares, player)
    commons = [c for c in src if rarity_of(c) == "Common"]
    if commons:
        return _pick(rng, commons, player)
    return _pick(rng, [c for c in src if rarity_of(c) == "Rare"], player)


def random_stamp(rng: Rng, player: "Player", blacklist: Iterable[str], rarity: str | None = None) -> Item | None:
    """``GetRandomStamp`` (± rarity)."""
    black = _unavailable(player).union(blacklist)
    src = [c for c in stamp_pool() if c not in black]
    if rarity is not None:
        return _pick(rng, [c for c in src if rarity_of(c) == rarity], player)
    roll = rng.range(0, 100)
    if roll < legendary_percent(player):
        leg = [c for c in src if rarity_of(c) == "Legendary"]
        if leg:
            return _pick(rng, leg, player)
    if roll < rare_stamp_percent(player):
        rares = [c for c in src if rarity_of(c) == "Rare"]
        if rares:
            return _pick(rng, rares, player)
    for r in ("Common", "Rare", "Legendary"):
        got = [c for c in src if rarity_of(c) == r]
        if got:
            return _pick(rng, got, player)
    return None


def _with_tag(
    rng: Rng,
    player: "Player",
    tags: Iterable[str],
    is_stamp: bool,
    blacklist: set[str],
    rarity: str | None = None,
) -> Item | None:
    """``GetItemWithTag`` (rolled rarity unless forced)."""
    by_tag = _pools()[3] if is_stamp else _pools()[2]
    forced = rarity is not None
    if not forced:
        rare = rng.range(0, 100) < (rare_stamp_percent(player) if is_stamp else rare_sticker_percent(player))
        leg = rng.range(0, 100) < legendary_percent(player)
        rarity = "Legendary" if leg else "Rare" if rare else "Common"
    cands: list[str] = []
    for t in tags:
        for c in by_tag.get(t, ()):
            if c not in cands:
                cands.append(c)
    out = _unavailable(player)
    cands = [c for c in cands if c not in blacklist and c not in out]
    if not cands:
        return None
    exact = [c for c in cands if rarity_of(c) == rarity]
    if forced:
        return _pick(rng, exact, player)
    if not exact:
        exact = [c for c in cands if rarity_of(c) != "Legendary"]
    if not exact:
        return _pick(rng, cands, player)
    return _pick(rng, exact, player)


def _non_max_upgrade_sticker(rng: Rng, player: "Player", blacklist: set[str]) -> Item | None:
    """``GetNonMaxUpgradeSticker`` (any number of stickers held since the DLC)."""
    cands = [
        s for s in player.stickers_list(for_comparison=True)
        if s.game_class not in blacklist
        and s.times_upgraded < max_upgrade_count(player, s)
        and (s.rarity != "Unique" or s.game_class == "Frankenstein")
    ]
    if not cands:
        return None
    pick = cands[rng.range(0, len(cands))]
    if pick.game_class == "Frankenstein":
        return create_item(pick.stitched[rng.range(0, 2)].game_class, player, rng)
    return create_item(pick.game_class, player, rng)


def build_biased_sticker(
    rng: Rng,
    player: "Player",
    unavailable: list[str],
    *,
    rarity: str | None = None,
    bias_for_build: bool = False,
) -> Item | None:
    """``GetRandomBuildBiasedSticker`` (± rarity)."""
    black = set(unavailable)
    for s in player.stickers_list(for_comparison=True):
        if s.game_class == "Frankenstein" and s.times_upgraded >= max_upgrade_count(player, s):
            black |= {i.game_class for i in s.stitched[:2]}
    if rng.range(0, 10) == 0 and not bias_for_build:
        hit = _with_tag(rng, player, player.unfulfilled_dependency_tags(), False, black, rarity)
        if hit is not None:
            return hit
    upgrade_one_in = (6 - len(player.stickers_list(for_comparison=True))) * 5 + 5
    if rng.range(0, upgrade_one_in) == 0 and not bias_for_build:
        hit = _non_max_upgrade_sticker(rng, player, black)
        if hit is not None:
            return hit
    tags = player.ordered_build_synergy_tags()
    for idx in range(3):
        if len(tags) > idx and (rng.range(0, 10) == 0 or bias_for_build):
            hit = _with_tag(rng, player, [tags[idx]], False, black, rarity)
            if hit is not None:
                return hit
    if rng.range(0, 10) == 0:
        if player.run.stage < 2 or not player.has_generator():
            hit = _with_tag(rng, player, GENERATOR_TAGS, False, black, rarity)
            if hit is not None:
                return hit
    return random_sticker(rng, player, black, rarity)


def build_biased_stamp(rng: Rng, player: "Player", unavailable: list[str], *, rarity: str | None = None) -> Item | None:
    """``GetRandomBuildBiasedStamp`` (± rarity)."""
    black = set(unavailable)
    if rng.range(0, 10) == 0:
        hit = _with_tag(rng, player, player.unfulfilled_dependency_tags(), True, black, rarity)
        if hit is not None:
            return hit
    tags = player.ordered_build_synergy_tags()
    for idx in range(3):
        if len(tags) > idx and rng.range(0, 10) == 0:
            hit = _with_tag(rng, player, [tags[idx]], True, black, rarity)
            if hit is not None:
                return hit
    if rng.range(0, 10) == 0:
        if player.run.stage < 2 or not player.has_generator():
            hit = _with_tag(rng, player, GENERATOR_TAGS, True, black, rarity)
            if hit is not None:
                return hit
    return random_stamp(rng, player, black, rarity)


def character_starter_item(rng: Rng, player: "Player", blacklist: Iterable[str]) -> Item | None:
    """``GetCharaterStarterItem``: a uniform pick of the character's intro items."""
    black = set(blacklist)
    return _pick(rng, [c for c in player.intro_items if c not in black], player)


# ---------------------------------------------------------------------------- ScatteredItemPools

# ``GenerateHashSetOfAvailableItems`` order (NumberBuildStickers is a picker-only pool).
SCATTER_POOL_ORDER = (
    "RedBuildItems", "BlueBuildItems", "VoidBuildItems", "ShinyBuildItems", "RainbowBuildItems",
    "NumberBuildItems", "ChessBuildItems", "UtilityItems", "ColourlessBuildItems", "GenericMultItems",
    "CardBuildItems", "CursedBuildItems", "ScoreInversionItems", "DominoesItems", "DiceItems",
    "HypercurseItems", "WiresItems", "MixedZodiacItems", "SpecificZodiacItems", "BracketsItems",
)


@lru_cache(maxsize=1)
def _scatter_pools() -> dict[str, tuple[str, ...]]:
    by_slug = {s: c for c, s in CLASS_TO_SLUG.items()}
    return {name: tuple(by_slug[s] for s in slugs) for name, slugs in POOLS.items()}


@lru_cache(maxsize=1)
def _all_scatter_classes() -> tuple[str, ...]:
    """Union of the 20 pools; a class listed twice counts once (``GetRarityWeightedItem``)."""
    return tuple(dict.fromkeys(c for name in SCATTER_POOL_ORDER for c in _scatter_pools()[name]))


def scatter_pool(name: str) -> tuple[str, ...]:
    """Classes of one ``ScatteredItemPools`` list, in source order."""
    return _scatter_pools()[name]


def rarity_weighted_item(rng: Rng, classes: Iterable[str], player: "Player | None" = None) -> Item:
    """``GetRarityWeightedItem`` (``BanInColourCashMode`` items are out for Prismatic Bean 2)."""
    rows = catalog_rows()
    beans2 = player is not None and player.character == "PrismaticBean2"
    buckets: dict[str, list[str]] = {"Common": [], "Rare": [], "Legendary": []}
    for c in dict.fromkeys(classes):
        row = rows.get(c)
        if row is None or (beans2 and row.get("ban_in_colour_cash_mode")):
            continue
        bucket = buckets.get(row.get("rarity") or "Common")
        if bucket is not None:
            bucket.append(c)
    roll = rng.range(0, 100)
    if roll == 0 and buckets["Legendary"]:
        hit = _pick(rng, buckets["Legendary"], player)
    elif roll < 10 and buckets["Rare"]:
        hit = _pick(rng, buckets["Rare"], player)
    else:
        hit = _pick(rng, buckets["Common"], player)
    return hit if hit is not None else make_item("GraduationCap")


def random_scattered_item(rng: Rng, player: "Player | None" = None) -> Item:
    """``GetRandomItem``: every pool, minus the run's excluded archetypes."""
    classes = _all_scatter_classes()
    if player is not None:
        out = _unavailable(player).union(getattr(player.run, "archetype_excluded_types", ()))
        classes = [c for c in classes if c not in out] if out else classes
    return rarity_weighted_item(rng, classes, player)


def random_pool_item(rng: Rng, pool: str, player: "Player | None" = None) -> Item:
    """``GetRandom<pool>Item`` (no archetype exclusion)."""
    item = rarity_weighted_item(rng, scatter_pool(pool), player)
    if pool == "ScoreInversionItems" and item.game_class == "Avocado":  # GetRandomScoreInversionItem
        item.fields["IsMushy"] = True
    return item


def random_colour_build_item(rng: Rng, colour: str, player: "Player | None" = None) -> Item | None:
    """``GetRandomColourBuildItem``: None for the colours without a pool."""
    if colour == C.GLITCH:
        return make_item("ErrorItem")
    name = {C.RED: "RedBuildItems", C.BLUE: "BlueBuildItems", C.VOID: "VoidBuildItems",
            C.NORMAL: "ColourlessBuildItems"}.get(colour)
    return random_pool_item(rng, name, player) if name else None


def random_domino_build_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "DominoesItems", player)


def random_dice_build_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "DiceItems", player)


def random_hypercurse_build_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "HypercurseItems", player)


def random_wire_build_item(rng: Rng, player: "Player | None" = None, blacklist: Iterable[str] = ()) -> Item:
    """``GetRandomWireBuildItem``: an emptied pool falls back to the whole pool."""
    black = set(blacklist)
    pool = scatter_pool("WiresItems")
    return rarity_weighted_item(rng, [c for c in pool if c not in black] or pool, player)


def mixed_zodiac_build_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "MixedZodiacItems", player)


def specific_zodiac_build_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "SpecificZodiacItems", player)


def random_brackets_item(rng: Rng, player: "Player | None" = None) -> Item:
    return random_pool_item(rng, "BracketsItems", player)
