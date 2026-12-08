"""Batch 5 native hooks (context word hooks + MichaelsBook) vs ``calc._score_fast`` / ``_score_ref``.

Classes: Arrivals, Departures, BaseCamp, BentoBox, Chips, Limnophila, Bicycle, BirthdayCake,
Brain, Cartwheeler, MirrorBall (Banana), Ambulance, Dartboard, Burrito, Chick, SillyPuppy,
StampAlbum, Steak, CreditCard, Sunflower, EmptyJar, HiVisJacket, JigsawPiece, Dove,
PocketMoney, DustyCoffin, FireExtinguisher, Parrot, MichaelsBook, Neapolitan, LuckyDice.

Synthetic plans cover every branch: money / consumables seen after bosses, currency, pink
tiles and earlier items (Hourglass reverses), previous words (empty / multi-letter /
uppercase / number first sreps, skipped words), slot identity (first slot of a shared
instance), inventory and raw scattered-catalog reads (self excluded by identity or by
scatter tile), float32 state (BirthdayCake float seeds, -0.0, fractions, the -1000
sentinel), stateful repeats (Overhand / Human Boy), word queries, zero / negative / huge
values (int64 overflow -> fallback), then fuzz runs.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

from cursed_words_solver.engine import calc as C
from cursed_words_solver.engine import native
from cursed_words_solver.engine.calc import EnginePlan

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402
from test_native_parity import BATCH1, _restore, all_paths, board, check, gt, item, key, plan_of  # noqa: E402,F401

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

BATCH5 = {"Arrivals", "Departures", "BaseCamp", "BentoBox", "Chips", "Limnophila", "Bicycle", "BirthdayCake",
          "Brain", "Cartwheeler", "MirrorBall", "Ambulance", "Dartboard", "Burrito", "Chick", "SillyPuppy",
          "StampAlbum", "Steak", "CreditCard", "Sunflower", "EmptyJar", "HiVisJacket", "JigsawPiece", "Dove",
          "PocketMoney", "DustyCoffin", "FireExtinguisher", "Parrot", "MichaelsBook", "Neapolitan", "LuckyDice"}
STATEFUL5 = {"Bicycle", "BirthdayCake", "MichaelsBook", "Neapolitan"}
BIG = 2**62
I64MAX = 2**63 - 1


def num(n, **kw) -> dict:
    return gt("Number", number=n, **kw)


def chess(piece="Pawn", white=True, **kw) -> dict:
    return gt("Chess", piece=piece, white=white, **kw)


def scat(cls, levels=(1,), **kw) -> dict:
    return gt("ScatteredItem", item={"class": cls, "levels": list(levels)}, **kw)


def ctx_grid() -> list[list[dict]]:
    """4x4: letters (repeats for MirrorBall, a/b/c for Chips), colours (purple, void, red),
    suits, numbers / fractions (BirthdayCake, Brain, PocketMoney), chess (Dove), negative and
    zero values (Ambulance, Jigsaw), currency and pink (money before the hooks)."""
    return [
        [gt(letter="a", value=3), gt(letter="a", type="Red", value=-3), gt(letter="a", suit="Hearts"),
         gt(letter="b", type="Blue", value=0)],
        [num(4, value=2), gt("Fraction", fraction=[7, 2], value=-1), num(-1000, type="Purple"),
         gt(letter="c", type="Void", value=5)],
        [chess("Pawn", True), chess("King", False, value=4), gt("Currency", letter="$", value=1),
         gt(letter="e", type="Pink", value=2)],
        [num(3, suit="Spades", value=-7), gt(letter="z", type="Red", flags=["in_void"]), gt("Blank", value=0),
         gt(letter="b", type="Gold", value=1)],
    ]


def run(plan: EnginePlan, ks=(1, 2, 3, 4), limit=200, ref=True, word="") -> tuple[int, int]:
    assert native.compile_reason(plan) is None, native.compile_reason(plan)
    nat = fb = 0
    for k in ks:
        for p in all_paths(plan, k, limit):
            got = check(plan, p, word, ref=ref)
            if got is None:
                fb += 1
            else:
                nat += 1
    return nat, fb


PREV = [{"score": 10, "first_srep": "b"}]


def test_registry_batch5():
    import cws_native

    kinds = cws_native.hook_kinds()
    for cls in BATCH5:
        assert kinds[cls] == "W", cls
        assert native.python_kinds(cls) == "W", cls
    assert not any(c in native.KIND_MISMATCH for c in BATCH5)


@pytest.mark.parametrize("cls", sorted(BATCH5))
def test_compiles_natively(cls):
    plan = plan_of(ctx_grid(), stickers=[item(cls)], money=3, historic_words_exact=PREV)
    assert native.compile_reason(plan) is None


@pytest.mark.parametrize("cls", sorted(BATCH5))
@pytest.mark.parametrize("values", [None, [0], [-3], [1], [7], [BIG], [-BIG]])
@pytest.mark.parametrize("money", [-4, 0, 5])
def test_each_class_values_money(cls, values, money):
    plan = plan_of(ctx_grid(), stickers=[item(cls, values=values)], money=money, historic_words_exact=PREV,
                   consumable_rack_count=3)
    nat, fb = run(plan, ks=(1, 2, 3, 4), limit=120)
    if values not in ([BIG], [-BIG]):  # huge values: int64 overflow falls back on some calls
        assert nat > 0 and fb == 0


def test_overflow_really_falls_back():
    plan = plan_of(ctx_grid(), stickers=[item("CreditCard", values=[I64MAX])], money=5)
    assert check(plan, (0, 1)) is None  # money * var
    plan = plan_of(ctx_grid(), stickers=[item("Sunflower", values=[I64MAX // 2])], money=5)
    assert check(plan, (0, 1)) is None  # 100 + var * money
    plan = plan_of(ctx_grid(), stickers=[item("HiVisJacket", values=[I64MAX])], consumable_rack_count=4)
    assert check(plan, (0, 1)) is None
    plan = plan_of(ctx_grid(), stickers=[item("Ambulance", values=[BIG])])
    assert check(plan, (1, 3)) is None  # value sum -3 < 0: var * 100
    plan = plan_of(ctx_grid(), stickers=[item("Bicycle", values=[1, I64MAX])])
    assert check(plan, (2, 12)) is None  # two suited tiles: var(1) * 2


@pytest.mark.parametrize("cls", ["CreditCard", "Sunflower", "EmptyJar", "HiVisJacket", "Dove", "PocketMoney"])
@pytest.mark.parametrize("money", [-3, 0, 1, 6, 4 * 10**18])
@pytest.mark.parametrize("hourglass", [0, 1])
def test_money_and_consumables_order(cls, money, hourglass):
    # bosses (StealsMoney / NegativeMoney), currency and pink tiles run before the items
    # (after them with Hourglass); Dove / PocketMoney / JackOLantern change money earlier.
    extras = dict(boss_modifiers=["fox", "robo_monkey"], boss_modifier_floor_mods={"fox": 2, "robo_monkey": 3},
                  consumable_rack_count=2)
    if hourglass:
        extras["hourglass_count"] = 1
    plan = plan_of(ctx_grid(), stickers=[item("Dove"), item("PocketMoney"), item(cls, values=[3]),
                                         item("HiVisJacket", values=[5]), item("CreditCard", values=[2])],
                   stamps=[item("JackOLantern", values=[-2]), item("EmptyJar"), item("Sunflower")], money=money,
                   **extras)
    run(plan, ks=(1, 2, 3, 4), limit=150)


@pytest.mark.parametrize("rack", [0, 1, 10, 12])
def test_hi_vis_consumables_chain(rack):
    plan = plan_of(ctx_grid(), stickers=[item("HiVisJacket", values=[4]), item("HiVisJacket", values=[7]),
                                         item("BarOfSoap")],
                   stamps=[item("HiVisJacket", values=[-2])], consumable_rack_count=rack)
    nat, fb = run(plan, ks=(1, 2, 3), limit=120)
    assert nat > 0 and fb == 0


def test_dove_and_pocket_money():
    rows = ctx_grid()
    rows[3][2] = chess("Queen", True)
    rows[1][3] = chess("Rook", False)
    for gn in (1, 2):
        plan = plan_of(rows, stickers=[item("Dove"), item("PocketMoney"), item("CreditCard", values=[1])],
                       grid_number_exact=gn, money=0)
        nat, fb = run(plan, ks=(1, 2, 3, 4), limit=200)
        assert nat > 0 and fb == 0


@pytest.mark.parametrize("frac", [[7, 2], [-3, 4], [5, 0], None])
def test_pocket_money_fraction(frac):
    rows = ctx_grid()
    rows[0][0] = gt("Fraction", fraction=frac) if frac is not None else gt("Fraction")
    plan = plan_of(rows, stickers=[item("PocketMoney"), item("CreditCard", values=[1]),
                                   item("BirthdayCake", values=[3]), item("Brain", values=[150])])
    nat, fb = run(plan, ks=(1, 2, 3), limit=150)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("prev", [
    [],
    [{"score": 1, "first_srep": "a"}],
    [{"score": 1, "first_srep": "b"}],
    [{"score": 1, "first_srep": "B"}],
    [{"score": 1, "first_srep": "ab"}],
    [{"score": 1, "first_srep": "3"}],
    [{"score": 1, "first_srep": "z"}],
    [{"score": 1}],
    [{"score": 1, "first_srep": "a"}, {"score": 2, "first_srep": "c", "skipped": True}],
    [{"score": 1, "first_srep": "c"}, {"score": 2, "first_srep": "a"}],
    [{"score": 1, "first_srep": "b", "skipped": True}],
])
@pytest.mark.parametrize("cls", ["BentoBox", "Chips", "Limnophila"])
def test_prev_word_hooks(prev, cls):
    rows = ctx_grid()
    rows[3][0] = num(3)
    rows[3][3] = gt(letter="ab")
    plan = plan_of(rows, stickers=[item(cls, values=[250])], historic_words_exact=prev)
    nat, fb = run(plan, ks=(1, 2, 3), limit=200)
    assert nat > 0 and fb == 0


def _slots_plan(cls, slot, values=(40,)):
    st = [item("Abacus") for _ in range(5)]
    st[slot] = item(cls, values=list(values))
    return plan_of(ctx_grid(), stickers=st, stamps=[item(cls, values=[9])])


@pytest.mark.parametrize("cls", ["Arrivals", "Departures"])
@pytest.mark.parametrize("slot", [0, 1, 4])
def test_slot_identity(cls, slot):
    plan = _slots_plan(cls, slot)
    nat, fb = run(plan, ks=(1, 2), limit=80)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", ["Arrivals", "Departures"])
@pytest.mark.parametrize("first,second", [(0, 4), (1, 4), (0, 2), (2, 0), (4, 1)])
def test_shared_instance_first_slot(cls, first, second):
    # The same (non-stateful) instance in two slots: _slot_index returns the first.
    plan = _slots_plan(cls, first)
    plan.stickers[second] = plan.stickers[first]
    nat, fb = run(plan, ks=(1, 2), limit=60)
    assert nat > 0 and fb == 0


def test_arrivals_pin_and_stamp_only():
    plan = plan_of(ctx_grid(), stickers=[None, item("Abacus")], stamps=[item("Arrivals"), item("Departures")],
                   pin=item("Departures"))
    nat, fb = run(plan, ks=(1, 2), limit=60)
    assert nat > 0 and fb == 0


def inventory_grid() -> list[list[dict]]:
    rows = ctx_grid()
    rows[0][3] = scat("Burrito", (2,))
    rows[1][3] = scat("SillyPuppy")
    rows[2][2] = scat("Steak")
    rows[3][3] = scat("Chick")
    rows[3][1] = scat("Abacus", (3,))  # levels, no animal, two components
    rows[2][3] = scat("StampAlbum", (1,))
    return rows


@pytest.mark.parametrize("cls", ["Burrito", "Chick", "SillyPuppy", "StampAlbum", "Steak"])
@pytest.mark.parametrize("loadout", ["empty", "mixed", "stamps"])
def test_inventory_hooks(cls, loadout):
    if loadout == "empty":
        st, sp, pin = [item(cls, values=[3])], [], None
    elif loadout == "mixed":
        st = [item("Chick"), item(cls, values=[3]), item("Burrito", levels=[2]), item("AkoyaPearl"),
              item("Ambulance", levels=[1])]
        sp = [item("Steak"), item("SillyPuppy"), None, item("Cartwheeler")]
        pin = item("HumanHands", values=[1, 1])
    else:
        st = [item("Abacus", levels=[1, 3])]
        sp = [item(cls, values=[-2]), item("Bicycle", levels=[1, 1]), item("StampAlbum"), item("Burrito", levels=[1])]
        pin = None
    plan = plan_of(inventory_grid(), stickers=st, stamps=sp, pin=pin)
    nat, fb = run(plan, ks=(1, 2, 3, 4), limit=200)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", ["Burrito", "Chick", "SillyPuppy", "StampAlbum", "Steak"])
def test_inventory_playing_favourites(cls):
    st = [item("Chick"), item("LeftHumanHand"), item(cls), item("SillyPuppy"), item("Steak")]
    sp = [item("RightHumanHand"), item("Burrito"), item("Cartwheeler")]
    plan = plan_of(inventory_grid(), stickers=st, stamps=sp, challenge_game_class="PlayingFavourites")
    nat, fb = run(plan, ks=(1, 2, 3), limit=150)
    assert nat > 0 and fb == 0


def test_scattered_self_skip():
    # A scattered Burrito / SillyPuppy skips only its own tile (other copies count).
    rows = ctx_grid()
    rows[0][0] = scat("Burrito", (3,))
    rows[0][1] = scat("Burrito", (2,))
    rows[0][2] = scat("SillyPuppy")
    rows[0][3] = scat("SillyPuppy")
    rows[1][0] = scat("Chick")
    rows[1][1] = scat("Steak")
    rows[1][2] = scat("StampAlbum")
    rows[1][3] = scat("Arrivals")
    plan = plan_of(rows, stickers=[item("Burrito", levels=[2]), item("Chick")], stamps=[item("SillyPuppy")])
    nat, fb = run(plan, ks=(1, 2, 3, 4), limit=250)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", sorted(STATEFUL5 | {"Dartboard", "LuckyDice"}))
def test_repeats_and_hourglass(cls):
    fields = {"Bicycle": {"Bonus": 3}, "BirthdayCake": {"Bonus": 2.75}, "MichaelsBook": {"CurrentWord": "Cat", "Count": 2},
              "Neapolitan": {"Count": 1}, "Dartboard": {"_targetNumber": 4}, "LuckyDice": {"_diceNumber": 3}}[cls]
    for hg in (0, 1):
        extras = {"hourglass_count": 1} if hg else {}
        plan = plan_of(ctx_grid(), stickers=[item("Overhand", values=[2]), item(cls, fields=fields)],
                       stamps=[item(cls, values=[3], fields=fields), item("Abacus")],
                       pin=item("HumanHands", values=[1, 3]), **extras)
        for word in ("", "cat", "dog"):
            nat, fb = run(plan, ks=(1, 2, 3), limit=80, word=word)
            assert nat > 0 and fb == 0


@pytest.mark.parametrize("bonus", [0, 1, -4, 2.5, -1.75, 0.1, 1e-3, -0.0, 3.4e30, 123456789.123, True])
@pytest.mark.parametrize("values", [None, [0], [-2], [7], [BIG]])
def test_birthday_cake_float(bonus, values):
    rows = ctx_grid()
    rows[0][0] = gt("Fraction", fraction=[1, 3])
    rows[0][1] = num(10**15)
    plan = plan_of(rows, stickers=[item("BirthdayCake", values=values, fields={"Bonus": bonus})],
                   stamps=[item("BirthdayCake", values=[1])])
    nat, fb = run(plan, ks=(1, 2, 3), limit=150)
    if bonus == 3.4e30 or values == [BIG]:
        assert fb > 0  # round_to_int leaves int64 (Python: a big int word bonus): FALLBACK
    else:
        assert nat > 0 and fb == 0


def test_birthday_cake_extras_seed():
    plan = plan_of(ctx_grid(), stickers=[item("BirthdayCake")], birthday_cake_bonus="4.4")
    nat, fb = run(plan, ks=(1, 2), limit=100)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("bonus", ["x", None, float("inf"), 1e40, [1], 2**70])
def test_birthday_cake_bad_bonus_falls_back(bonus):
    plan = plan_of(ctx_grid(), stickers=[item("BirthdayCake", fields={"Bonus": bonus})])
    assert native.compile_reason(plan) is not None


def test_birthday_cake_sentinel_and_negatives():
    rows = [[num(-1000), num(-1001), num(-3)], [gt("Fraction", fraction=[-5, 2]), num(0), gt(letter="a")]]
    plan = plan_of(rows, stickers=[item("BirthdayCake", values=[5], fields={"Bonus": 1.5}), item("Brain")])
    nat, fb = run(plan, ks=(1, 2, 3), limit=150)
    assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls,key", [("Bicycle", "Bonus"), ("Neapolitan", "Count"), ("MichaelsBook", "Count")])
def test_none_state_falls_back(cls, key):
    plan = plan_of(ctx_grid(), stickers=[item(cls, fields={key: None})])
    assert native.compile_reason(plan).startswith("none_state:")
    for p in [(0, 1), (2, 12, 3)]:
        try:
            want = C._score_fast(plan, list(p), "cat").score
        except TypeError:
            continue  # Python raises (None + int): the plan must stay on Python
        assert native.score_value(plan, list(p), "cat") is None
        assert plan.score_fast_value(tuple(p), "cat")[0] == want


@pytest.mark.parametrize("cw", ["cat", "CAT", "", 5, ["cat"], "dog"])
@pytest.mark.parametrize("count", [None, 0, 3, -2, True])
def test_michaels_book_words(cw, count):
    fields = {"CurrentWord": cw}
    if count is not None:
        fields["Count"] = count
    plan = plan_of(ctx_grid(), stickers=[item("MichaelsBook", fields=fields)],
                   stamps=[item("MichaelsBook", fields={"CurrentWord": "dog"})])
    assert native.compile_reason(plan) is None
    for word in ("", "cat", "Cat", "dog", "cats"):
        for p in all_paths(plan, 2, 30):
            check(plan, p, word)
    # caller-supplied single-element words are not lowercased
    for words in (["cat"], ["Cat"], ["dog"], []):
        for p in all_paths(plan, 2, 20):
            f = C._score_fast(plan, list(p), "", words=words)
            got = native.score_value(plan, list(p), "", words)
            assert got is not None and key(*got) == key(f.score, f.nondeterministic)


def test_michaels_book_overflow():
    plan = plan_of(ctx_grid(), stickers=[item("MichaelsBook", fields={"CurrentWord": "cat", "Count": I64MAX // 30})])
    assert check(plan, (0, 1), "cat") is None
    assert check(plan, (0, 1), "") is not None


@pytest.mark.parametrize("cls,field,vals", [("Dartboard", "_targetNumber", [None, 0, 3, -4, 11, True, 2.0]),
                                            ("LuckyDice", "_diceNumber", [None, 3, 4, -1000, 0, True, 3.0])])
def test_targets(cls, field, vals):
    for v in vals:
        plan = plan_of(ctx_grid(), stickers=[item(cls, values=[13], fields={field: v})])
        if isinstance(v, float):
            assert native.compile_reason(plan) is not None
            continue
        nat, fb = run(plan, ks=(1, 2, 3), limit=150)
        assert nat > 0 and fb == 0


def test_value_sum_overflow_to_inf():
    rows = [[gt(letter="a", value=BIG), gt(letter="b", value=BIG), gt(letter="c", value=-BIG)],
            [gt(letter="d", value=-BIG), gt(letter="e", value=-BIG), gt(letter="a", value=-BIG)]]
    for cls in ("Ambulance", "Dartboard", "JigsawPiece", "BaseCamp"):
        plan = plan_of(rows, stickers=[item(cls, values=[3], fields={"_targetNumber": 0})])
        nat, fb = run(plan, ks=(1, 2, 3, 4), limit=200)
        assert nat > 0


def test_jigsaw_zero_sum():
    rows = [[gt(letter="a", value=3), gt(letter="b", value=-3), gt(letter="c", value=0)],
            [num(2, value=-2), gt(letter="e", value=2), gt("Blank", value=0)]]
    for pre in ([], [item("Abacus", values=[1, 2])], [item("LabCoat", values=[0])]):
        plan = plan_of(rows, stickers=[*pre, item("JigsawPiece", values=[11])], stamps=[item("JigsawPiece")])
        nat, fb = run(plan, ks=(1, 2, 3, 4), limit=200)
        assert nat > 0 and fb == 0


@pytest.mark.parametrize("cls", ["DustyCoffin", "FireExtinguisher", "Parrot", "BaseCamp"])
@pytest.mark.parametrize("colour", [None, "Red", "Void", "Purple", "Normal", "Blue", "Mauve"])
def test_available_constants(cls, colour):
    rows = ctx_grid()
    rows[1][1] = gt(letter="a", type="Void", flags=["in_void"])
    rows[0][3] = gt(letter="a", type="Void", value=-6)
    plan = plan_of(rows, stickers=[item(cls, values=[3], colours=[colour] if colour else None)])
    nat, fb = run(plan, ks=(1, 2, 3, 4, 5), limit=150)
    assert nat > 0 and fb == 0


def test_base_camp_c_int():
    # _c_int: low 32 bits sign-extended of the available value sum
    for v in (2**31 - 1, 2**31, 2**32 + 5, -(2**31) - 1, 3 * 10**12):
        rows = [[gt(letter="a", value=v), gt(letter="b", value=1)], [gt(letter="c", value=0), gt(letter="d", value=-2)]]
        plan = plan_of(rows, stickers=[item("BaseCamp", values=[3])])
        nat, fb = run(plan, ks=(1, 2), limit=50)
        assert nat > 0 and fb == 0


def test_mirror_ball_and_cartwheeler_long_paths():
    letters = "aaabbbbccccceeeee"
    rows = [[gt(letter=letters[(r * 5 + c) % len(letters)], value=r - c) for c in range(5)] for r in range(5)]
    plan = plan_of(rows, stickers=[item("MirrorBall"), item("Cartwheeler")], stamps=[item("MirrorBall")])
    assert native.compile_reason(plan) is None
    rng = random.Random(5)
    for _ in range(400):
        k = rng.randint(1, 25)
        check(plan, rng.sample(range(25), k))


def test_neapolitan_colours():
    rows = [[gt(letter="a", type=t) for t in ("Red", "Blue", "Purple", "Normal")],
            [gt(letter="b", type=t) for t in ("Gold", "Shiny", "Red", "Green")]]
    for count in (None, 0, 2, -30):
        fields = {} if count is None else {"Count": count}
        plan = plan_of(rows, stickers=[item("Overhand", values=[1]), item("Neapolitan", fields=fields)],
                       stamps=[item("Neapolitan", fields=fields)])
        nat, fb = run(plan, ks=(1, 2, 3, 4), limit=200)
        assert nat > 0 and fb == 0


def test_all_batch5_together():
    cls = sorted(BATCH5)
    plan = plan_of(inventory_grid(), stickers=[item(c) for c in cls[:5]], stamps=[item(c) for c in cls[5:10]],
                   pin=item(cls[10]), money=4, historic_words_exact=PREV, consumable_rack_count=4)
    nat, fb = run(plan, ks=(1, 2, 3, 4, 5), limit=150)
    assert nat > 0 and fb == 0


def test_fuzz_batch5():
    tot = F.fuzz(seed=55, plans=200, paths_per_plan=40, classes=sorted(BATCH5 | BATCH1))
    assert tot["bad"] == [], tot["bad"][:5]
    assert tot["compiled"] > 0 and tot["native"] > 0


def test_fuzz_batch5_only():
    tot = F.fuzz(seed=505, plans=200, paths_per_plan=30, classes=sorted(BATCH5))
    assert tot["bad"] == [], tot["bad"][:5]
    assert tot["compiled"] > 30 and tot["native"] > 1000
