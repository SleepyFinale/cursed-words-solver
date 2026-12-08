"""Random boards / loadouts for native-scorer parity (``engine/native.py`` vs Python).

Shared by ``tests/engine/test_native_parity.py`` and ``scripts/native_parity.py``.  Plans
are built through the real ``EnginePlan.build`` from melmod ``game_tile`` exports, so every
tile fact (glyph, colour, suit, chess piece, value, flags, scattered item) is exact.  Item
pools default to the natively registered classes plus hookless items that change the
frame (Hourglass, Overhand, Human Boy hands, Full Moon, King of the Bridge, Hungry Snake,
Martini, Kokeshi, Cable Car), so most plans compile and every frame branch is exercised.
"""

from __future__ import annotations

import json
import random

from cursed_words_solver.engine import calc as C
from cursed_words_solver.engine import native
from cursed_words_solver.engine.calc import EnginePlan
from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, ITEMS
from cursed_words_solver.models import Board, Loadout, Tile

FRAME_CLASSES = ("Hourglass", "Overhand", "RightHumanHand", "LeftHumanHand", "FullMoon", "KingOfTheBridge",
                 "HungrySnake", "Martini", "KokeshiDolls", "CableCar", "HauntedMirror", "CursedVHS")
# Scattered-only extras: VL-relevant classes (path wobbly tables), Scissors and frame items.
SCATTER_EXTRA = ("Queen", "Flamingo", "Scissors", "HauntedMirror", "HungrySnake", "Martini")
_TYPES = ["Normal"] * 8 + ["Red", "Blue", "Purple", "Gold", "Shiny", "Void", "White", "Pink", "Green", "Cactus",
                           "Glitch"]
_LETTERS = "aeiouqjkbcdfglmnrstvwxyz"
_PIECES = ["Pawn", "Knight", "Bishop", "Rook", "Queen", "King"]
_SUITS = ["None"] * 10 + ["Clubs", "Diamonds", "Hearts", "Spades", "Joker"]
_CHALLENGES = ["", "", "", "TheBonesRound", "TheBonesRound", "Lexographer", "PlayingFavourites", "SicilianDefense"]


REPEAT_CLASSES = ("Overhand", "HumanHands", "RightHumanHand", "LeftHumanHand")
# fuzz(scatter_vl=True): scattered items that change variable letters (non-DLC classes of
# native.VL_RELEVANT, containers included), with exported states (colours, nested parts),
# so boards hold several tiles of one class with equal or different colours.
VL_SCATTER = ("Queen", "RedEnvelope", "SpicyPepper", "Automobile", "Flamingo", "CardShark", "Microscope",
              "TestTube", "NumbersBunchOfGrapes", "RandomAccessMemory", "MysteriousAmulet")
_VL_COLOURS = ["Red", "Blue", "Purple", "Gold", "Normal"]


def native_classes() -> list[str]:
    return sorted(c for c in native.NATIVE_IDS if c in CLASS_TO_SLUG)


def _value(rng: random.Random, big: bool):
    r = rng.random()
    if big and r < 0.08:
        return rng.choice(["inf", "-inf", 4 * 10**18, -4 * 10**18, 2**62, -(2**62)])
    if r < 0.15:
        return rng.randint(-12, -1)
    return rng.randint(0, 15)


def _vl_state(rng: random.Random, cls: str) -> dict:
    """An exported ``scattered_item_state`` (board metadata) for ``fuzz(scatter_vl=True)``."""
    st: dict = {"id": CLASS_TO_SLUG[cls], "levels": [rng.randint(1, 3)]}
    if rng.random() < 0.7:
        st["colours"] = rng.sample(_VL_COLOURS, rng.choice([1, 1, 2]))
    if cls == "RandomAccessMemory":
        st["nested"] = [{"id": CLASS_TO_SLUG[rng.choice(["Queen", "RedEnvelope", "Abacus"])], "levels": [1]}]
    return st


def _raw_tile(rng: random.Random, classes: list[str], big: bool, vl: bool = False) -> dict:
    g = rng.choices(["Letter", "Number", "Fraction", "Chess", "BespokeCard", "Currency", "Arrow", "Blank",
                     "ScatteredItem", "None"], [46, 9, 4, 12, 2, 5, 2, 5, 12, 1] if not vl else
                    [46, 9, 4, 4, 2, 5, 1, 2, 16, 0])[0]
    raw = {"glyph": g, "type": rng.choice(_TYPES), "value": _value(rng, big), "flags": []}
    if g in ("Letter", "Arrow"):
        raw["letter"] = rng.choice(_LETTERS)
    elif g == "Currency":
        raw["letter"] = rng.choice(["$", "€", "£", "¥"])
    elif g == "Number":
        raw["number"] = rng.choice([0, 1, 2, 3, 5, 7, 9, 10, -1, -4, 12]) if not big or rng.random() > 0.1 else 10**15
    elif g == "Fraction":
        raw["fraction"] = [rng.randint(-2, 4), rng.choice([0, 1, 2, 3])]
    elif g == "Chess":
        raw["piece"] = rng.choice(_PIECES)
        raw["white"] = rng.random() < 0.5
    elif g == "ScatteredItem" and vl:
        cls = rng.choice(VL_SCATTER)
        raw["item"] = {"class": cls, "levels": [1]}
        if rng.random() < 0.8:
            raw["scat_state"] = _vl_state(rng, cls)  # random_board moves it into the tile metadata
    elif g == "ScatteredItem":
        cls = rng.choice(classes + list(SCATTER_EXTRA))
        raw["item"] = {"class": cls, "levels": [rng.randint(1, 3)]}
    raw["suit"] = "Joker" if g == "BespokeCard" else rng.choice(_SUITS)
    if g == "Chess" and rng.random() < 0.5:
        raw["white"] = rng.random() < 0.5
    for fl, p in (("was_consumable", 0.12), ("was_glitch", 0.08)):
        if rng.random() < p:
            raw["flags"].append(fl)
    if rng.random() < 0.06:
        raw["flags"].append("in_void")
    return raw


def tile_meta(raw: dict) -> dict:
    """Melmod tile metadata for a raw ``game_tile``; a ``scat_state`` key becomes the exported
    ``scattered_item_state`` (exact colours / nested parts of a scattered item)."""
    raw = dict(raw)
    st = raw.pop("scat_state", None)
    meta = {"source": "melmod", "game_tile": raw}
    if st is not None:
        meta["scattered_item_state"] = st
    return meta


def random_board(rng: random.Random, classes: list[str], big: bool = False, size: int = 5,
                 vl: bool = False) -> Board:
    grid = []
    for r in range(size):
        row = []
        for c in range(size):
            t = Tile(r, c, "?", "?", 0.0, metadata=tile_meta(_raw_tile(rng, classes, big, vl)))
            row.append(t)
        grid.append(row)
    return Board(tiles=grid, money=0, rows=size, cols=size, active=[True] * (size * size),
                 playable_max_row=size - 1, playable_max_col=size - 1)


def _item_row(rng: random.Random, cls: str, big: bool) -> dict:
    slug = CLASS_TO_SLUG[cls]
    info = ITEMS[slug]
    vals = [0, 1, 2, 3, 5, 10, 25, -2]
    if big:
        vals += [10**12, -(10**12), 2**62]
    row = {"id": slug, "levels": [rng.randint(1, 4) for _ in info.components],
           "values": [rng.choice(vals) for _ in info.components], "fields": {}}
    if info.colours or rng.random() < 0.3:
        row["colours"] = [rng.choice(["Red", "Blue", "Void", "Shiny", "Normal", "Glitch", "Purple", "Mauve"])]
    if cls in REPEAT_CLASSES:  # their values are repeat counts: keep them small (Python loops)
        row["values"] = [rng.choice([-1, 0, 1, 2, 3]) for _ in info.components]
    gen = FIELD_GEN.get(cls)
    if gen is not None:
        row["fields"].update(gen(rng))
    return row


# Per-class exported item fields (item_states "fields") for the fuzzer: cls -> fn(rng) -> dict.
# Batch N adds its entries in tests/engine/native_fuzz_bN.py (``FIELD_GEN = {...}``), which
# this module always imports (bottom of file), so the fuzz inputs never depend on which test
# modules a pytest-xdist worker happened to import.
FIELD_GEN: dict = {
    "EightBall": lambda rng: {"_selectedPiece": rng.choice(_PIECES + [None])},
    "MushroomUpgrade": lambda rng: {"RedCount": rng.randint(0, 3)} if rng.random() < 0.5 else {},
    "NestEgg": lambda rng: {"BlueTilesUsed": rng.randint(0, 3)} if rng.random() < 0.5 else {},
}


def random_loadout(rng: random.Random, classes: list[str], big: bool = False) -> Loadout:
    pool = classes + list(FRAME_CLASSES)

    def slot():
        if rng.random() < 0.2:
            return None
        return _item_row(rng, rng.choice(pool if rng.random() < 0.75 else classes), big)

    st = {"stickers": [slot() for _ in range(5)], "stamps": [slot() for _ in range(5)], "pin": None}
    if rng.random() < 0.2:
        st["pin"] = _item_row(rng, rng.choice(["HumanHands"] + classes), big)
        if st["pin"]["id"] == "human_hands":
            st["pin"]["values"] = [rng.randint(0, 2), rng.randint(0, 4)]
    ex: dict = {"item_states": json.dumps(st), "challenge_game_class": rng.choice(_CHALLENGES)}
    if rng.random() < 0.25:
        ex["hourglass_count"] = rng.choice([1, 2, 3])
    r = rng.random()
    if r < 0.3:
        bosses = rng.sample(["salamander", "fox", "robo_monkey"], rng.randint(1, 3))
        ex["boss_modifiers"] = json.dumps(bosses)
        ex["boss_modifier_floor_mods"] = json.dumps({b: rng.choice([1, 2, 3, 10**18 if big else 4]) for b in bosses})
    gn = rng.choice([1, 1, 2, 3, 4, 7])
    if big and rng.random() < 0.15:
        gn = rng.choice([10**6, 2**40])
    ex["grid_number_exact"] = gn
    if rng.random() < 0.1:
        ex["michael_summoned_bosses_defeated"] = "true"
    ex["consumable_rack_count"] = rng.randint(0, 12)
    if rng.random() < 0.3:
        rows = []
        for _ in range(rng.randint(1, 3)):
            score = rng.choice([0, 7, 181265, 10**6, 4 * 10**18 if big else 99, -50])
            rows.append({"score": score, "skipped": rng.random() < 0.3, "green_tile_count": rng.choice([0, 1, 2]),
                         "red_tile_count": rng.randint(0, 2)})
        ex["historic_words_exact"] = json.dumps(rows)
    money = rng.choice([0, 0, 1, 5, 20, -3]) if not big else rng.choice([0, 7, 4 * 10**18, -(4 * 10**18)])
    return Loadout(money=money, extras=ex)


def random_paths(rng: random.Random, n_tiles: int, count: int, max_len: int = 10) -> list[list[int]]:
    out = []
    for _ in range(count):
        k = rng.randint(1, min(max_len, n_tiles))
        out.append(rng.sample(range(n_tiles), k))
    return out


def result_key(score, nd) -> tuple:
    return (repr(score), type(score).__name__, bool(nd))


PY_DIFFS: list = []  # (path, word, fast, ref): Python _score_fast != _score_ref (not a native bug)


def compare_plan(plan: EnginePlan, paths, word: str = "", ref: bool = True) -> tuple[int, int, list]:
    """Native (``score_value`` and the batch ``score_paths``) vs ``_score_fast`` on each
    path; with ``ref`` also records ``_score_fast`` vs ``_score_ref`` differences in
    ``PY_DIFFS`` (the native parity target is ``_score_fast``).
    Returns (native count, fallback count, mismatches)."""
    nat = fb = 0
    bad = []
    wants = []
    for path in paths:
        f = C._score_fast(plan, list(path), word)
        want = result_key(f.score, f.nondeterministic)
        wants.append(want)
        if ref:
            r = plan._score_ref(list(path), word)
            if result_key(r.score, r.nondeterministic) != want:
                PY_DIFFS.append((list(path), word, f.score, r.score))
        got = native.score_value(plan, list(path), word)
        if got is None:
            fb += 1
            continue
        nat += 1
        if result_key(*got) != want:
            bad.append((list(path), word, got, (f.score, f.nondeterministic)))
    batch = native.score_paths(plan, [tuple(p) for p in paths], [word] * len(paths))
    for path, want, got in zip(paths, wants, batch):
        if result_key(*got) != want:
            bad.append((list(path), word, ("batch", *got), want))
    return nat, fb, bad


def fuzz(seed: int, plans: int, paths_per_plan: int, classes: list[str] | None = None, big_every: int = 3,
         ref: bool = True, scatter_vl: bool = False) -> dict:
    """``scatter_vl``: scattered items are drawn from ``VL_SCATTER`` with exported states
    (path-dependent wobbly tables); off by default, which keeps the random stream of the
    batch fuzz tests unchanged."""
    rng = random.Random(seed)
    classes = classes if classes is not None else native_classes()
    tot = {"plans": 0, "compiled": 0, "native": 0, "fallback": 0, "bad": []}
    for k in range(plans):
        big = k % big_every == 0
        board = random_board(rng, classes, big, size=rng.choice([5, 5, 6]), vl=scatter_vl)
        plan = EnginePlan.build(board, random_loadout(rng, classes, big))
        tot["plans"] += 1
        if native.compile_reason(plan) is None:
            tot["compiled"] += 1
        paths = random_paths(rng, len(plan.grid.tiles), paths_per_plan)
        word = rng.choice(["", "", "cat", "a dog"])
        n, f, bad = compare_plan(plan, paths, word, ref=ref)
        tot["native"] += n
        tot["fallback"] += f
        tot["bad"] += bad
    return tot


def _load_batch_field_gens() -> None:
    import importlib
    import importlib.util

    for b in range(2, 7):
        name = f"native_fuzz_b{b}"
        full = f"{__package__}.{name}" if __package__ else name
        if importlib.util.find_spec(full) is None:
            continue
        mod = importlib.import_module(full)
        for cls, gen in getattr(mod, "FIELD_GEN", {}).items():
            if cls in FIELD_GEN:
                raise ValueError(f"duplicate native fuzz FIELD_GEN entry for {cls} ({name})")
            FIELD_GEN[cls] = gen


_load_batch_field_gens()
