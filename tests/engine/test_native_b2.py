"""Native batch 2 (``native/src/hooks_b2.cpp``): tile hooks that read the path.

Builder, BunchOfGrapes, Cocktail, MapleLeaf, MutatingDNA, Telescope, PokerFace, JollyRoger,
Kangaroo, Zebra, Sushi, Tombstone, ErrorItem (tile + word) vs ``calc._score_fast`` /
``_score_ref`` (bit-exact score, int vs inf, nondeterministic flag), plus pinned-class fuzz
runs.
"""

from __future__ import annotations

import itertools
import os
import random
import sys
from pathlib import Path

import pytest

from cursed_words_solver.engine import calc as C
from cursed_words_solver.engine import native
from cursed_words_solver.engine.model import SEL_EN_PASSANT, SEL_TAKE

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402
from test_native_parity import BATCH1, _chess_rows, check, grid, gt, item, plan_of  # noqa: E402

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

BATCH2 = {"Builder", "BunchOfGrapes", "Cocktail", "MapleLeaf", "MutatingDNA", "Telescope", "PokerFace",
          "JollyRoger", "Kangaroo", "Zebra", "Sushi", "Tombstone", "ErrorItem"}
BIG = 2**62
COLOURS = ["Red", "Blue", "Purple", "Void", "Normal", "Glitch", "Shiny", "Green", "Mauve"]


@pytest.fixture(autouse=True)
def _restore():
    native.set_state_check(True)
    yield
    native.set_state_check(os.environ.get("CWS_NATIVE_CHECK") == "1")
    C.use_fastcalc(C.FASTCALC)


def _mixed_rows():
    """Colours (purple, void, glitch), repeated letters, consumable / glitch flags, chess,
    numbers, suited faces and a void tile."""
    E = gt
    return [
        [E(letter="q", suit="Hearts", value=2), E(letter="a", type="Red", flags=["was_consumable"]),
         E("Chess", piece="Rook", white=False, type="Blue"), E("Number", number=3, value=3, type="Purple")],
        [E(letter="a", type="Purple", value=4), E(letter="b", type="Void", flags=["was_glitch"]),
         E(letter="a", type="Red", value=-3), E("Chess", piece="Queen", white=True, suit="Spades")],
        [E("Blank", value=0, type="Green"), E(letter="k", suit="Clubs", type="Glitch", flags=["was_glitch"]),
         E(letter="b", type="Blue", flags=["was_consumable"]), E("BespokeCard", suit="Joker", type="Shiny")],
        [E(letter="e", type="Void", flags=["in_void"]), E("Chess", piece="Bishop", white=True),
         E(letter="j", suit="Diamonds", flags=["was_consumable", "was_glitch"]), E(letter="c", type="Red")],
    ]


def _paths(plan, kmax=3, limit=500, seed=0):
    n = len(plan.grid.tiles)
    out = [p for k in range(1, kmax + 1) for p in itertools.permutations(range(n), k)]
    random.Random(seed).shuffle(out)
    return out[:limit]


def _rand_paths(plan, count=400, seed=0, kmax=7):
    rng = random.Random(seed)
    n = len(plan.grid.tiles)
    return [rng.sample(range(n), rng.randint(1, min(kmax, n))) for _ in range(count)]


def _chess_paths(plan, count=500, seed=3):
    rng = random.Random(seed)
    chess = [t.idx for t in plan.grid.tiles if t.glyph == "chess"]
    out = []
    for _ in range(count):
        p = rng.sample(range(len(plan.grid.tiles)), rng.randint(0, 3)) + [rng.choice(chess)]
        p += rng.sample(range(len(plan.grid.tiles)), rng.randint(1, 4))
        out.append(tuple(dict.fromkeys(p)))
    return out


def _run(plan, paths, ref=True):
    nat = 0
    for p in paths:
        if check(plan, p, ref=ref) is not None:
            nat += 1
    return nat


# ---------------------------------------------------------------- registry

def test_registry_batch2():
    assert BATCH2 <= set(native.NATIVE_IDS)
    kinds = native._C.hook_kinds()
    for c in BATCH2:
        want = "TW" if c == "ErrorItem" else "T"
        assert kinds[c] == want and native.python_kinds(c) == want, c


@pytest.mark.parametrize("cls", sorted(BATCH2))
def test_compiles_native(cls):
    plan = plan_of(_mixed_rows(), stickers=[item(cls)])
    assert native.compile_reason(plan) is None
    assert check(plan, [0, 1, 2]) is not None


# ---------------------------------------------------------------- per-class values

@pytest.mark.parametrize("cls", sorted(BATCH2 - {"MutatingDNA", "ErrorItem"}))
@pytest.mark.parametrize("v", [0, 1, 2, -3, 7, BIG, -BIG])
def test_values(cls, v):
    plan = plan_of(_mixed_rows(), stickers=[item("ArtistsPalette", values=[2]), item(cls, values=[v])],
                   stamps=[item("SlySpy", values=[3])])
    assert native.compile_reason(plan) is None
    nat = _run(plan, _paths(plan, 3, 300, seed=abs(v) & 0xFFFF) + _rand_paths(plan, 100, seed=v & 0xFF))
    assert nat > (0 if abs(v) == BIG else 380)


@pytest.mark.parametrize("cls", ["MapleLeaf", "Telescope", "Tombstone", "ErrorItem"])
@pytest.mark.parametrize("colour", COLOURS)
def test_colours(cls, colour):
    plan = plan_of(_mixed_rows(), stickers=[item(cls, values=[2], colours=[colour]), item("Abacus", values=[1, 2])])
    assert native.compile_reason(plan) is None
    assert _run(plan, _paths(plan, 3, 300, seed=7) + _rand_paths(plan, 100, seed=8)) == 400


def test_bubble_tea_builder_cocktail_duplicates():
    # Many equal sreps / consumables / colours on one path (n >= 2, n == 1, first-of-colour).
    rows = [[gt(letter="a", type="Red", flags=["was_consumable"]) for _ in range(4)],
            [gt(letter="a"), gt(letter="b", flags=["was_consumable"]), gt(letter="a", type="Red"), gt(letter="b")],
            [gt("Number", number=2, value=2), gt("Number", number=2, value=2, type="Blue"), gt(letter="c"),
             gt("Number", number=-1, value=-1)]]
    st = [item("BunchOfGrapes"), item("Builder"), item("Cocktail", values=[3]), item("MapleLeaf", values=[2])]
    for order in (st, st[::-1]):
        plan = plan_of(rows, stickers=order)
        assert native.compile_reason(plan) is None
        assert _run(plan, _paths(plan, 3, 400, seed=2) + _rand_paths(plan, 300, seed=3, kmax=12)) == 700


@pytest.mark.parametrize("limit", [0, 1, 2, 3, 100, -1])
def test_maple_leaf_limit(limit):
    rows = [[gt(letter="a", type=c, value=i + 1) for i, c in enumerate(["Red", "Purple", "Normal", "Red", "Blue"])]]
    plan = plan_of(rows, stickers=[item("MapleLeaf", values=[limit]), item("Abacus")])
    paths = _paths(plan, 5, 600, seed=limit & 0xFF)
    assert _run(plan, paths) == len(paths) == 325


# ---------------------------------------------------------------- PokerFace

def test_poker_face_first_tile():
    E = gt
    firsts = [E(letter="j", suit="Hearts"), E(letter="q", suit="Spades"), E(letter="k", suit="Clubs"),
              E(letter="a", suit="Hearts"), E(letter="k"), E("Chess", piece="Queen", suit="Diamonds"),
              E("Chess", piece="King", suit="Hearts"), E("Chess", piece="Rook", suit="Hearts"),
              E("BespokeCard", suit="Joker"), E("Number", number=3, suit="Hearts"), E(letter="b", suit="Joker"),
              E("Arrow", letter="k", suit="Hearts")]
    rows = [firsts[:6], firsts[6:]]
    for v in (0, 1, 3, -2, BIG):
        plan = plan_of(rows, stickers=[item("PokerFace", values=[v]), item("ElectricGuitar", values=[2])],
                       stamps=[item("PokerFace", values=[2])])
        assert native.compile_reason(plan) is None
        paths = _paths(plan, 2, 200, seed=v & 0xFF)
        nat = _run(plan, paths)
        assert nat == len(paths) or (v == BIG and nat > 0)


# ---------------------------------------------------------------- selections

@pytest.mark.parametrize("cls,vals", [("JollyRoger", None), ("Kangaroo", [5]), ("Kangaroo", [0]), ("Kangaroo", [-3]),
                                      ("Kangaroo", [BIG]), ("Zebra", [3]), ("Zebra", [0]), ("Zebra", [-2]),
                                      ("Zebra", [BIG])])
def test_take_and_slide_hooks(cls, vals):
    plan = plan_of(_chess_rows(), stickers=[item(cls, values=vals), item("MysteriousAmulet", values=[1])],
                   consumable_rack_count=9)
    assert native.compile_reason(plan) is None
    paths = _chess_paths(plan)
    nat = _run(plan, paths)
    assert nat > (0 if (vals and BIG in vals) else 480)
    sels = [s for p in paths for s in plan.selections([plan.grid.tiles[i] for i in p], set())]
    assert {SEL_TAKE, SEL_EN_PASSANT} <= {s.method for s in sels}
    assert any(s.move_distance > 0 for s in sels)


def test_jolly_roger_rack_cap():
    for rack in (0, 9, 10, 12):
        plan = plan_of(_chess_rows(), stickers=[item("JollyRoger"), item("JollyRoger")], pin=item("EmptyJar"),
                       consumable_rack_count=rack)
        if native.compile_reason(plan) is not None:  # EmptyJar is batch 5: drop it
            plan = plan_of(_chess_rows(), stickers=[item("JollyRoger"), item("JollyRoger")], consumable_rack_count=rack)
        assert _run(plan, _chess_paths(plan, 200, seed=rack)) == 200


@pytest.mark.parametrize("extra", ["", "KingOfTheBridge", "Sicilian", "FullMoon"])
def test_selection_modes(extra):
    st = [item("Kangaroo", values=[4]), item("Zebra", values=[2]), item("JollyRoger")]
    kw = {}
    if extra == "Sicilian":
        kw["challenge_game_class"] = "SicilianDefense"
    elif extra:
        st.append(item(extra))
    plan = plan_of(_chess_rows(), stickers=st, **kw)
    assert native.compile_reason(plan) is None
    assert _run(plan, _chess_paths(plan, 400, seed=17)) == 400


# ---------------------------------------------------------------- adjacency (Sushi, Tombstone)

def _adj_rows():
    E = gt
    return [[E(letter="a", type="Void"), E(letter="b"), E(letter="c", type="Red"), E(letter="d", type="Void")],
            [E(letter="e", type="Blue"), E(letter="f"), E(letter="g", type="Purple"), E(letter="h")],
            [E(letter="i", type="Void", flags=["in_void"]), E(letter="j", type="Green"), E(letter="k"),
             E(letter="l", type="Red")],
            [E(letter="m"), E(letter="n", type="Void"), E(letter="o", type="Purple"), E(letter="p")]]


@pytest.mark.parametrize("wrap", ["", "HungrySnake", "scattered"])
def test_sushi_tombstone_adjacency(wrap):
    rows = _adj_rows()
    st = [item("Sushi", values=[3]), item("Tombstone", values=[2]), item("Tombstone", values=[1], colours=["Red"])]
    if wrap == "HungrySnake":
        st.append(item("HungrySnake"))
    elif wrap == "scattered":
        rows[3][3] = gt("ScatteredItem", item={"class": "HungrySnake", "levels": [1]})
    plan = plan_of(rows, stickers=st)
    assert native.compile_reason(plan) is None
    paths = _paths(plan, 2, 300, seed=4) + _rand_paths(plan, 200, seed=5)
    if wrap == "scattered":
        paths += [[15, i] for i in range(15)] + [[i, 15, (i + 4) % 15] for i in range(15)]
    assert _run(plan, paths) == len(paths)


@pytest.mark.parametrize("wrap", [False, True])
def test_adjacency_narrow_grids(wrap):
    E = gt
    for rows in ([[E(letter="a", type="Void")], [E(letter="b")], [E(letter="c", type="Red")]],
                 [[E(letter="a", type="Void"), E(letter="b", type="Red")]],
                 [[E(letter="a")]]):
        st = [item("Sushi", values=[2]), item("Tombstone", values=[5])] + ([item("HungrySnake")] if wrap else [])
        plan = plan_of(rows, stickers=st)
        assert native.compile_reason(plan) is None
        assert _run(plan, _paths(plan, 3, 100)) == len(_paths(plan, 3, 100))


# ---------------------------------------------------------------- Telescope prev words

def _hist(rows):
    return [dict({"score": 10, "skipped": False, "green_tile_count": 0, "red_tile_count": 0}, **r) for r in rows]


@pytest.mark.parametrize("colour", ["Red", "Blue", "Purple", "Void", "Mauve", None])
def test_telescope_prev_words(colour):
    hist = _hist([{"tile_types": ["red", "purple", "blue", "normal"]},
                  {"tile_types": ["Red", "mauve", "void"], "skipped": True},
                  {"red_tile_count": 3},                      # legacy: counts whatever the colour
                  {"tile_types": [], "red_tile_count": 2, "skipped": True},
                  {"tile_types": ["purple", "purple"]}])
    cols = None if colour is None else [colour]
    for v in (1, 4, -2, 0, BIG):
        plan = plan_of(_mixed_rows(), stickers=[item("Telescope", values=[v], colours=cols)],
                       stamps=[item("Telescope", values=[1])], historic_words_exact=hist)
        assert plan.prev_words and native.compile_reason(plan) is None
        nat = _run(plan, _paths(plan, 3, 250, seed=v & 0xFF))
        assert nat == 250 or (v == BIG and nat > 0)


def test_telescope_no_prev_words_and_huge_red_count():
    plan = plan_of(_mixed_rows(), stickers=[item("Telescope", values=[3])])
    assert _run(plan, _paths(plan, 3, 200)) == 200
    plan = plan_of(_mixed_rows(), stickers=[item("Telescope", values=[3])],
                   historic_words_exact=_hist([{"red_tile_count": 2**62}, {"red_tile_count": 2**62}]))
    assert native.compile_reason(plan) is not None  # extra beyond int64: plan stays on Python
    check(plan, [0, 1, 2])
    plan = plan_of(_mixed_rows(), stickers=[item("Telescope", values=[3])],
                   historic_words_exact=_hist([{"red_tile_count": 2**61}]))
    assert native.compile_reason(plan) is None
    for p in _paths(plan, 3, 200):
        check(plan, p)  # overflowing var * count: per-call fallback


# ---------------------------------------------------------------- MutatingDNA

@pytest.mark.parametrize("counts", [None, {}, {"a": 2, "B": 5, "q": 0}, {"a": -4, "k": 1, "zz": 9, "3": 7},
                                    {"a": 2**63 - 2, "b": 3}, {"a": True, "c": 2}, {"<cur:$>": 4, "e": -1}])
def test_dna_counts(counts):
    fields = {} if counts is None else {"LetterUseCounts": counts}
    rows = _mixed_rows()
    rows[3][3] = gt("Currency", letter="$")
    for reps in ({}, {"oh": 2}):
        st = [item("MutatingDNA", fields=fields)]
        if reps:
            st.insert(0, item("Overhand", values=[reps["oh"]]))
        plan = plan_of(rows, stickers=st, stamps=[item("MutatingDNA", fields=fields), item("RightHumanHand")],
                       pin=item("HumanHands", values=[1, 2]))
        assert native.compile_reason(plan) is None
        paths = _paths(plan, 3, 300, seed=1) + _rand_paths(plan, 200, seed=2, kmax=10)
        nat = _run(plan, paths, ref=False)
        big = counts is not None and any(type(v) is int and v > 2**62 for v in counts.values())
        assert nat > (0 if big else len(paths) - 1)


def test_dna_bad_state_falls_back():
    for v in ([1, 2], "abc", 3):
        plan = plan_of(_mixed_rows(), stickers=[item("MutatingDNA", fields={"LetterUseCounts": v})])
        assert native.compile_reason(plan) is not None  # (Python itself raises on a hit)


# ---------------------------------------------------------------- ErrorItem

@pytest.mark.parametrize("used", [None, 0, 1, 3, -2, True, 2**63 - 1])
@pytest.mark.parametrize("broken", [None, False, True, 0, 2])
def test_error_item_state(used, broken):
    fields = {}
    if used is not None:
        fields["NumberOfGlitchTilesUsed"] = used
    if broken is not None:
        fields["IsBroken"] = broken
    plan = plan_of(_mixed_rows(), stickers=[item("ErrorItem", fields=fields), item("Abacus", values=[0, 2])])
    assert native.compile_reason(plan) is None
    paths = _paths(plan, 3, 200, seed=3)
    nat = _run(plan, paths)
    assert nat == 200 or used == 2**63 - 1  # used + 1 overflows: per-call fallback


def test_error_item_nondeterministic_and_repeats():
    rows = _mixed_rows()
    for colours in (None, ["Glitch"], ["Red"], ["Purple"], ["Mauve"]):
        st = [item("Overhand", values=[2]), item("ErrorItem", colours=colours)]
        sp = [item("ErrorItem", fields={"NumberOfGlitchTilesUsed": 1}), item("RightHumanHand")]
        for extra in ({}, {"hourglass_count": 1}):
            plan = plan_of(rows, stickers=st, stamps=sp, pin=item("HumanHands", values=[1, 2]), **extra)
            assert native.compile_reason(plan) is None
            nd = set()
            for p in _paths(plan, 3, 300, seed=9):
                got = check(plan, p, ref=False)
                assert got is not None
                nd.add(got[1])
            assert nd == {True, False}


def test_error_item_glitch_used_none_falls_back():
    plan = plan_of(_mixed_rows(), stickers=[item("ErrorItem", fields={"NumberOfGlitchTilesUsed": None})])
    assert native.compile_reason(plan) is not None


# ---------------------------------------------------------------- inf / negatives / ordering

def test_inf_and_negative_paths():
    rows = _mixed_rows()
    rows[0][0] = gt(letter="q", suit="Hearts", value="inf")
    rows[1][2] = gt(letter="a", type="Red", value="-inf")
    rows[2][2] = gt(letter="b", type="Blue", value=-4 * 10**18, flags=["was_consumable"])
    st = [item("Builder"), item("BunchOfGrapes"), item("Cocktail", values=[0]), item("MapleLeaf", values=[BIG]),
          item("Telescope", values=[-1])]
    sp = [item("Sushi", values=[2]), item("Tombstone", values=[-BIG]), item("PokerFace", values=[-1]),
          item("MutatingDNA", fields={"LetterUseCounts": {"a": 5, "b": -2}}), item("ErrorItem")]
    plan = plan_of(rows, stickers=st, stamps=sp, pin=item("Kangaroo", values=[3]), money=-(2**62))
    assert native.compile_reason(plan) is None
    assert _run(plan, _paths(plan, 3, 500, seed=31), ref=False) > 0


def test_all_classes_hourglass_repeats():
    st = [item("Overhand", values=[1]), item("Builder"), item("Cocktail", values=[2]), item("MapleLeaf", values=[1]),
          item("Telescope", values=[2])]
    sp = [item("Sushi"), item("RightHumanHand"), item("Tombstone", values=[1]), item("PokerFace"),
          item("MutatingDNA")]
    hist = _hist([{"tile_types": ["red", "blue"]}, {"red_tile_count": 1}])
    for extra in ({}, {"hourglass_count": 1}, {"hourglass_count": 2}):
        plan = plan_of(_mixed_rows(), stickers=st, stamps=sp, pin=item("ErrorItem"), money=3,
                       historic_words_exact=hist, **extra)
        assert native.compile_reason(plan) is None
        assert _run(plan, _paths(plan, 3, 300, seed=21) + _rand_paths(plan, 200, seed=22), ref=False) == 500


def test_scattered_batch2_items():
    rows = _mixed_rows()
    rows[3][0] = gt("ScatteredItem", item={"class": "Telescope", "levels": [2]})
    rows[0][1] = gt("ScatteredItem", item={"class": "MapleLeaf", "levels": [1]})
    rows[2][0] = gt("ScatteredItem", item={"class": "Zebra", "levels": [3]})
    plan = plan_of(rows, stickers=[item("Tombstone"), item("Cocktail")], stamps=[item("CableCar")])
    assert native.compile_reason(plan) is None
    paths = _paths(plan, 3, 400, seed=41)
    assert _run(plan, paths, ref=False) == len(paths)


# ---------------------------------------------------------------- fuzz

def test_fuzz_batch2():
    F.PY_DIFFS.clear()
    # Pinned class list: other batches' registrations must not change this random stream.
    tot = F.fuzz(seed=22, plans=160, paths_per_plan=40, classes=sorted(BATCH2 | BATCH1))
    assert tot["bad"] == []
    assert tot["compiled"] > tot["plans"] * 0.85
    assert tot["native"] > tot["plans"] * 15


def test_fuzz_batch2_only():
    tot = F.fuzz(seed=23, plans=120, paths_per_plan=40, classes=sorted(BATCH2))
    assert tot["bad"] == []
    assert tot["native"] > tot["plans"] * 15
