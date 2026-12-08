"""Native batch 4 (``native/src/hooks_b4.cpp``): path-shape / colour / letter word hooks and
the GoldenRecord submission hook vs ``calc._score_fast`` / ``_score_ref`` (bit-exact score,
int vs inf, nondeterministic flag), plus a pinned-class fuzz run.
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
from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, ITEMS

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402
from test_native_parity import BATCH1, check, gt, item, plan_of  # noqa: E402

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

BATCH4 = {"Axe", "BabyBottle", "BarOfSoap", "Blueberries", "Bone", "Boomerang", "CherryPie", "CircusTent",
          "ConfettiItem", "Dango", "Egg", "FerrisWheel", "FullBattery", "GraduationCap", "HamSandwich",
          "HeartOnFire", "HungryHippo", "LuckyScarf", "NewEruptingVolcano", "Newspaper", "Onigiri", "OrnateKey",
          "PairOfSocks", "Rainbow", "UnderConstruction", "WheezyVixen", "WindChime", "Wrestlers", "WrigglyWorm",
          "YellowGlasses", "Pneumonia", "Footprints", "HeadInTheClouds", "Ruler", "Avocado",
          "BlessingOfTheFairies", "ChequeredFlag", "TileNinja", "ShavedIce", "CoinPurse", "Lollipop",
          "GoldenRecord"}
COLOUR_CLASSES = ("Blueberries", "CherryPie", "CircusTent", "HeartOnFire", "LuckyScarf", "PairOfSocks")
BIG = 2**62
VALUES = [0, 1, -3, 7, 150, BIG, -BIG]


@pytest.fixture(autouse=True)
def _restore():
    native.set_state_check(True)
    yield
    native.set_state_check(os.environ.get("CWS_NATIVE_CHECK") == "1")
    C.use_fastcalc(C.FASTCALC)


def _rows():
    """Colours (purple, normal, gold, void, green), numbers / fractions, blanks, vowels, v..z,
    repeated sreps, suits (joker included), consumable flags."""
    E = gt
    wc = ["was_consumable"]
    return [
        [E(letter="a", type="Red", suit="Hearts", flags=wc), E("Number", number=3, type="Blue"), E("Blank"),
         E(letter="e", type="Purple", suit="Clubs")],
        [E("Fraction", fraction=[1, 2], type="Red"), E(letter="v", suit="Spades"), E("Blank", type="Red"),
         E("BespokeCard", suit="Joker", type="Gold")],
        [E(letter="o", type="Blue", suit="Diamonds", flags=wc), E(letter="x", type="Gold"),
         E(letter="a", suit="Hearts"), E("Number", number=0, type="Red", flags=wc)],
        [E(letter="i", type="Green", suit="Hearts"), E(letter="a", type="Red"), E(letter="z", type="Void"),
         E("Number", number=-4, type="Purple", suit="Spades", flags=wc)],
    ]


def _paths(n=16, short=3, limit=150, long=60, seed=0):
    rng = random.Random(seed)
    out = [p for k in range(1, short + 1) for p in itertools.permutations(range(n), k)]
    rng.shuffle(out)
    out = out[:limit]
    for _ in range(long):
        out.append(tuple(rng.sample(range(n), rng.randint(4, n))))
    # Every number tile / every suited tile / every vowel, in a few orders.
    for sel in ([1, 4, 11, 15], [0, 3, 5, 7, 8], [0, 3, 5, 7, 8, 10], [0, 3, 8, 12, 15], [0, 8, 12, 13, 3]):
        out.append(tuple(sel))
        out.append(tuple(reversed(sel)))
    return out


def _vals(cls, v):
    return [v] * len(ITEMS[CLASS_TO_SLUG[cls]].components)


def _run(plan, paths, ref=True):
    return sum(check(plan, p, ref=ref) is not None for p in paths)


# ---------------------------------------------------------------- registry

def test_registry_batch4():
    assert BATCH4 <= set(native.NATIVE_IDS)
    kinds = native._C.hook_kinds()
    for c in BATCH4:
        want = "S" if c == "GoldenRecord" else "W"
        assert kinds[c] == want, c
        assert native.python_kinds(c) == want, c


@pytest.mark.parametrize("cls", sorted(BATCH4))
def test_compiles_native(cls):
    plan = plan_of(_rows(), stickers=[item(cls)])
    assert native.compile_reason(plan) is None
    assert check(plan, [0, 1, 2]) is not None


# ---------------------------------------------------------------- every hook, value sweep

@pytest.mark.parametrize("v", VALUES)
@pytest.mark.parametrize("cls", sorted(BATCH4))
def test_values(cls, v):
    plan = plan_of(_rows(), stickers=[item(cls, values=_vals(cls, v)), item("MysteriousAmulet", values=[2])],
                   money=3)
    assert native.compile_reason(plan) is None
    paths = _paths(seed=sum(map(ord, cls)))
    nat = _run(plan, paths)
    if abs(v) < 2**40:
        assert nat == len(paths)  # big values: overflowing products fall back per call


@pytest.mark.parametrize("cls", COLOUR_CLASSES)
@pytest.mark.parametrize("cols", [None, [], ["Red"], ["Blue"], ["Purple"], ["Normal"], ["Mauve"], ["Void"],
                                  ["Gold"], ["Red", "Blue"], ["Green", "Gold"], ["Blue", "Red", "Normal", "Gold"],
                                  ["Mauve", "Red"], [None, "Red"]])
def test_colours(cls, cols):
    plan = plan_of(_rows(), stickers=[item(cls, values=_vals(cls, 3), colours=cols)])
    assert native.compile_reason(plan) is None
    paths = _paths(limit=250, long=80, seed=7)
    assert _run(plan, paths) == len(paths)


def test_shape_branches():
    """Path-shape predicates both ways: jumps 0 / 3+, no adjacent pair, n == 1 / >= 10,
    first == last srep, consecutive equal sreps, exactly 2 blanks / 5 suited tiles."""
    st = [item("Footprints", values=[3]), item("HeadInTheClouds"), item("Ruler"), item("HamSandwich", values=[9]),
          item("YellowGlasses", values=[250])]
    sp = [item("WrigglyWorm", values=[300]), item("WindChime", values=[2]), item("BabyBottle", values=[400]),
          item("Wrestlers", values=[175]), item("FerrisWheel", values=[220])]
    plan = plan_of(_rows(), stickers=st, stamps=sp, pin=item("Boomerang", values=[4]))
    assert native.compile_reason(plan) is None
    explicit = [
        (0, 5, 10, 15), (0, 15, 3, 12, 6),        # adjacent chain, all jumps
        (0, 10), (10, 13), (13, 10, 0), (0, 13),  # first == last srep / consecutive equal sreps
        (2, 6), (2, 6, 0), (2, 1, 6),             # exactly two blanks
        (0, 3, 5, 7, 8), (0, 3, 5, 7, 8, 10),     # five / six suited tiles
        (7, 3), (7, 7 - 4), (0, 12), (3, 15),     # joker vs suit, equal suits, distinct suits
        tuple(range(10)), tuple(range(16)), tuple(range(9)),
        (1,), (4,), (11, 1), (1, 6, 15),          # boomerang numbers
    ]
    for p in explicit + _paths(limit=300, long=200, seed=5):
        assert check(plan, p) is not None


# ---------------------------------------------------------------- state

STATE_CASES = {
    "Ruler": "Distance", "ShavedIce": "Freezes", "TileNinja": "ConsumableTilesUsed", "CoinPurse": "Count",
    "Lollipop": "Bonus", "Avocado": "IsMushy",
}
NONE_FALLS_BACK = {"Ruler", "ShavedIce", "TileNinja"}


@pytest.mark.parametrize("val", ["absent", None, 0, 1, -3, 5, 40, True, False, BIG, -BIG, 2**63 - 1, 2.5, "3"])
@pytest.mark.parametrize("cls", sorted(STATE_CASES))
def test_state(cls, val):
    fields = {} if val == "absent" else {STATE_CASES[cls]: val}
    plan = plan_of(_rows(), stickers=[item(cls, fields=fields), item("Overhand", values=[2])],
                   stamps=[item(cls, fields=fields)])
    reason = native.compile_reason(plan)
    plain_int = val == "absent" or type(val) is int
    if val is None:
        assert (reason is not None) == (cls in NONE_FALLS_BACK)
    elif type(val) is bool:
        assert (reason is not None) == (cls == "Lollipop")
    elif plain_int:
        assert reason is None
    else:
        assert reason is not None  # float / str: generic state fallback
    if reason is not None:
        return  # Python-only (it may itself raise on None / str arithmetic)
    paths = _paths(limit=120, long=40, seed=11)
    nat = _run(plan, paths)
    if not isinstance(val, int) or abs(val) < 2**40:
        assert nat == len(paths)


@pytest.mark.parametrize("oh", [-1, 0, 1, 3])
@pytest.mark.parametrize("hb", [0, 2])
@pytest.mark.parametrize("dist", [None, 0, -7, 4])
def test_ruler_repeats_accumulate(oh, hb, dist):
    """Ruler is stateful: distance grows with every repeat (Overhand / Human Boy) in a call,
    and restarts from the exported value on the next call."""
    f = {} if dist is None else {"Distance": dist}
    plan = plan_of(_rows(), stickers=[item("Overhand", values=[oh]), item("Ruler", fields=f)],
                   stamps=[item("Ruler", fields=f), item("RightHumanHand"), item("Bone", values=[150])],
                   pin=item("HumanHands", values=[1, hb]), grid_number_exact=4)
    assert native.compile_reason(plan) is None
    paths = _paths(limit=60, long=60, seed=13)
    for _ in range(2):  # second pass: per-call state reset
        assert _run(plan, paths) == len(paths)


def test_hourglass_and_scattered():
    rows = _rows()
    rows[2][1] = gt("ScatteredItem", item={"class": "Ruler", "levels": [1]})
    rows[1][2] = gt("ScatteredItem", item={"class": "Bone", "levels": [2]})
    rows[0][2] = gt("ScatteredItem", item={"class": "GoldenRecord", "levels": [1]})
    st = [item("Ruler", fields={"Distance": 2}), item("CherryPie"), item("Rainbow", values=[1, 6]),
          item("Hourglass"), item("Lollipop", fields={"Bonus": 12})]
    for hg in (None, 1, 2, 3):
        ex = {} if hg is None else {"hourglass_count": hg}
        plan = plan_of(rows, stickers=st, stamps=[item("GoldenRecord"), item("BarOfSoap"), item("Dango")],
                       consumable_rack_count=9, **ex)
        assert native.compile_reason(plan) is None
        paths = _paths(limit=150, long=80, seed=17)
        assert _run(plan, paths) == len(paths)


@pytest.mark.parametrize("gn", [1, 2, 7])
@pytest.mark.parametrize("bosses", [None, 0, 1, 3, BIG])
def test_plan_scalars(gn, bosses):
    ex = {} if bosses is None else {"cursed_bosses_defeated_count": bosses}
    plan = plan_of(_rows(), stickers=[item("ChequeredFlag", values=[4]), item("BlessingOfTheFairies"),
                                      item("ChequeredFlag", values=[BIG])], grid_number_exact=gn, **ex)
    assert native.compile_reason(plan) is None
    paths = _paths(limit=60, long=20, seed=19)
    nat = _run(plan, paths)
    if gn != 1 and bosses != BIG:
        assert nat == len(paths)


def test_consumables_cap():
    for rack in (0, 8, 10, 12):
        plan = plan_of(_rows(), stickers=[item("BarOfSoap"), item("GoldenRecord"), item("BarOfSoap")],
                       consumable_rack_count=rack)
        assert native.compile_reason(plan) is None
        paths = _paths(limit=40, long=20, seed=rack)
        assert _run(plan, paths) == len(paths)
    check(plan, [])


def test_empty_path():
    st = [item(c, values=_vals(c, 5)) for c in ("Newspaper", "OrnateKey", "Dango", "HeartOnFire", "Avocado")]
    sp = [item(c, values=_vals(c, 5)) for c in ("TileNinja", "HungryHippo", "BlessingOfTheFairies", "YellowGlasses",
                                                 "ConfettiItem")]
    plan = plan_of(_rows(), stickers=st, stamps=sp, pin=item("GoldenRecord"))
    assert native.compile_reason(plan) is None
    check(plan, [])  # the frame may route an empty path to Python; parity either way
    assert _run(plan, _paths(limit=80, long=40, seed=23)) > 0


# ---------------------------------------------------------------- fuzz

def test_fuzz_batch4(monkeypatch):
    # CursedVHS (a frame class) upgrades its scattered pool items to its own var: with the
    # fuzzer's big values (2**62) Python's make_item loops ~2**62 times once batch-4 pool
    # classes are scattered.  Keep its values small, like the repeat classes'.
    monkeypatch.setattr(F, "REPEAT_CLASSES", F.REPEAT_CLASSES + ("CursedVHS",))
    F.PY_DIFFS.clear()
    # Pinned class list: other batches' registrations must not change this random stream.
    tot = F.fuzz(seed=44, plans=160, paths_per_plan=40, classes=sorted(BATCH4 | BATCH1))
    assert tot["bad"] == []
    assert tot["compiled"] > tot["plans"] * 0.5
    assert tot["native"] > tot["plans"] * 10
