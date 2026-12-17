"""Archetype exclusion (v5.17 ``RunProgress.GetArchetypeExcludedItemTypes``).

With more than 7 of the 12 archetypes unlocked a run includes 7 of them; the items of the others
leave the shop and the scatter pools, and their glyphs leave the random curses. The choice is
made once at run start (after the boss drafts) and shown to the player.

State on ``RunProgress``: ``excluded_archetypes`` (tags, list) and ``archetype_excluded_types``
(item classes, an immutable ``ExcludedTypes``), plus ``dlc_disabled``.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable, Sequence

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.challenges import _catalog, active_challenges
from cursed_words_solver.sim.game.core import Rng

# ArchetypeExclusionTag, enum order
ARCHETYPES = ("Rainbow", "Numbers", "Chess", "Cards", "Cursed", "Wires", "Dice", "Lowercase",
              "Dominoes", "Zodiac", "Brackets", "Hypercurse")
BASE_ARCHETYPES = ("Rainbow", "Numbers", "Chess", "Cards", "Cursed")
# RunProgress._archetypeStrings where the shown name is not the tag
DISPLAY = {"Cursed": "Mixed Curse", "Lowercase": "Lowercase Letters"}
N_INCLUDED = 7
_LIMITED = ("Chess", "Dice", "Numbers", "Zodiac")   # at most two of these are excluded

# Tile.RestrictGlyphTypesToIncludedArchetypes
ARCHETYPE_GLYPHS: dict[str, tuple[str, ...]] = {
    "Brackets": ("bracket",),
    "Cards": (C.G_CARD,),
    "Chess": (C.G_CHESS,),
    "Dice": ("dice",),
    "Dominoes": ("domino",),
    "Numbers": (C.G_NUMBER, C.G_FRACTION),
    "Wires": ("wire",),
    "Zodiac": ("zodiac",),
}


@lru_cache(maxsize=1)
def _bulk() -> dict[str, Any]:
    return _catalog()["bulk_unlocks"]


@lru_cache(maxsize=1)
def items_by_archetype() -> dict[str, tuple[str, ...]]:
    """Archetype -> classes whose *first* exclusion tag it is (the only one the game reads)."""
    out: dict[str, list[str]] = {}
    for r in _catalog()["items"]:
        if tags := r.get("archetype_exclusion_tags"):
            out.setdefault(tags[0], []).append(r["type"])
    return {k: tuple(v) for k, v in out.items()}


@lru_cache(maxsize=1)
def colour_cash_banned() -> frozenset[str]:
    """``Item.BanInColourCashMode`` classes (Beans 2 never sees them)."""
    return frozenset(r["type"] for r in _catalog()["items"] if r.get("ban_in_colour_cash_mode"))


@lru_cache(maxsize=1)
def dlc_items() -> frozenset[str]:
    return frozenset(r["type"] for r in _catalog()["items"] if r.get("is_dlc"))


class ExcludedTypes(frozenset):
    """``ArchetypeExcludedItemTypes``. One object per choice, shared by every clone of a run:
    copies are free and the iteration order never changes (a plain set's can when unpickled)."""

    __slots__ = ("key",)

    def __reduce__(self):
        return _excluded_types, self.key


@lru_cache(maxsize=None)
def _excluded_types(tags: tuple[str, ...], colour_cash: bool) -> ExcludedTypes:
    by_tag = items_by_archetype()
    classes = {c: None for t in tags for c in by_tag.get(t, ())}
    if colour_cash:
        classes |= dict.fromkeys(sorted(colour_cash_banned()))
    out = ExcludedTypes(classes)
    out.key = (tags, colour_cash)
    return out


def bulk_unlocks(dlc_disabled: bool = False) -> tuple[str, ...]:
    """A complete save's bulk unlocks. The game lists them in the order they were unlocked,
    which only decides which archetype a given roll picks."""
    b = _bulk()
    return tuple(b["base_game"]) + (() if dlc_disabled else tuple(b["dlc"]))


def _remove(items: list[str], x: str) -> None:
    if x in items:
        items.remove(x)


def choose(run: Any, character: str, rng: Rng, *, exclude: bool = True,
           unlocks: Sequence[str] | None = None) -> None:
    """``GetArchetypeExcludedItemTypes``; ``exclude`` is ``GameStatics.IsExcludingArchetypes``
    (a game setting, on by default)."""
    include_all(run)
    colour_cash = character == "PrismaticBean2" and not getattr(run, "dlc_disabled", False)
    run.archetype_excluded_types = _excluded_types((), colour_cash)   # ExcludeItemsBasedOnCharacter
    if not exclude:
        return
    tag_of = _bulk()["by_exclusion_tag"]
    if unlocks is None:
        unlocks = bulk_unlocks(getattr(run, "dlc_disabled", False))
    left = list(dict.fromkeys(tag_of[u] for u in unlocks if u in tag_of))
    limited = [t for t in left if t in _LIMITED]
    source, n_limited = list(left), len(limited)
    if N_INCLUDED >= len(left):
        return
    included: list[str] = []

    def include(tag: str) -> None:
        included.append(tag)
        _remove(left, tag)
        _remove(limited, tag)

    if tag := _bulk()["characters_by_exclusion_tag"].get(character):
        include(tag)
    for ch in active_challenges(run):
        if tag := _bulk()["challenges_by_exclusion_tag"].get(ch.game_class):
            include(tag)   # added even when already in: that slot is then lost, as in the game
    for tag in ("Cursed", "Rainbow"):
        if tag not in included:
            include(tag)
    while len(limited) > n_limited - 2:
        include(limited[rng.range(0, len(limited))])
    while len(included) < N_INCLUDED:
        if len(included) + 1 == N_INCLUDED:
            # dice and dominoes come together when the last slot allows it
            if "Dice" in included and "Dominoes" not in included and "Dominoes" in left:
                include("Dominoes")
                break
            if "Dominoes" in included and "Dice" not in included and "Dice" in left:
                include("Dice")
                break
            if "Dice" in left and "Dominoes" in included and len(included) > 2:
                _remove(left, "Dice")
                _remove(left, "Dominoes")
        include(left[rng.range(0, len(left))])
    run.excluded_archetypes = [t for t in source if t not in included]
    run.archetype_excluded_types = _excluded_types(tuple(run.excluded_archetypes), colour_cash)


def include_all(run: Any) -> None:
    """``IncludeAllArchetypes`` (selling Mouse Trap): nothing is excluded any more, Beans 2's
    colour-cash bans included."""
    run.archetype_excluded_types = _excluded_types((), False)
    run.excluded_archetypes = []


def included(run: Any) -> tuple[str, ...]:
    """Archetypes this run can meet."""
    out = set(getattr(run, "excluded_archetypes", None) or ())
    pool = BASE_ARCHETYPES if getattr(run, "dlc_disabled", False) else ARCHETYPES
    return tuple(t for t in pool if t not in out)


def restrict_glyphs(run: Any, glyphs: Iterable[str]) -> list[str]:
    """``Tile.RestrictGlyphTypesToIncludedArchetypes`` on a glyph pool (order kept)."""
    out = list(glyphs)
    for tag in getattr(run, "excluded_archetypes", None) or ():
        for g in ARCHETYPE_GLYPHS.get(tag, ()):
            _remove(out, g)
    return out


def item_available(run: Any, game_class: str) -> bool:
    """May this run's shops and scatter pools hold the class? (``ArchetypeExcludedItemTypes``
    and, with the DLC switched off, ``ItemPools.IsItemAvailableInNonDLC``)."""
    if game_class in (getattr(run, "archetype_excluded_types", None) or ()):
        return False
    return not (getattr(run, "dlc_disabled", False) and game_class in dlc_items())
