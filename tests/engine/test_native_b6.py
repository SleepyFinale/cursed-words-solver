"""Batch 6 native hooks (poker word hooks + Scissors) vs ``calc._score_fast`` / ``_score_ref``.

Classes: Giraffe (Slide), Peacock, Pear, PeasOfAPod, Kadomatsu, Hanafuda, LasVegas and
Scissors (a whole ApplyItemToScore replacement).  Synthetic plans cover every branch
(martini via inventory and via a scattered tile, jokers, number / letter straights, Hanafuda
levels and void / on-path tiles, LasVegas' ``min(var, 4)``, zero / negative / huge values,
int64 overflow -> fallback, +-inf tiles, repeats, Hourglass), then two fuzz runs: the shared
board generator and a poker-dense one.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

from cursed_words_solver.engine import native
from cursed_words_solver.engine.calc import EnginePlan

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402
from test_native_parity import BATCH1, _restore, all_paths, check, gt, item, plan_of  # noqa: E402,F401

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

BATCH6 = {"Giraffe", "Hanafuda", "Kadomatsu", "LasVegas", "Peacock", "Pear", "PeasOfAPod", "Scissors"}
BIG = 2**62
I64MAX = 2**63 - 1


def card(letter="a", suit="Hearts", **kw) -> dict:
    return gt(letter=letter, suit=suit, **kw)


def num(n, suit="Clubs", **kw) -> dict:
    return gt("Number", number=n, suit=suit, **kw)


def joker(**kw) -> dict:
    return gt("BespokeCard", suit="Joker", **kw)


def poker_grid() -> list[list[dict]]:
    """4x4: letter straights (a..e, one suit and mixed), duplicate ranks, numbers, jokers,
    unsuited tiles and one void tile."""
    return [
        [card("a", "Hearts"), card("b", "Hearts"), card("c", "Hearts"), card("d", "Hearts")],
        [card("e", "Spades"), card("a", "Clubs"), card("a", "Diamonds", value=3), joker(value=2)],
        [num(3), num(4, "Hearts"), num(5), joker()],
        [gt(letter="a"), num(3, "Spades"), card("c", "Clubs", flags=["in_void"]), card("x", "Weird")],
    ]


def run(plan: EnginePlan, ks=(1, 2, 3, 4, 5), limit=300, ref=True) -> tuple[int, int]:
    assert native.compile_reason(plan) is None, native.compile_reason(plan)
    nat = fb = 0
    for k in ks:
        for p in all_paths(plan, k, limit):
            got = check(plan, p, ref=ref)
            if got is None:
                fb += 1
            else:
                nat += 1
    return nat, fb


def test_registry_batch6():
    import cws_native

    kinds = cws_native.hook_kinds()
    for cls in BATCH6 - {"Scissors"}:
        assert kinds[cls] == "W", cls
    assert kinds["Scissors"] == "A"
    assert not any(c in native.KIND_MISMATCH for c in BATCH6)


@pytest.mark.parametrize("cls", sorted(BATCH6))
@pytest.mark.parametrize("values", [None, [0], [-3], [1], [2], [3], [4], [7]])
def test_each_class_default_and_edge_values(cls, values):
    plan = plan_of(poker_grid(), stickers=[item(cls, values=values)], money=5)
    nat, fb = run(plan)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", sorted(BATCH6))
def test_martini_inventory(cls):
    plan = plan_of(poker_grid(), stickers=[item("Martini"), item(cls)])
    nat, fb = run(plan)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", ["Peacock", "Giraffe"])
def test_martini_scattered_on_path(cls):
    rows = poker_grid()
    rows[3][0] = gt("ScatteredItem", item={"class": "Martini", "levels": [1]})
    plan = plan_of(rows, stickers=[item(cls, values=[3])])
    nat, fb = run(plan, ks=(3, 4, 5))
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("lv", [1, 2, 3, 4, 0, -1])
@pytest.mark.parametrize("values", [None, [0], [-5]])
def test_hanafuda_levels(lv, values):
    plan = plan_of(poker_grid(), stickers=[item("Hanafuda", values=values, levels=[lv])])
    nat, fb = run(plan)
    assert nat > 0 and fb == 0


def test_hanafuda_no_suited_left():
    # every available suited tile is on the path: n == 0, no bonus
    rows = [[card("a", "Hearts"), card("a", "Spades")], [gt(letter="b"), card("c", "Clubs", flags=["in_void"])]]
    plan = plan_of(rows, stickers=[item("Hanafuda")])
    assert native.compile_reason(plan) is None
    for p in all_paths(plan, 2) + all_paths(plan, 3) + all_paths(plan, 4):
        assert check(plan, p) is not None


@pytest.mark.parametrize("cls", ["Peacock", "PeasOfAPod", "LasVegas", "Hanafuda", "Scissors", "Pear",
                                 "Kadomatsu", "Giraffe"])
@pytest.mark.parametrize("v", [BIG, -BIG, I64MAX - 50, -(2**63)])
def test_overflow_falls_back(cls, v):
    plan = plan_of(poker_grid(), stickers=[item(cls, values=[v])], money=5)
    assert native.compile_reason(plan) is None
    for k in (2, 3, 4):
        for p in all_paths(plan, k, 150):
            check(plan, p)


def test_overflow_really_falls_back():
    plan = plan_of(poker_grid(), stickers=[item("Scissors", values=[I64MAX - 50])])
    assert check(plan, (5, 6)) is None  # pair of a's: var + 100 overflows int64
    plan = plan_of(poker_grid(), stickers=[item("Peacock", values=[BIG])])
    assert check(plan, (0, 1, 2, 3, 7)) is None  # flush: 100 * var overflows
    plan = plan_of(poker_grid(), stickers=[item("Pear", values=[I64MAX])], money=5)
    assert check(plan, (5, 6)) is None  # money overflow


def test_scissors_pairs_and_inf():
    rows = poker_grid()
    rows[0][0] = card("a", "Hearts", value="inf")
    rows[2][0] = num(3, value="-inf")
    for values in (None, [0], [-100], [-250], [BIG // 1000]):
        plan = plan_of(rows, stickers=[item("Scissors", values=values)])
        nat, fb = run(plan, ks=(1, 2, 3, 4, 5, 6), limit=250)
        assert nat > 0


def test_scissors_counts():
    # explicit pair counts: groups by (glyph, srep); jokers fill singles then pair up
    plan = plan_of(poker_grid(), stickers=[item("Scissors", values=[50])])
    for p in [(4, 5), (5, 6, 0), (7, 11), (7, 11, 4), (7, 11, 1), (8, 13), (8, 13, 9, 10), (12,), (12, 0),
              (0, 1, 2, 3), (15, 3)]:
        assert check(plan, p) is not None


@pytest.mark.parametrize("cls", sorted(BATCH6))
def test_repeats_and_hourglass(cls):
    plan = plan_of(poker_grid(), stickers=[item("Overhand", values=[2]), item("Martini")],
                   stamps=[item(cls), item("Abacus")], pin=item("HumanHands", values=[1, 3]),
                   hourglass_count=1, money=3)
    nat, fb = run(plan, ks=(2, 3, 4), limit=200)
    assert nat > 0


def test_all_batch6_together():
    plan = plan_of(poker_grid(), stickers=[item(c) for c in sorted(BATCH6)[:5]],
                   stamps=[item(c) for c in sorted(BATCH6)[5:]], money=2)
    nat, fb = run(plan, ks=(1, 2, 3, 4, 5, 6), limit=300)
    assert nat > 0 and fb == 0


def test_scattered_batch6_items():
    rows = poker_grid()
    rows[3][0] = gt("ScatteredItem", item={"class": "Scissors", "levels": [1]})
    rows[1][3] = gt("ScatteredItem", item={"class": "LasVegas", "levels": [2]}, suit="Joker")
    plan = plan_of(rows, stickers=[item("Hanafuda")])
    nat, fb = run(plan, ks=(2, 3, 4), limit=250)
    assert nat > 0


def rank_grid() -> list[list[dict]]:
    """Rank edge cases: multi-letter sreps ("qu", "ab" is a LETTERS substring), negative and
    zero numbers, fractions (never in a number straight), suited chess / blank / unknown suit."""
    return [
        [card("qu", "Hearts"), card("r", "Hearts"), card("s", "Hearts"), card("t", "Hearts")],
        [card("p", "Hearts"), card("ab", "Spades"), card("b", "Spades"), card("c", "Clubs")],
        [num(-1), num(0, "Hearts"), num(1), num(2, "Diamonds")],
        [gt("Fraction", fraction=[1, 2], suit="Clubs"), gt("Chess", piece="Queen", suit="Spades"),
         gt("Blank", suit="Hearts"), joker()],
    ]


@pytest.mark.parametrize("cls", sorted(BATCH6))
@pytest.mark.parametrize("martini", [False, True])
def test_rank_edge_cases(cls, martini):
    stickers = [item(cls, values=[3])] + ([item("Martini")] if martini else [])
    plan = plan_of(rank_grid(), stickers=stickers)
    nat, fb = run(plan, ks=(2, 3, 4, 5, 6), limit=250)
    assert nat > 0 and fb == 0


def test_fuzz_batch6():
    tot = F.fuzz(seed=66, plans=150, paths_per_plan=40, classes=sorted(BATCH6 | BATCH1))
    assert tot["bad"] == [], tot["bad"][:5]
    assert tot["compiled"] > 0 and tot["native"] > 0


_PSUITS = ["None", "None", "Clubs", "Diamonds", "Hearts", "Spades", "Joker", "Clubs", "Hearts", "Odd"]


def _poker_board(rng: random.Random, big: bool, size: int):
    rows = []
    for _r in range(size):
        row = []
        for _c in range(size):
            u = rng.random()
            val = F._value(rng, big)
            suit = rng.choice(_PSUITS)
            flags = ["in_void"] if rng.random() < 0.05 else []
            if u < 0.55:
                row.append(gt(letter=rng.choice("abcdefgaab"), suit=suit, value=val, flags=flags))
            elif u < 0.8:
                row.append(gt("Number", number=rng.choice([0, 1, 2, 3, 4, 5, 6, -1, 3]), suit=suit, value=val,
                              flags=flags))
            elif u < 0.88:
                row.append(gt("Fraction", fraction=[rng.randint(0, 3), rng.choice([1, 2])], suit=suit, value=val))
            elif u < 0.94:
                row.append(joker(value=val))
            else:
                cls = rng.choice(sorted(BATCH6) + ["Martini", "Martini"])
                row.append(gt("ScatteredItem", item={"class": cls, "levels": [rng.randint(1, 3)]}, suit=suit,
                              value=val))
        rows.append(row)
    return rows


def test_fuzz_poker_dense():
    from test_native_parity import board

    rng = random.Random(606)
    classes = sorted(BATCH6)
    bad: list = []
    compiled = nat_total = 0
    for k in range(160):
        big = k % 4 == 0
        size = rng.choice([4, 5])
        plan = EnginePlan.build(board(_poker_board(rng, big, size)), F.random_loadout(rng, classes, big))
        if native.compile_reason(plan) is None:
            compiled += 1
        paths = F.random_paths(rng, len(plan.grid.tiles), 40, max_len=8)
        n, _f, b = F.compare_plan(plan, paths, rng.choice(["", "cat"]))
        nat_total += n
        bad += b
    assert bad == [], bad[:5]
    assert compiled > 50 and nat_total > 1000
