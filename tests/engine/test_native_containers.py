"""Native scorer: container items (``native.py`` ``_container``, ``plan.h`` ``ItemKind``).

``calc._score_fast`` applies a RandomAccessMemory / Frankenstein entry as its nested parts, each
once and in order (``_apply_dyn``, no repeats, never reversed by Hourglass, a nested container
not expanded again: spec C8), and a Snapshot as its ``nested[0]`` (``reps`` times; no-op when
empty or when the target has no TILE / WORD / SUBMISSION hook, e.g. Scissors).  Every part is a
per-call clone in Python, so natively it is a record of its own with its own state.

Cases: Nat-H4's Random Access Memory pin (the real workload), Frankenstein, Snapshot, nesting,
Scissors / GoldenRecord / stateful parts, Hourglass, Overhand and Human Boy repeats, Playing
Favourites, the Arrivals / Departures Frankenstein branch (``inst in stickers[k].nested``,
dataclass ``==``), Capybara-style slot swaps, scattered containers, a random fuzz, and native
search parity on a RAM board.  Every case compares native with ``_score_fast`` (and
``_score_ref``) with the extension's state check mode on.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest

from cursed_words_solver.engine import calc as C
from cursed_words_solver.engine import native
from cursed_words_solver.engine.calc import EnginePlan
from cursed_words_solver.engine.item_data import CLASS_TO_SLUG
from cursed_words_solver.models import Board, Loadout, Tile

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

from test_native_parity import _restore, all_paths, board, check, grid, gt, item, key, plan_of  # noqa: E402,F401

# Pinned class list (the 128 classes registered when containers were ported): the fuzz stream
# must not depend on later registrations.
CLASSES = sorted("""Abacus AlembicFlask Ambulance Arrivals ArtistsPalette Avocado Axe BabyBottle BarOfSoap BaseCamp
BentoBox Bicycle BirthdayCake BlessingOfTheFairies Blueberries Bone Boomerang Brain Broom Builder BunchOfGrapes
Burrito Cartwheeler CelestialBody ChequeredFlag CherryPie Chick Chips CircusTent ClapperBoard Cocktail CoinPurse
ConfettiItem CreakyChair CreditCard CrystalBall Dagger Dango Dartboard DeepSeaHorror Departures Dove DustyCoffin
Egg EightBall ElectricGuitar EmptyJar ErrorItem FerrisWheel FireExtinguisher FishCake Footprints FullBattery
Giraffe GlassOfMilk GoldenRecord GraduationCap HamSandwich Hanafuda HeadInTheClouds HeartOnFire HiVisJacket
HungryHippo JackOLantern JigsawPiece JollyRoger Kadomatsu Kangaroo LabCoat LasVegas Limnophila Lollipop LuckyDice
LuckyScarf MahjongRedDragon MapleLeaf MichaelsBook MirrorBall MischievousImp Moai MovieCamera MushroomUpgrade
MutatingDNA MysteriousAmulet Neapolitan NestEgg NewEruptingVolcano Newspaper NumbersGiraffe Oden Onigiri OrnateKey
PairOfSocks Parrot Peacock Pear PeasOfAPod Pneumonia PocketMoney PokerFace Postbox Queen QueenOfSpades Rainbow Ruler
Scissors SequoiaSapling ShavedIce SillyPuppy SlySpy StampAlbum Steak Stiletto Stilton Sunflower SuperEight Sushi
Telescope TileNinja Tombstone UnderConstruction WadOfCash WheezyVixen WindChime Wrestlers WrigglyWorm YellowGlasses
Zebra""".split())
STATEFUL = ["Bicycle", "BirthdayCake", "ErrorItem", "MichaelsBook", "MovieCamera", "MushroomUpgrade", "MutatingDNA",
            "Neapolitan", "NestEgg", "Ruler"]
# Nat-H4's RAM memories / loadouts seen in real PPO episodes (scripts/native_e2e.py recordings).
NAT_PARTS = ["Footprints", "Ogre", "WaxyVizor", "Stilton", "Parachute", "MagiciansHat", "Postbox", "Gorilla",
             "Burrito"]


def box(cls: str, nested: list[dict], **kw) -> dict:
    row = item(cls, **kw)
    row["nested"] = nested
    return row


def ram(*parts: dict, **kw) -> dict:
    return box("RandomAccessMemory", list(parts), **kw)


def frank(*parts: dict, **kw) -> dict:
    return box("Frankenstein", list(parts), **kw)


def snap(*target: dict, **kw) -> dict:
    return box("Snapshot", list(target), **kw)


def rich_grid(n: int = 4) -> list[list[dict]]:
    """Letters with colours, a number, a card and a chess piece, so most hooks act."""
    rows = grid(n)
    rows[0][0] = gt(letter="q", value=3, type="Red")
    rows[0][2] = gt(letter="e", value=5, type="Blue", suit="Hearts")
    rows[1][1] = gt("Number", number=7, value=4)
    rows[1][3] = gt(letter="o", value=2, type="Purple", suit="Spades")
    rows[2][0] = gt("Chess", piece="Rook", white=True, value=6)
    rows[2][2] = gt(letter="s", value=9, type="Gold")
    rows[3][1] = gt(letter="a", value=1, type="Green", suit="Hearts")
    return rows


def _paths(plan, ks=(1, 2, 3, 4, 6), limit=120):
    out = []
    for k in ks:
        out += all_paths(plan, k, limit)
    return out


def check_all(plan, paths, words=("",), ref=True, min_native=1.0):
    nat = 0
    for p in paths:
        for w in words:
            if check(plan, p, w, ref=ref) is not None:
                nat += 1
    assert nat >= min_native * len(paths) * len(words), (nat, len(paths) * len(words))
    # batched form (one native call per plan, GIL released)
    got = native.score_paths(plan, [tuple(p) for p in paths], [words[0]] * len(paths))
    for p, g in zip(paths, got):
        f = C._score_fast(plan, list(p), words[0])
        assert key(*g) == key(f.score, f.nondeterministic), p
    return nat


def _reason(plan, path, word=""):
    before = dict(native.STATS)
    got = native.score_value(plan, list(path), word)
    if got is not None:
        return None
    diff = {k: v - before.get(k, 0) for k, v in native.STATS.items() if v != before.get(k, 0)}
    return next(iter(diff), "?")


# ---------------------------------------------------------------- recorded Nat-H4 calls

NAT_SAMPLE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "native" / "nat_h4_calls_sample.pkl.xz"


def _load_nat_sample():
    import lzma
    import pickle

    with lzma.open(NAT_SAMPLE, "rb") as f:
        obj = pickle.load(f)
    plans = obj["plans"]
    return [(plans[c[0]], c[1], c[2], c[3], c[4], c[5]) for c in obj["calls"]]


def test_nat_h4_recorded_sample():
    # 2000 score calls over 200 plans from 14 real Nat-H4 PPO episodes (ppo3g2 policy, crowns
    # 0-7 and six quests; scripts/native_e2e.py check), mostly with the RAM pin: every call
    # runs natively and equals the recorded result, _score_fast and _score_ref.
    rec = _load_nat_sample()
    assert len(rec) == 2000
    by_plan: dict[int, list] = {}
    for plan, path, word, kw, score, nd in rec:
        assert native.compile_reason(plan) is None
        f = C._score_fast(plan, list(path), word, **kw)
        r = plan._score_ref(list(path), word, **kw)
        want = key(f.score, f.nondeterministic)
        assert want == key(r.score, r.nondeterministic) == key(score, nd)
        got = native.score_value(plan, list(path), word, kw.get("words"))
        assert got is not None and key(*got) == want, (path, word)
        if not kw:
            e = by_plan.setdefault(id(plan), [plan, [], [], []])
            e[1].append(tuple(path))
            e[2].append(word)
            e[3].append(want)
    for plan, paths, words, wants in by_plan.values():
        assert [key(*g) for g in plan.score_fast_values(paths, words)] == wants
    ram = [p for p, *_ in rec if p.character_item is not None and p.character_item.cls == "RandomAccessMemory"]
    assert len(ram) > 1500 and sum(1 for p in ram if p.character_item.nested) > 1000  # memories present


# ---------------------------------------------------------------- compile / registry

def test_container_classes_compile():
    for loadout in (dict(pin=ram(item("Stilton"))), dict(stickers=[frank(item("Abacus"), item("Moai"))]),
                    dict(stamps=[snap(item("Oden"))]), dict(pin=ram()), dict(stamps=[snap()])):
        plan = plan_of(rich_grid(), **loadout)
        assert native.compile_reason(plan) is None, loadout
    assert native.python_kinds("Snapshot") is None  # never registered: applied through its target
    assert "RandomAccessMemory" not in native.NATIVE_IDS and "Frankenstein" not in native.NATIVE_IDS


def test_container_part_unported_falls_back(monkeypatch):
    monkeypatch.delitem(native.NATIVE_IDS, "Stilton")
    plan = plan_of(rich_grid(), pin=ram(item("Footprints"), item("Stilton")))
    assert native.compile_reason(plan) == "unported:Stilton"
    check(plan, [0, 1, 2])
    plan = plan_of(rich_grid(), stamps=[snap(item("Stilton"))])
    assert native.compile_reason(plan) == "unported:Stilton"


def test_records_and_layout():
    plan = plan_of(rich_grid(), pin=ram(item("Ruler"), snap(item("Abacus")), item("Hourglass"), ram(item("Moai")),
                                        item("Scissors")),
                   stickers=[item("Ruler")])
    nat = native.handle(plan)
    assert nat
    kinds = [f["kind"] for f in nat.recs]
    assert kinds[0] == native.IK_CONTAINER
    parts = list(nat.h.parts)
    # Ruler, Abacus (the Snapshot target), Scissors; Hourglass (no hook) and the nested RAM
    # (not expanded again) add nothing
    assert len(parts) == 3
    assert [nat.insts[r].cls for r in parts] == ["Ruler", "Abacus", "Scissors"]
    # parts are never shared with slot records (Python clones them with the container)
    slot = nat.recmap[id(plan.stickers[0])]
    assert slot not in parts and nat.insts[slot].cls == "Ruler"
    assert nat.h.item_stateful(parts[0]) and nat.h.item_stateful(slot)


# ---------------------------------------------------------------- Nat-H4 (RAM pin)

@pytest.mark.parametrize("memories", [
    [], ["Parachute"], ["Footprints"], ["Parachute", "MagiciansHat", "Postbox", "Gorilla", "Burrito"],
    ["Footprints", "Ogre", "WaxyVizor", "Stilton"],
])
def test_nat_h4_ram_pin(memories):
    stickers = [item(c) for c in ("Amphora", "CrystalBall", "CursedVHS", "CreakyChair", "Broom")]
    stamps = [item(c) for c in ("Oden", "FoodPoisoning", "Supervillain", "HauntedMirror", "HauntedHouse")]
    plan = plan_of(rich_grid(), pin=ram(*[item(c) for c in memories]), stickers=stickers, stamps=stamps)
    assert native.compile_reason(plan) is None
    check_all(plan, _paths(plan))


def test_nat_h4_burrito_part_counts_slot_levels():
    # Burrito reads ctx.stickers levels except itself: a part is never a slot item.
    plan = plan_of(rich_grid(), pin=ram(item("Burrito", values=[3])),
                   stickers=[item("Burrito", values=[2], levels=[3]), item("Abacus", levels=[2]), item("Chick")])
    check_all(plan, _paths(plan))
    assert native.score_value(plan, [0, 1, 2]) != native.score_value(plan_of(rich_grid(), stickers=[
        item("Burrito", values=[2], levels=[3]), item("Abacus", levels=[2]), item("Chick")]), [0, 1, 2])


# ---------------------------------------------------------------- semantics

def test_stateful_parts_are_separate_states():
    # The same stateful class in the RAM, in a Frankenstein, as a Snapshot target and in a slot:
    # four independent per-call clones in Python; state persists across reps within a call.
    for cls in STATEFUL:
        plan = plan_of(rich_grid(), pin=ram(item(cls), item(cls)), stickers=[frank(item(cls)), item(cls)],
                       stamps=[snap(item(cls)), item("Abacus")])
        assert native.compile_reason(plan) is None, cls
        check_all(plan, _paths(plan, ks=(1, 3, 5), limit=40), words=("", "cat"), ref=False)


def test_scissors_goldenrecord_and_hookless_parts():
    plan = plan_of(rich_grid(), pin=ram(item("Scissors", values=[50]), item("GoldenRecord"), item("Hourglass"),
                                        snap(item("Scissors")), snap(), snap(snap(item("Abacus"))),
                                        ram(item("Moai")), frank(item("Moai")), item("JollyRoger")),
                   stickers=[snap(item("GoldenRecord")), snap(item("Scissors"))], consumable_rack_count=9)
    assert native.compile_reason(plan) is None
    check_all(plan, _paths(plan))
    # Snapshot(Scissors), Snapshot(), Snapshot(Snapshot) and nested containers add no step:
    bare = plan_of(rich_grid(), pin=ram(item("Scissors", values=[50]), item("GoldenRecord"), item("JollyRoger")),
                   stickers=[snap(item("GoldenRecord"))], consumable_rack_count=9)
    for p in _paths(plan, ks=(2, 4), limit=30):
        assert native.score_value(plan, list(p)) == native.score_value(bare, list(p))


@pytest.mark.parametrize("hourglass", [0, 1, 2])
def test_hourglass_reverses_entries_not_parts(hourglass):
    # mult / add word bonuses in a fixed part order: order-sensitive final fold
    parts = [item("Avocado"), item("BaseCamp", values=[7]), item("Axe", values=[300]), item("WadOfCash")]
    plan = plan_of(rich_grid(), pin=ram(*parts), stickers=[item("Avocado"), frank(item("Axe"), item("BaseCamp"))],
                   stamps=[snap(item("Avocado")), item("BaseCamp")], hourglass_count=hourglass)
    assert plan.hourglass_odd == (hourglass % 2 == 1)
    check_all(plan, _paths(plan))


def test_overhand_and_human_boy_repeats():
    # Overhand over a Snapshot stamp repeats its target; over a container stamp it adds nothing.
    stickers = [item("Overhand", values=[2]), item("Overhand", values=[3]), item("Overhand", values=[-1])]
    stamps = [snap(item("Ruler")), frank(item("Ruler"), item("Avocado")), snap(item("MutatingDNA"))]
    plan = plan_of(rich_grid(), stickers=stickers, stamps=stamps)
    assert plan.overhand
    check_all(plan, _paths(plan), words=("",), ref=True)
    # Human Boy: the stamp after Right Hand repeats (pin var(1) - 1 extra times)
    hh = item("HumanHands", values=[1, 3])
    for fav in (snap(item("Ruler")), frank(item("Ruler"), item("BaseCamp")), ram(item("Bicycle"))):
        plan = plan_of(rich_grid(), pin=hh, stickers=[item("Overhand", values=[1])],
                       stamps=[item("RightHumanHand"), fav, item("Abacus")])
        assert plan.favourite_stamps == {1}
        check_all(plan, _paths(plan))


def test_playing_favourites():
    # Playing Favourites: only the pin, the sticker left of Left Hand, Left Hand, Right Hand
    # and the stamp after it are applied (and seen by all_items readers such as Steak).
    stickers = [frank(item("Ruler"), item("Steak")), item("LeftHumanHand"), item("LeftHumanHand"), item("SillyPuppy")]
    stamps = [item("RightHumanHand"), snap(item("Steak")), item("Abacus")]
    for pin in (ram(item("Steak"), item("SillyPuppy"), item("Ruler")), item("HumanHands", values=[1, 2])):
        plan = plan_of(rich_grid(), pin=pin, stickers=stickers, stamps=stamps,
                       challenge_game_class="PlayingFavourites")
        assert native.compile_reason(plan) is None
        check_all(plan, _paths(plan))


def test_arrivals_departures_frankenstein_branch():
    # items.py:488/498: `inst in ctx.stickers[k].nested` -- identity, or dataclass == for an
    # equal Arrivals elsewhere (the RAM's copy below).  A different value is not ==.
    a = item("Arrivals", values=[150])
    d = item("Departures", values=[40])
    cases = [
        dict(stickers=[frank(a, item("Abacus")), item("Moai"), None, None, frank(d)]),
        dict(pin=ram(dict(a), dict(d)), stickers=[frank(a), None, None, None, frank(dict(d))]),
        dict(pin=ram(item("Arrivals", values=[151])), stickers=[frank(a)]),  # not ==
        dict(pin=ram(dict(a)), stickers=[item("Moai"), frank(a)]),  # Frankenstein not at slot 0
        dict(pin=snap(dict(a)), stickers=[frank(a)], stamps=[snap(dict(d))]),
        dict(stickers=[frank(a, frank(dict(a))), dict(a), None, None, frank(d)]),
    ]
    for kw in cases:
        plan = plan_of(rich_grid(), **kw)
        assert native.compile_reason(plan) is None, kw
        check_all(plan, _paths(plan, ks=(1, 2, 3), limit=40))
    # the branch really fires: the RAM's equal Arrivals multiplies with a Frankenstein at slot 0
    on = plan_of(rich_grid(), pin=ram(dict(a)), stickers=[frank(item("Moai"), dict(a))])
    off = plan_of(rich_grid(), pin=ram(item("Arrivals", values=[151])), stickers=[frank(item("Moai"), dict(a))])
    nat = native.handle(on)
    ram_arrivals = [r for r in nat.h.parts if nat.insts[r].cls == "Arrivals" and nat.insts[r] is on.character_item.nested[0]]
    assert ram_arrivals and nat.recs[ram_arrivals[0]]["extra_len"] == 1
    assert C._score_fast(on, [0, 1]).score != C._score_fast(off, [0, 1]).score


def test_capybara_style_slot_swaps():
    # Slot order changes (Capybara EV, arrange): orders are compiled per slot identity.
    plan = plan_of(rich_grid(), pin=ram(item("Arrivals", values=[150]), item("Ruler")),
                   stickers=[frank(item("Arrivals", values=[150]), item("Ruler")), item("Burrito"), item("Moai"),
                             None, item("Departures", values=[9])],
                   stamps=[snap(item("Ruler")), item("Abacus")])
    assert native.compile_reason(plan) is None
    orig = list(plan.stickers)
    paths = _paths(plan, ks=(2, 3), limit=25)
    for perm in ([0, 1, 2, 3, 4], [1, 0, 2, 3, 4], [4, 1, 2, 3, 0], [2, 3, 4, 1, 0], [0, 1, 2, 3, 4]):
        plan.stickers[:] = [orig[i] for i in perm]  # in place, like the Capybara swaps
        check_all(plan, paths)
    assert native.handle(plan).h.n_orders == 4


def test_duplicate_container_in_two_slots_falls_back():
    plan = plan_of(rich_grid(), stickers=[frank(item("Ruler")), item("Moai")])
    assert native.compile_reason(plan) is None
    check(plan, [0, 1, 2])
    plan.stickers[1] = plan.stickers[0]  # one stateful container object in two slots: two clones in Python
    assert native.score_value(plan, [0, 1, 2]) is None
    check(plan, [0, 1, 2])


# ---------------------------------------------------------------- scattered containers

def _scat_box(cls: str, nested: list[dict]) -> dict:
    st = {"id": CLASS_TO_SLUG[cls], "levels": [1], "nested": nested}
    return gt("ScatteredItem", item={"class": cls, "levels": [1]}, scat_state=st)


def test_scattered_containers():
    rows = rich_grid()
    rows[0][1] = _scat_box("RandomAccessMemory", [item("Ruler"), item("Avocado"), snap(item("Moai"))])
    rows[0][3] = _scat_box("Frankenstein", [item("BaseCamp", values=[5]), item("Scissors")])
    rows[3][3] = _scat_box("Snapshot", [item("Avocado")])
    rows[3][0] = _scat_box("Snapshot", [item("Scissors")])
    rows[2][3] = _scat_box("RandomAccessMemory", [])
    plan = plan_of(rows, pin=ram(item("Ruler")), stickers=[item("Abacus")], hourglass_count=1)
    assert native.compile_reason(plan) is None
    paths = [p for p in _paths(plan, ks=(2, 3, 4, 6), limit=200) if any(i in p for i in (1, 3, 15, 12, 11))]
    assert len(paths) > 100
    nat = 0
    for p in paths:
        if check(plan, p, ref=False) is not None:
            nat += 1
        assert _reason(plan, p) in (None, "scattered_vl"), p
    assert nat > len(paths) // 2


# ---------------------------------------------------------------- fuzz

def _part_row(rng: random.Random, big: bool, depth: int) -> dict:
    r = rng.random()
    if r < 0.12 and depth < 2:
        return _box_row(rng, big, depth + 1)
    if r < 0.18:
        return F._item_row(rng, "Scissors", big)
    if r < 0.22:
        return F._item_row(rng, rng.choice(["Hourglass", "Overhand", "HauntedMirror"]), big)
    if r < 0.40:
        return F._item_row(rng, rng.choice(STATEFUL + ["GoldenRecord", "Arrivals", "Departures", "Burrito"]), big)
    return F._item_row(rng, rng.choice(CLASSES), big)


def _box_row(rng: random.Random, big: bool, depth: int = 0) -> dict:
    cls = rng.choice(["RandomAccessMemory", "RandomAccessMemory", "Frankenstein", "Snapshot"])
    row = F._item_row(rng, cls, big)
    n = rng.choice([0, 1, 1]) if cls == "Snapshot" else rng.randint(0, 5)
    row["nested"] = [_part_row(rng, big, depth) for _ in range(n)]
    return row


def _container_loadout(rng: random.Random, big: bool) -> Loadout:
    lo = F.random_loadout(rng, CLASSES, big)
    st = json.loads(lo.extras["item_states"])
    if rng.random() < 0.7:
        st["pin"] = _box_row(rng, big)
    for key_ in ("stickers", "stamps"):
        for i in range(5):
            if rng.random() < 0.25:
                st[key_][i] = _box_row(rng, big)
    # equal Arrivals / Departures copies inside and outside Frankensteins at slots 0 / 4
    if rng.random() < 0.3:
        a = F._item_row(rng, rng.choice(["Arrivals", "Departures"]), big)
        st["stickers"][0 if a["id"] == CLASS_TO_SLUG["Arrivals"] else 4] = {
            **F._item_row(rng, "Frankenstein", big), "nested": [dict(a), F._item_row(rng, "Moai", big)]}
        if st["pin"] is not None and "nested" in st["pin"] and st["pin"]["id"] == CLASS_TO_SLUG["RandomAccessMemory"]:
            st["pin"]["nested"].append(dict(a))
    lo.extras["item_states"] = json.dumps(st)
    return lo


def _container_board(rng: random.Random, big: bool) -> Board:
    b = F.random_board(rng, CLASSES, big, size=rng.choice([5, 5, 6]))
    for _ in range(rng.randint(0, 2)):
        r, c = rng.randrange(b.rows), rng.randrange(b.cols)
        row = _box_row(rng, big)
        cls = {v: k for k, v in CLASS_TO_SLUG.items()}[row["id"]]
        raw = {"glyph": "ScatteredItem", "type": "Normal", "value": rng.randint(0, 9), "flags": [], "suit": "None",
               "item": {"class": cls, "levels": [1]}, "scat_state": row}
        b.tiles[r][c] = Tile(r, c, "?", "?", 0.0, metadata=F.tile_meta(raw))
    return b


@pytest.mark.parametrize("seed", [101, 202, 303])
def test_fuzz_containers(seed):
    F.PY_DIFFS.clear()
    rng = random.Random(seed)
    tot = {"plans": 0, "compiled": 0, "native": 0, "fallback": 0, "bad": []}
    reasons: dict = {}
    for k in range(70):
        big = k % 3 == 0
        plan = EnginePlan.build(_container_board(rng, big), _container_loadout(rng, big))
        tot["plans"] += 1
        why = native.compile_reason(plan)
        reasons[why] = reasons.get(why, 0) + 1
        if why is None:
            tot["compiled"] += 1
        paths = F.random_paths(rng, len(plan.grid.tiles), 30)
        word = rng.choice(["", "", "cat", "a dog"])
        n, f, bad = F.compare_plan(plan, paths, word, ref=False)
        tot["native"] += n
        tot["fallback"] += f
        tot["bad"] += bad
    assert tot["bad"] == []
    assert tot["compiled"] >= 0.8 * tot["plans"], reasons
    assert tot["native"] > tot["plans"] * 12, tot


# ---------------------------------------------------------------- search

def test_native_search_on_ram_board():
    pytest.importorskip("numba")
    from cursed_words_solver.engine import native_search
    from cursed_words_solver.engine import packet as P
    from cursed_words_solver.engine.search import ExactSearch
    from cursed_words_solver.engine.solver import _distinct

    if not native_search.AVAILABLE:
        pytest.skip("native search unavailable")
    from test_jit_parity import _search

    st = {"pin": ram(item("Parachute"), item("MagiciansHat"), item("Postbox"), item("Gorilla"), item("Burrito"),
                     item("Ruler")),
          "stickers": [frank(item("Arrivals", values=[150]), item("Footprints")), item("CrystalBall"),
                       item("CursedVHS"), item("CreakyChair"), item("Broom")],
          "stamps": [snap(item("Oden")), item("FoodPoisoning"), item("Supervillain"), item("HauntedMirror"),
                     item("HauntedHouse")]}
    lo = Loadout(extras={"item_states": json.dumps(st)})
    rows = ["catsx", "atexx", "stack", "xtacs", "acats"]
    for loadout in (lo, Loadout(extras={**lo.extras, "hourglass_count": "1"})):
        def make():
            ExactSearch._enum_cache.clear()
            return _search(rows, loadout)
        xs = make()
        assert native.compile_reason(xs.plan) is None
        got = native_search.find(xs, None)
        assert got is not None, dict(native_search.STATS)
        ref = _distinct(make().run(top_n=0, rank=lambda s: P.to_int(s)), frozenset())

        def norm(cs):
            return [(c.path, c.word, repr(c.score), type(c.score).__name__, bool(c.nondeterministic)) for c in cs]
        assert norm(got) == norm(ref)
        assert len(got) > 5
