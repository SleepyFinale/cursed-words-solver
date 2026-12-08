"""Native batch 3 (``native/src/hooks_b3.cpp``): curse-type / cursed / take word hooks.

JackOLantern, MischievousImp, Postbox, Broom, CreakyChair, CrystalBall, Oden, ClapperBoard,
SuperEight, Dagger, MovieCamera vs ``calc._score_fast`` / ``_score_ref`` (bit-exact score,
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
from cursed_words_solver.engine.model import SEL_EN_PASSANT, SEL_TAKE

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402
from test_native_parity import BATCH1, _chess_rows, check, grid, gt, item, plan_of  # noqa: E402

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

BATCH3 = {"Broom", "ClapperBoard", "CreakyChair", "CrystalBall", "Dagger", "JackOLantern", "MischievousImp",
          "MovieCamera", "Oden", "Postbox", "SuperEight"}
CURSES = ["Card", "Chess", "Currency", "Arrow", "Number", "Blank", "ScatteredItem", "Wobbly"]
BIG = 2**62


@pytest.fixture(autouse=True)
def _restore():
    native.set_state_check(True)
    yield
    native.set_state_check(os.environ.get("CWS_NATIVE_CHECK") == "1")
    C.use_fastcalc(C.FASTCALC)


def _mixed_rows():
    """Every base curse type, cursed and clean tiles, chess pieces for takes, a glitch tile."""
    E = gt
    return [
        [E(letter="a"), E("Chess", piece="Rook", white=False), E("Number", number=3), E("Currency", letter="$")],
        [E("Blank"), E("Arrow", letter="b"), E(letter="c", suit="Hearts"), E("BespokeCard", suit="Joker")],
        [E("Fraction", fraction=[1, 2]), E(letter="d", type="Glitch"), E("Chess", piece="King", white=True),
         E(letter="e", type="Red")],
        [E("ScatteredItem", item={"class": "Hourglass", "levels": [1]}), E(letter="f"),
         E("Chess", piece="Pawn", white=False), E("Chess", piece="King", white=False)],
    ]


def _paths(plan, kmax=3, limit=500, seed=0):
    n = len(plan.grid.tiles)
    out = [p for k in range(1, kmax + 1) for p in itertools.permutations(range(n), k)]
    random.Random(seed).shuffle(out)
    return out[:limit]


def _chess_paths(plan, count=500, seed=3):
    rng = random.Random(seed)
    chess = [t.idx for t in plan.grid.tiles if t.glyph == "chess"]
    out = []
    for _ in range(count):
        p = [rng.choice(chess)] + rng.sample(range(len(plan.grid.tiles)), rng.randint(1, 5))
        out.append(tuple(dict.fromkeys(p)))
    return out


def _takes(plan, path):
    tiles = [plan.grid.tiles[i] for i in path]
    return [s.method for s in plan.selections(tiles, set())]


def _run(plan, paths, ref=True):
    nat = 0
    for p in paths:
        if check(plan, p, ref=ref) is not None:
            nat += 1
    return nat


# ---------------------------------------------------------------- registry

def test_registry_batch3():
    assert BATCH3 <= set(native.NATIVE_IDS)
    kinds = native._C.hook_kinds()
    assert all(kinds[c] == "W" for c in BATCH3)
    assert all(native.python_kinds(c) == "W" for c in BATCH3)


@pytest.mark.parametrize("cls", sorted(BATCH3))
def test_compiles_native(cls):
    plan = plan_of(_mixed_rows(), stickers=[item(cls)])
    assert native.compile_reason(plan) is None
    assert check(plan, [0, 1, 2]) is not None


# ---------------------------------------------------------------- curse-mask / cursed hooks

@pytest.mark.parametrize("cls", ["Broom", "CreakyChair", "Oden", "JackOLantern", "MischievousImp", "Postbox"])
@pytest.mark.parametrize("v", [0, 1, 2, -3, 7, 150, BIG])
def test_curse_hooks_values(cls, v):
    plan = plan_of(_mixed_rows(), stickers=[item(cls, values=[v]), item("MysteriousAmulet", values=[2])],
                   money=3)
    assert native.compile_reason(plan) is None
    nat = _run(plan, _paths(plan, 3, 400, seed=v & 0xFFFF))
    if v != BIG or cls in ("Broom", "Oden"):  # Broom mult(var) / Oden mult(100k) never overflow a hook
        assert nat > 300
    else:
        assert nat > 0  # overflowing products fall back per call


def test_curse_hooks_branches():
    """Each predicate both ways: masks equal / differ / empty, k = 0 / 1 / >= 3, all / none cursed."""
    rows = _mixed_rows()
    st = [item("Broom", values=[250]), item("Oden"), item("CreakyChair", values=[3]), item("MischievousImp", values=[2]),
          item("Postbox", values=[4])]
    plan = plan_of(rows, stickers=st, pin=item("JackOLantern", values=[5]))
    assert native.compile_reason(plan) is None
    hit = set()
    for p in _paths(plan, 4, 1500, seed=1):
        tiles = [plan.grid.tiles[i] for i in p]
        got = check(plan, p)
        assert got is not None
        masks = [frozenset(t.curse_types(False)) for t in tiles]
        k = len(frozenset().union(*masks))
        hit.add(("k", min(k, 3)))
        hit.add(("broom", len(p) >= 2 and bool(masks[0]) and bool(masks[-1]) and masks[0] != masks[-1]))
    assert {("k", 0), ("k", 1), ("k", 2), ("k", 3), ("broom", True), ("broom", False)} <= hit
    # All-cursed and none-cursed paths explicitly (Imp / Postbox / JackOLantern).
    assert check(plan, [1, 2, 3]) is not None   # chess, number, currency: all cursed
    assert check(plan, [0, 13, 11]) is not None  # letters only: none cursed
    assert check(plan, [0, 1]) is not None       # mixed


def test_oden_zero_kinds_multiplies_by_zero():
    plan = plan_of(grid(3), stickers=[item("Oden"), item("Abacus")])
    got = check(plan, [0, 1, 2])
    assert got is not None and got[0] == 0


def test_wobbly_from_selection():
    """Variable-letter / wobbly tiles: Wobbly bit (selection form) vs ctx.cursed."""
    rows = grid(4)
    rows[1][1] = gt(letter="a", flags=["variable_letter"])
    rows[2][2] = gt(letter="e", flags=["wobbly"])
    st = [item("Oden"), item("CrystalBall", fields={"ChosenCurseType": "Wobbly"}), item("Broom", values=[300]),
          item("CreakyChair"), item("Postbox", values=[2])]
    plan = plan_of(rows, stickers=st, pin=item("MischievousImp", values=[3]))
    assert native.compile_reason(plan) is None
    assert _run(plan, _paths(plan, 3, 600, seed=5)) == 600


# ---------------------------------------------------------------- CrystalBall

@pytest.mark.parametrize("chosen", CURSES + ["Dice", "chess", "", None, 3, True])
def test_crystal_ball_choices(chosen):
    fields = {} if chosen is None else {"ChosenCurseType": chosen}
    plan = plan_of(_mixed_rows(), stickers=[item("CrystalBall", values=[9], fields=fields), item("Abacus")])
    assert native.compile_reason(plan) is None
    paths = _paths(plan, 2, 300, seed=11)  # 16 + 16*15 = 256 paths of length <= 2
    assert len(paths) == 256 and _run(plan, paths) == len(paths)


@pytest.mark.parametrize("v", [0, -5, BIG, -BIG])
def test_crystal_ball_values(v):
    plan = plan_of(_mixed_rows(), stickers=[item("CrystalBall", values=[v], fields={"ChosenCurseType": "Number"})])
    assert _run(plan, _paths(plan, 3, 300, seed=12)) == 300


# ---------------------------------------------------------------- take hooks

@pytest.mark.parametrize("cls,vals", [
    ("ClapperBoard", [0]), ("ClapperBoard", [3]), ("ClapperBoard", [-2]), ("ClapperBoard", [BIG]),
    ("SuperEight", None), ("SuperEight", [0, 0]), ("SuperEight", [1, -7]), ("SuperEight", [1, BIG]),
    ("Dagger", [5]), ("Dagger", [0]), ("Dagger", [-9]), ("Dagger", [BIG]),
    ("MovieCamera", [0]), ("MovieCamera", [1]), ("MovieCamera", [2]), ("MovieCamera", [99]), ("MovieCamera", [-1]),
])
def test_take_hooks(cls, vals):
    plan = plan_of(_chess_rows(), stickers=[item(cls, values=vals), item("MysteriousAmulet", values=[1])])
    assert native.compile_reason(plan) is None
    paths = _chess_paths(plan)
    nat = _run(plan, paths)
    assert nat > (0 if (vals and BIG in vals) else 450)
    methods = [m for p in paths for m in _takes(plan, p)]
    assert SEL_TAKE in methods and SEL_EN_PASSANT in methods


def test_take_counts_covered():
    """Paths with 0, 1 and >= 2 takes and king captures exist for the take hooks."""
    plan = plan_of(_chess_rows(), stickers=[item("ClapperBoard", values=[2]), item("SuperEight"), item("Dagger"),
                                            item("MovieCamera", values=[1])])
    counts = set()
    king = False
    for p in _chess_paths(plan, 2000, seed=9):
        m = _takes(plan, p)
        counts.add(min(sum(x in (SEL_TAKE, SEL_EN_PASSANT) for x in m), 2))
        king |= any(x == SEL_TAKE and plan.grid.tiles[i].glyph == "chess" and plan.grid.tiles[i].piece == "king"
                    for x, i in zip(m, p))
        assert check(plan, p) is not None
    assert counts == {0, 1, 2}
    assert king


@pytest.mark.parametrize("seed_bonus", [None, 0, 7, -7, -15, 2**63 - 5])
def test_movie_camera_state_and_repeats(seed_bonus):
    """Seeded bonus, accumulation over Overhand / Human Boy repeats and two cameras, Hourglass."""
    fields = {} if seed_bonus is None else {"WordScoreBonus": seed_bonus}
    for extra in ({}, {"hourglass_count": 1}):
        plan = plan_of(_chess_rows(), stickers=[item("Overhand", values=[2]), item("MovieCamera", values=[1], fields=fields)],
                       stamps=[item("MovieCamera", values=[2], fields=fields), item("RightHumanHand"),
                               item("MovieCamera", values=[3])], **extra)
        assert native.compile_reason(plan) is None
        nat = _run(plan, _chess_paths(plan, 300, seed=4), ref=False)
        assert nat > (0 if seed_bonus == 2**63 - 5 else 250)


def test_movie_camera_none_and_bool_bonus_fall_back():
    for v in (None, True):
        plan = plan_of(_chess_rows(), stickers=[item("MovieCamera")])
        plan.stickers[0].state["bonus"] = v
        C._PLAN_CACHE.pop(id(plan), None) if hasattr(C, "_PLAN_CACHE") else None
        reason = native.compile_reason(plan)
        assert reason is not None and reason.startswith("state:MovieCamera"), reason


def test_hourglass_and_repeats_all_classes():
    rows = _mixed_rows()
    st = [item("Overhand", values=[1]), item("JackOLantern", values=[4]), item("Oden"), item("CrystalBall",
          fields={"ChosenCurseType": "Card"}), item("SuperEight")]
    sp = [item("Broom"), item("RightHumanHand"), item("MischievousImp", values=[2]), item("Postbox", values=[3]),
          item("CreakyChair")]
    for extra in ({}, {"hourglass_count": 1}, {"hourglass_count": 2}):
        plan = plan_of(rows, stickers=st, stamps=sp, pin=item("Dagger"), money=2, **extra)
        assert native.compile_reason(plan) is None
        assert _run(plan, _paths(plan, 3, 400, seed=21), ref=False) == 400


def test_inf_and_negative_paths():
    rows = _mixed_rows()
    rows[0][0] = gt(letter="a", value="inf")
    rows[2][3] = gt(letter="e", value="-inf", type="Red")
    rows[1][2] = gt(letter="c", suit="Hearts", value=-4 * 10**18)
    st = [item("Broom", values=[BIG]), item("Oden"), item("Postbox", values=[0]), item("MischievousImp", values=[-1])]
    plan = plan_of(rows, stickers=st, pin=item("JackOLantern", values=[-BIG]), money=-(2**62))
    assert native.compile_reason(plan) is None
    assert _run(plan, _paths(plan, 3, 500, seed=31)) > 0


# ---------------------------------------------------------------- fuzz

def test_fuzz_batch3():
    F.PY_DIFFS.clear()
    # Pinned class list: other batches' registrations must not change this random stream.
    tot = F.fuzz(seed=33, plans=160, paths_per_plan=40, classes=sorted(BATCH3 | BATCH1))
    assert tot["bad"] == []
    assert tot["compiled"] > tot["plans"] * 0.9
    assert tot["native"] > tot["plans"] * 15


def test_fuzz_batch3_only():
    # Seed note: some streams (34-36) draw a CursedVHS with a huge value next to a scattered
    # curse-build item, and calc._scatter_level then makes make_item() loop up to 2**62
    # upgrades (a native_fuzz generator hazard, not a scorer bug).  37 avoids it.
    tot = F.fuzz(seed=37, plans=120, paths_per_plan=40, classes=sorted(BATCH3))
    assert tot["bad"] == []
    assert tot["native"] > tot["plans"] * 15
