"""Native scorer (``cws_native`` via ``engine/native.py``) vs ``calc._score_fast`` vs
``_score_ref``: the same ``(score, nondeterministic)``, int vs float type included.

* a committed sample of recorded training score calls
  (``tests/fixtures/native/score_calls_sample.pkl.xz``, made by
  ``scripts/native_parity.py --make-fixture``);
* synthetic plans for the frame branches the sample rarely hits: +-inf, int64 overflow
  (must FALLBACK, never saturate), nondeterministic glitch paths, negative values and
  bosses, Hourglass, Playing Favourites, Overhand / Human Boy repeats, Bones, Lexographer,
  poison, chess selections (take, en passant, slides, Full Moon, King of the Bridge),
  Capybara-style slot swaps;
* a fuzzer over random boards / loadouts drawn from the registered native hook classes
  (``native_fuzz.py``);
* the plumbing: env switches, cache lifetime, ``score_fast_value(s)`` and search results.

Skipped when the extension is not installed (or disabled by ``CWS_NO_NATIVE=1`` /
``CWS_NO_FASTCALC=1``).  ``CWS_REQUIRE_NATIVE=1`` turns a missing or unusable extension
into an import error instead (``engine/native.py``), so the run fails rather than skips.
Every test here runs with the extension's state check mode on (``native.set_state_check``).
"""

from __future__ import annotations

import collections
import copy
import itertools
import json
import lzma
import os
import pickle
import random
import subprocess
import sys
from pathlib import Path

import pytest

from cursed_words_solver.engine import calc as C
from cursed_words_solver.engine import native
from cursed_words_solver.engine.calc import EnginePlan
from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, ITEMS
from cursed_words_solver.engine.model import SEL_EN_PASSANT, SEL_NORMAL, SEL_TAKE
from cursed_words_solver.models import Board, Loadout, Tile

sys.path.insert(0, str(Path(__file__).parent))
import native_fuzz as F  # noqa: E402

pytestmark = pytest.mark.skipif(not native.AVAILABLE, reason=f"cws_native not usable: {native.LOAD_ERROR}")

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests" / "fixtures" / "native" / "score_calls_sample.pkl.xz"

BATCH1 = {"Abacus", "AlembicFlask", "ArtistsPalette", "CelestialBody", "DeepSeaHorror", "EightBall",
          "ElectricGuitar", "FishCake", "GlassOfMilk", "LabCoat", "MahjongRedDragon", "Moai", "MushroomUpgrade",
          "MysteriousAmulet", "NestEgg", "NumbersGiraffe", "Queen", "QueenOfSpades", "SequoiaSapling", "SlySpy",
          "Stiletto", "Stilton", "WadOfCash"}


def key(score, nd) -> tuple:
    return (repr(score), type(score).__name__, bool(nd))


@pytest.fixture(autouse=True)
def _restore():
    native.set_state_check(True)
    yield
    native.set_state_check(os.environ.get("CWS_NATIVE_CHECK") == "1")
    C.use_fastcalc(C.FASTCALC)


def check(plan: EnginePlan, path, word: str = "", ref: bool = True):
    """Asserts native == fast (== ref when ``ref``); returns the native result or None."""
    f = C._score_fast(plan, list(path), word)
    want = key(f.score, f.nondeterministic)
    if ref:
        r = plan._score_ref(list(path), word)
        assert key(r.score, r.nondeterministic) == want, ("python fast/ref differ", path)
    got = native.score_value(plan, list(path), word)
    if got is not None:
        assert key(*got) == want, (path, word, got, want)
    assert key(*plan.score_fast_value(tuple(path), word)) == want
    return got


# ---------------------------------------------------------------- builders

def gt(glyph="Letter", **kw) -> dict:
    raw = {"glyph": glyph, "type": kw.pop("type", "Normal"), "value": kw.pop("value", 1), "flags": kw.pop("flags", []),
           "suit": kw.pop("suit", "None")}
    if glyph in ("Letter", "Arrow"):
        raw["letter"] = kw.pop("letter", "a")
    raw.update(kw)
    return raw


def board(rows: list[list[dict]]) -> Board:
    h, w = len(rows), len(rows[0])
    # gt(..., scat_state={...}): the tile's exported scattered_item_state (native_fuzz.tile_meta)
    tiles = [[Tile(r, c, "?", "?", 0.0, metadata=F.tile_meta(rows[r][c])) for c in range(w)] for r in range(h)]
    return Board(tiles=tiles, money=0, rows=h, cols=w, active=[True] * (h * w), playable_max_row=h - 1,
                 playable_max_col=w - 1)


def item(cls: str, values=None, levels=None, colours=None, fields=None) -> dict:
    info = ITEMS[CLASS_TO_SLUG[cls]]
    n = len(info.components)
    row = {"id": CLASS_TO_SLUG[cls], "levels": levels or [1] * n,
           "values": values if values is not None else [c[2] for c in info.components], "fields": fields or {}}
    if colours is not None:
        row["colours"] = colours
    return row


def plan_of(rows, stickers=(), stamps=(), pin=None, money=0, **extras) -> EnginePlan:
    st = {"stickers": list(stickers) + [None] * (5 - len(stickers)),
          "stamps": list(stamps) + [None] * (5 - len(stamps)), "pin": pin}
    ex = {"item_states": json.dumps(st), "grid_number_exact": extras.pop("grid_number_exact", 1)}
    for k, v in extras.items():
        ex[k] = v if isinstance(v, (str, int)) else json.dumps(v)
    return EnginePlan.build(board(rows), Loadout(money=money, extras=ex))


def grid(n=4, **kw) -> list[list[dict]]:
    letters = "abcdeqiouxyzmnst"
    return [[gt(letter=letters[(r * n + c) % len(letters)], value=r + c + 1, **kw) for c in range(n)] for r in range(n)]


def all_paths(plan: EnginePlan, k: int, limit: int = 400) -> list[tuple]:
    out = list(itertools.permutations(range(len(plan.grid.tiles)), k))
    random.Random(k).shuffle(out)
    return out[:limit]


# ---------------------------------------------------------------- recorded sample

def _load_sample():
    with lzma.open(SAMPLE, "rb") as f:
        obj = pickle.load(f)
    plans = obj["plans"]
    return [(plans[c[0]], c[1], c[2], c[3], c[4], c[5]) for c in obj["calls"]]


def test_recorded_sample_parity():
    rec = _load_sample()
    assert len(rec) >= 2000
    nat = 0
    for plan, path, word, kw, score, nd in rec:
        f = C._score_fast(plan, list(path), word, **kw)
        r = plan._score_ref(list(path), word, **kw)
        want = key(f.score, f.nondeterministic)
        assert want == key(r.score, r.nondeterministic) == key(score, nd)
        got = native.score_value(plan, list(path), word, kw.get("words"))
        if got is not None:
            nat += 1
            assert key(*got) == want, (path, word)
    assert nat >= 500  # batch 1 alone covers ~35% of the sample


def test_recorded_sample_batched():
    by_plan: dict[int, list] = {}
    for plan, path, word, kw, score, nd in _load_sample():
        if not kw:
            by_plan.setdefault(id(plan), [plan, [], [], []])
            e = by_plan[id(plan)]
            e[1].append(tuple(path))
            e[2].append(word)
            e[3].append(key(score, nd))
    for plan, paths, words, wants in by_plan.values():
        got = plan.score_fast_values(paths, words)
        assert [key(*g) for g in got] == wants


# ---------------------------------------------------------------- synthetic frame cases

def test_registry_batch1():
    assert BATCH1 <= set(native.NATIVE_IDS)
    kinds = native._C.hook_kinds()
    assert all(kinds[c] == "T" for c in BATCH1)


def test_registry_kinds_match_python():
    # Every registered class: native tile / word / submission / apply kinds == items.py
    # registries (a dropped word hook would otherwise compile and score wrongly).
    assert native.KIND_MISMATCH == {}
    for cls, k in native._C.hook_kinds().items():
        assert native.python_kinds(cls) == k, cls
    assert native.python_kinds("Scissors") == "A"
    assert native.python_kinds("Snapshot") is None and native.python_kinds("Hourglass") is None


def test_kind_mismatch_falls_back(monkeypatch):
    monkeypatch.setitem(native.KIND_MISMATCH, "Abacus", "native 'T', python 'TW'")
    plan = plan_of(grid(3), stickers=[item("Abacus")])
    assert native.compile_reason(plan) == "kinds:Abacus"
    check(plan, [0, 1, 2])


def test_status_names_and_abi():
    names = native._C.status_names()
    assert names[0] == "ok" and names[1] == "order_miss" and "state_write" in names
    assert len(set(names)) == len(names)
    assert native._C.ABI_VERSION == native.ABI_VERSION
    assert native.LOAD_ERROR is None
    if native.SRC_DIR.is_dir():
        assert native._C.SOURCE_HASH == native._source_hash(native.SRC_DIR), "stale cws_native: rebuild it"


def _unport(monkeypatch, cls: str) -> None:
    """Make a real hooked class look unported (no native registration) for this test, so
    the test does not depend on which batches have landed."""
    if cls in native.NATIVE_IDS:
        monkeypatch.delitem(native.NATIVE_IDS, cls)
    assert native.has_python_hook(cls) and cls not in native.NATIVE_IDS


def test_unported_class_compile_fallback(monkeypatch):
    _unport(monkeypatch, "Bicycle")
    plan = plan_of(grid(), stickers=[item("Bicycle"), item("MysteriousAmulet", values=[3])])
    assert native.compile_reason(plan) == "unported:Bicycle"
    assert native.score_value(plan, [0, 1, 2]) is None
    assert key(*plan.score_fast_value((0, 1, 2))) == key(plan.score([0, 1, 2]).score, False)


def test_infinities():
    rows = [[gt("Number", number=3, value=4 * 10**18), gt("Number", number=2, value=-4 * 10**18), gt(letter="a")],
            [gt(letter="b", value=2**62), gt(letter="c"), gt("Number", number=1, value=0)]]
    plan = plan_of(rows, stickers=[item("LabCoat", values=[10**12]), item("MysteriousAmulet", values=[5])])
    assert native.compile_reason(plan) is None
    kinds = set()
    for k in (1, 2, 3):
        for p in all_paths(plan, k):
            got = check(plan, p)
            assert got is not None
            kinds.add(type(got[0]).__name__ + ("+" if got[0] > 0 else "-"))
    assert {"float+", "float-"} <= kinds  # +inf and -inf reached natively


def test_overflow_falls_back_not_saturates():
    # Robo Monkey: wb = -mod * money is an unbounded Python int.
    rows = grid(3)
    plan = plan_of(rows, stickers=[item("Abacus")], money=4 * 10**18, boss_modifiers=["robo_monkey"],
                   boss_modifier_floor_mods={"robo_monkey": 10**18})
    assert native.compile_reason(plan) is None
    before = native.STATS["overflow"]
    assert native.score_value(plan, [0, 1, 2]) is None
    assert native.STATS["overflow"] == before + 1
    check(plan, [0, 1, 2])
    # Stiletto: scale() beyond int64 (unclamped in Python).
    rows = [[gt(type="Red", value=4 * 10**18), gt(type="Red", value=3)], [gt(), gt(type="Red", value=-5)]]
    plan = plan_of(rows, stickers=[item("Stiletto"), item("Abacus")], grid_number_exact=2**40)
    assert native.score_value(plan, [0, 1]) is None
    assert native.STATS["scale_range"] >= 1
    check(plan, [0, 1])
    assert check(plan, [1, 3]) is not None  # small values stay native


def test_nondeterministic_glitch():
    rows = grid(3)
    rows[1][1] = gt(type="Glitch", letter="e", value=3)
    plan = plan_of(rows, stickers=[item("MysteriousAmulet", values=[2])])
    got = check(plan, [0, 4, 8])
    assert got is not None and got[1] is True
    assert check(plan, [0, 1, 2])[1] is False


def test_negative_values_and_bosses():
    rows = [[gt(letter="a", value=-7), gt("Currency", letter="$", value=-2)],
            [gt(type="Pink", value=-1), gt("Number", number=-4, value=-4, type="Red")]]
    for bosses in (["salamander"], ["fox"], ["robo_monkey"], ["salamander", "fox", "robo_monkey"]):
        for money in (0, 3, -2):
            plan = plan_of(rows, stickers=[item("Abacus", values=[0, -3]), item("SlySpy", values=[-2])], money=money,
                           boss_modifiers=bosses, boss_modifier_floor_mods={b: 2 for b in bosses},
                           consumable_rack_count=4)
            for k in (1, 2, 3, 4):
                for p in all_paths(plan, k, 60):
                    assert check(plan, p) is not None


def test_hourglass_reverses_order_and_bosses():
    rows = grid(3)
    rows[0][0] = gt("Number", number=3, value=3, type="Blue")
    # Abacus (+) then LabCoat (x) does not commute: the reversed order changes the score.
    loadout = dict(stickers=[item("Abacus", values=[0, 4]), item("LabCoat", values=[3])], money=5,
                   boss_modifiers=["salamander", "robo_monkey"],
                   boss_modifier_floor_mods={"salamander": 1, "robo_monkey": 2})
    plain = plan_of(rows, **loadout)
    hg = plan_of(rows, **loadout, hourglass_count=1)
    assert hg.hourglass_odd and not plain.hourglass_odd
    differ = 0
    for p in all_paths(hg, 3, 100):
        a, b = check(plain, p), check(hg, p)
        assert a is not None and b is not None
        differ += a != b
    assert differ


def test_overhand_and_human_boy_repeats():
    rows = [[gt(type="Red", value=3), gt(type="Red", value=5)], [gt(value=2), gt(type="Purple", value=7)]]
    for oh in (-1, 0, 1, 3):
        for hb in (0, 1, 3):
            plan = plan_of(rows, stickers=[item("Overhand", values=[oh]), item("Overhand", values=[2])],
                           stamps=[item("Stiletto"), item("RightHumanHand"), item("Stiletto")],
                           pin=item("HumanHands", values=[1, hb]), grid_number_exact=4)
            for p in all_paths(plan, 2, 20):
                assert check(plan, p) is not None


def test_negative_overhand_keeps_item_and_human_boy():
    # _score_ref applies 1 + human_boy + max(0, overhand); _score_fast used to add the raw
    # negative Overhand to the repeat count, cancelling the stamp and its Human Boy repeats.
    rows = [[gt(type="Red", value=3), gt(value=5)]]
    for oh in (-1, -2, -5):
        plan = plan_of(rows, stickers=[item("Abacus", values=[0, 0]), item("Overhand", values=[oh])],
                       stamps=[item("RightHumanHand"), item("QueenOfSpades", values=[2])],
                       pin=item("HumanHands", values=[1, 3]))
        assert plan.overhand == {1: oh} and plan.favourite_stamps == {1}
        assert C._score_fast(plan, [0, 1]).score == plan._score_ref([0, 1]).score == 64
        assert check(plan, [0, 1]) == (64, False)


def test_playing_favourites():
    rows = grid(3)
    st = [item("MysteriousAmulet", values=[3]), item("LeftHumanHand"), item("LeftHumanHand"), item("Abacus"),
          item("Queen")]
    sp = [item("SequoiaSapling", values=[2]), item("RightHumanHand"), item("QueenOfSpades", values=[3])]
    plan = plan_of(rows, stickers=st, stamps=sp, challenge_game_class="PlayingFavourites")
    assert "PlayingFavourites" in plan.challenges
    for p in all_paths(plan, 3, 120):
        assert check(plan, p) is not None


def test_bones_lexographer_poison():
    suits = ["Clubs", "Hearts", "Hearts", "Joker", "Spades", "Diamonds"]
    rows = [[gt(letter=l, suit=s, value=v) for l, s, v in zip("aabqkk", suits, range(6))],
            [gt("Number", number=n, suit=s, value=n) for n, s in zip((2, 3, 4, 5, 6, 0), suits)],
            [gt("BespokeCard", suit="Joker", value=1), gt("Chess", piece="Queen", suit="Hearts"), gt(type="Red"),
             gt(letter="z"), gt("Blank", value=0), gt("Arrow", letter="e")]]
    hist = [{"score": 181265, "skipped": False, "green_tile_count": 2, "red_tile_count": 0},
            {"score": 4 * 10**18, "skipped": True, "green_tile_count": 1, "red_tile_count": 1}]
    for ch in ("TheBonesRound", "Lexographer"):
        for martini in (False, True):
            st = [item("SlySpy", values=[2])] + ([item("Martini")] if martini else [])
            plan = plan_of(rows, stickers=st, challenge_game_class=ch, historic_words_exact=hist)
            assert plan.prev_words
            for k in (1, 3, 5):
                for p in all_paths(plan, k, 150):
                    assert check(plan, p) is not None


def _chess_rows():
    E = gt
    return [[E(letter="a"), E("Chess", piece="Rook", white=False), E(letter="b"), E(letter="c"), E(letter="d")],
            [E(letter="e"), E(letter="f"), E(letter="g"), E("Chess", piece="Bishop", white=True), E(letter="h")],
            [E(letter="i"), E(letter="j"), E(letter="k"), E(letter="l"), E(letter="m")],
            [E("Chess", piece="Pawn", white=True), E("Chess", piece="Pawn", white=False), E(letter="n"),
             E("Chess", piece="Queen", white=False, flags=["in_void"]), E(letter="o")],
            [E("Chess", piece="Pawn", white=False), E(letter="p", type="White"), E("Chess", piece="King", white=True),
             E("Chess", piece="Pawn", white=True, type="White"), E(letter="a")]]


_METHOD = {SEL_NORMAL: 0, SEL_TAKE: 1, SEL_EN_PASSANT: 2}


@pytest.mark.parametrize("extra", ["", "FullMoon", "KingOfTheBridge", "HungrySnake", "Sicilian"])
def test_chess_selections(extra):
    st = [item("MysteriousAmulet", values=[1])]
    kw = {}
    if extra == "Sicilian":
        kw["challenge_game_class"] = "SicilianDefense"
    elif extra:
        st.append(item(extra))
    plan = plan_of(_chess_rows(), stickers=st, **kw)
    assert native.compile_reason(plan) is None
    h = native.handle(plan).h
    seen = set()
    rng = random.Random(7)
    chess = [t.idx for t in plan.grid.tiles if t.glyph == "chess"]
    for _ in range(600):
        p = [rng.choice(chess)] + rng.sample(range(len(plan.grid.tiles)), rng.randint(1, 4))
        p = list(dict.fromkeys(p))
        tiles = [plan.grid.tiles[i] for i in p]
        want = [(_METHOD[s.method], s.move_distance, bool(s.wobbly)) for s in plan.selections(tiles, set())]
        got = h.debug_selections(p)
        assert got == want, (extra, p)
        seen.update((m, d > 0) for m, d, _ in got)
        assert check(plan, p) is not None
    assert (1, False) in seen
    assert ((0, True) in seen) == (extra != "Sicilian")  # Sicilian Defense: no slides
    if extra in ("", "HungrySnake"):
        assert any(m == 2 for m, _ in seen)  # en passant reached


def test_capybara_slot_swaps():
    rows = grid(3)
    st = [item("Abacus", values=[0, 2]), item("LabCoat", values=[2]), item("SequoiaSapling", values=[3]),
          item("QueenOfSpades", values=[-1]), item("Moai", values=[4])]
    plan = plan_of(rows, stickers=st)
    paths = all_paths(plan, 3, 40)
    base = list(plan.stickers)
    for perm in list(itertools.permutations(range(5)))[:30]:
        plan.stickers = [base[i] for i in perm]
        for p in paths:
            assert check(plan, p, ref=False) is not None
    assert native.handle(plan).h.n_orders >= 30


def _fallback_reason(plan, path) -> str | None:
    """The per-call status name when ``path`` falls back, None when it runs natively."""
    snap = dict(native.STATS)
    if native.score_value(plan, list(path)) is not None:
        return None
    diff = [k for k, v in native.STATS.items() if v != snap.get(k, 0)]
    return diff[0] if diff else "?"


def _python_wobbly(plan, path) -> list[bool]:
    tiles = [plan.grid.tiles[i] for i in path]
    classes = {ITEMS[t.item].cls for t in tiles if t.item and t.item in ITEMS}
    return [s.wobbly for s in plan.selections(tiles, classes)]


def _scat(cls: str, colours=None, nested=None, **kw) -> dict:
    """A scattered item tile with an exported state (colours / nested parts)."""
    st = {"id": CLASS_TO_SLUG[cls], "levels": [1]}
    if colours is not None:
        st["colours"] = colours
    if nested is not None:
        st["nested"] = [{"id": CLASS_TO_SLUG[c], "levels": [1]} for c in nested]
    return gt("ScatteredItem", item={"class": cls, "levels": [1]}, scat_state=st, **kw)


def test_scattered_items_on_path(monkeypatch):
    _unport(monkeypatch, "Bicycle")
    rows = grid(4)
    rows[0][0] = gt(letter="q", value=3)
    rows[0][1] = gt("ScatteredItem", item={"class": "MysteriousAmulet", "levels": [2]})
    rows[1][1] = gt("ScatteredItem", item={"class": "Queen", "levels": [1]})  # VL-relevant: wobbly table
    rows[2][2] = gt("ScatteredItem", item={"class": "Bicycle", "levels": [1]})  # unported: per-call fallback
    rows[3][3] = gt("ScatteredItem", item={"class": "Hourglass", "levels": [1]})  # no hook
    plan = plan_of(rows, stickers=[item("Abacus")], challenge_game_class="Lexographer")
    assert native.compile_reason(plan) is None
    assert check(plan, [0, 1, 2]) is not None
    assert check(plan, [0, 5, 2]) is not None  # Queen: "q" wobbles, Lexographer zeroes it
    assert _python_wobbly(plan, [0, 5, 2])[0] and not _python_wobbly(plan, [0, 1, 2])[0]
    assert [w for _m, _d, w in native.handle(plan).h.debug_selections([0, 5, 2])] == _python_wobbly(plan, [0, 5, 2])
    assert C._score_fast(plan, [0, 5, 2]).score != C._score_fast(plan, [0, 1, 2]).score
    assert _fallback_reason(plan, [0, 10, 2]) == "scattered_unsupported"
    check(plan, [0, 10, 2])
    assert check(plan, [0, 15, 1]) is not None


def _vl_rows(env_a, env_b):
    """4x4 board: blue / purple / red letters, two Red Envelopes (colours env_a, env_b), a
    Queen and a Card Shark; "q", "c", "s" letters and suited cards."""
    rows = grid(4)
    rows[0][0] = gt(letter="q", value=3, type="Blue")
    rows[0][2] = gt(letter="e", value=2, type="Purple")
    rows[0][3] = gt(letter="r", value=4, type="Red")
    rows[1][0] = gt("BespokeCard", letter="c", suit="Clubs", value=5)
    rows[1][2] = gt("BespokeCard", letter="h", suit="Spades", value=6)
    rows[0][1] = _scat("RedEnvelope", colours=env_a)
    rows[2][1] = _scat("RedEnvelope", colours=env_b)
    rows[1][1] = _scat("Queen")
    rows[3][2] = _scat("CardShark")
    return rows


def test_scattered_vl_tables():
    # Two Red Envelopes with the same colours: the class memo is exact -> native.
    plan = plan_of(_vl_rows(["Blue"], ["Blue"]), stickers=[item("Abacus"), item("Moai")],
                   challenge_game_class="Lexographer")
    assert native.compile_reason(plan) is None
    paths = all_paths(plan, 3, 300) + all_paths(plan, 5, 300)
    nat = 0
    for p in paths:
        if check(plan, p) is not None:
            nat += 1
        assert _fallback_reason(plan, p) is None, p
        assert [w for _m, _d, w in native.handle(plan).h.debug_selections(list(p))] == _python_wobbly(plan, p)
    assert nat == len(paths)
    # the tables matter: a path's wobbly differs from the per-tile vl somewhere
    assert any(_python_wobbly(plan, p) != [plan._fastcalc.recs[i].vl for i in p] for p in paths)


def test_scattered_vl_inconsistent_class_falls_back():
    # Red Envelopes with different colours share one memo key (frozenset of classes) in
    # _score_fast: the first path wins, so native leaves both tiles on Python.
    plan = plan_of(_vl_rows(["Blue"], ["Red"]), stickers=[item("Abacus")], challenge_game_class="Lexographer")
    assert native.compile_reason(plan) is None
    assert _fallback_reason(plan, [0, 1, 2]) == "scattered_vl"
    assert _fallback_reason(plan, [0, 9, 2]) == "scattered_vl"
    assert _fallback_reason(plan, [0, 5, 3]) is None  # Queen only
    assert _fallback_reason(plan, [0, 14, 7]) is None  # Card Shark only
    for p in all_paths(plan, 4, 200):
        check(plan, p, ref=False)  # _score_fast's memo may legitimately differ from _score_ref here


def test_scattered_containers_stay_on_python():
    # Scattered containers are never seen on real boards (0 of the recorded round logs):
    # applied as parts (calc._apply_dyn, spec C8), they stay on Python.  A nested Evil
    # Monkey (path-position wobbly, not caught by dlc_ref) is excluded from the tables.
    rows = grid(4)
    rows[0][1] = _scat("RandomAccessMemory", nested=["Queen"])
    rows[1][1] = _scat("Snapshot", nested=["EvilMonkey"])
    rows[2][2] = _scat("Queen")
    plan = plan_of(rows, stickers=[item("Abacus")])
    assert native.compile_reason(plan) is None
    assert _fallback_reason(plan, [0, 1, 2]) == "scattered_unsupported"
    assert _fallback_reason(plan, [0, 5, 2]) == "scattered_vl"
    assert _fallback_reason(plan, [0, 10, 3]) is None
    for p in ([0, 1, 2], [0, 5, 2], [0, 10, 3], [1, 10, 5]):
        check(plan, p, ref=False)


def test_fuzz_scattered_vl():
    F.PY_DIFFS.clear()
    tot = F.fuzz(seed=23, plans=100, paths_per_plan=40, classes=sorted(BATCH1), scatter_vl=True)
    assert tot["bad"] == []
    assert tot["native"] > tot["plans"] * 15


def test_fuzz_batch1():
    F.PY_DIFFS.clear()
    # Pinned class list: other batches' registrations must not change this random stream.
    tot = F.fuzz(seed=11, plans=120, paths_per_plan=40, classes=sorted(BATCH1))
    assert tot["bad"] == []
    assert tot["compiled"] == tot["plans"]
    assert tot["native"] > tot["plans"] * 15


# ---------------------------------------------------------------- plumbing

def test_cache_lifetime_and_pickle():
    plan = plan_of(grid(3), stickers=[item("MysteriousAmulet")])
    nat = native.handle(plan)
    assert nat and plan._fastcalc.native is nat
    clone = pickle.loads(pickle.dumps(plan))
    assert "_fastcalc" not in clone.__dict__
    assert key(*clone.score_fast_value((0, 1))) == key(*plan.score_fast_value((0, 1)))
    deep = copy.deepcopy(plan)
    assert "_fastcalc" not in deep.__dict__
    plan.invalidate_score_cache()
    assert "_fastcalc" not in plan.__dict__
    assert native.handle(plan) is not nat


def test_reference_mode_and_patch_skip_native():
    plan = plan_of(grid(3), stickers=[item("MysteriousAmulet")])
    C.use_fastcalc(False)
    assert not native.enabled() and native.score_value(plan, [0, 1]) is None
    calls = []
    ref = EnginePlan._score_ref

    def spy(self, path, word="", **kw):
        calls.append(path)
        return ref(self, path, word, **kw)

    EnginePlan.score = spy
    try:
        plan.score_fast_value((0, 1))
        plan.score_fast_values([(0, 1), (1, 2)])
    finally:
        C.use_fastcalc(C.FASTCALC)
    assert len(calls) == 3


@pytest.mark.parametrize("env", ["CWS_NO_NATIVE", "CWS_NO_FASTCALC"])
def test_env_disables_native(env):
    code = "from cursed_words_solver.engine import native, calc; print(native.AVAILABLE, calc._NATIVE_ON)"
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, env: "1"}, cwd=ROOT, capture_output=True,
                         text=True, check=True)
    assert out.stdout.split() == ["False", "False"]


class _Dict:
    """``WordDictionary``-like (``solver.trie_for`` reads ``.words``)."""

    def __init__(self, words):
        self.words = words


def test_search_results_identical_with_and_without_native(monkeypatch):
    from cursed_words_solver.engine.search import ExactSearch
    from cursed_words_solver.engine.solver import trie_for

    rows = grid(4)
    plan = plan_of(rows, stickers=[item("MysteriousAmulet", values=[3]), item("SequoiaSapling", values=[2])])
    words = sorted({"".join(p) for k in (2, 3, 4) for p in itertools.permutations("abcdeiou", k)})[:4000]
    trie = trie_for(_Dict(words))

    def run():
        ExactSearch._enum_cache.clear()
        s = ExactSearch(plan, trie)
        return [(c.path, c.word, repr(c.score), c.nondeterministic) for c in s.run(top_n=0)]

    with_native = run()
    h = native.handle(plan).h
    assert len(with_native) > 50
    assert h.native_ok >= len(with_native)  # the batched search scoring really ran natively
    monkeypatch.setattr(C, "_NATIVE_ON", False)
    plan.invalidate_score_cache()
    assert run() == with_native


# ---------------------------------------------------------------- compile gates

def test_same_stateful_instance_in_two_slots_falls_back():
    # Python clones a stateful item once per slot (two independent states).
    plan = plan_of(grid(3), stickers=[item("MushroomUpgrade"), item("Abacus")])
    assert native.compile_reason(plan) is None
    assert check(plan, [0, 1, 2]) is not None
    plan.stickers[2] = plan.stickers[0]  # same MushroomUpgrade object in a second slot
    assert check(plan, [0, 1, 2]) is None  # order not compiled: Python
    plan.invalidate_score_cache()
    assert native.compile_reason(plan) == "dup_stateful"
    # A non-stateful instance shared by two slots is shared in Python too: native.
    plan2 = plan_of(grid(3), stickers=[item("Abacus", values=[0, 2])])
    plan2.stickers[1] = plan2.stickers[0]
    plan2.invalidate_score_cache()
    assert native.compile_reason(plan2) is None
    assert check(plan2, [0, 1, 2]) is not None


def test_unpacked_stateful_items_get_their_own_records():
    plan = plan_of(grid(3), stickers=[item("MushroomUpgrade"), item("Abacus")])
    st0, st1 = plan.stickers[0], plan.stickers[1]
    assert st0 in plan.unpacked and st1 in plan.unpacked
    nat = native.handle(plan)
    ups = nat.h.unpacked
    ru0 = ups[[i for i, u in enumerate(plan.unpacked) if u is st0][0]]
    ru1 = ups[[i for i, u in enumerate(plan.unpacked) if u is st1][0]]
    assert ru0 != nat.recmap[id(st0)]  # stateful: a separate (never applied) record
    assert ru1 == nat.recmap[id(st1)]  # non-stateful: the same object, the same record
    assert check(plan, [0, 1, 2]) is not None


def test_unknown_state_keys_fall_back():
    plan = plan_of(grid(3), stickers=[item("Abacus"), item("Hourglass")])
    plan.stickers[0].state["letter_counts"] = {"a": 1}  # read by no batch-1 encoder
    plan.stickers[1].state["whatever"] = 3.5  # hookless item: not gated
    assert native.compile_reason(plan) == "state:Abacus.letter_counts"
    plan.stickers[0].state["letter_counts"] = None
    plan.stickers[0].state["_fields"] = {"X": 1}  # raw export fields: read only by DLC rules
    plan.invalidate_score_cache()
    assert native.compile_reason(plan) is None
    plan.stickers[0].state["bonus"] = 1.5  # a float in an int slot
    plan.invalidate_score_cache()
    assert native.compile_reason(plan) == "state:Abacus.bonus"


def test_dyn_needs_a_stateful_class(monkeypatch):
    from cursed_words_solver.engine import native_items

    monkeypatch.setitem(native_items.ENCODERS, "Abacus", lambda ectx, inst, rec: rec.dyn([1, 2]))
    plan = plan_of(grid(3), stickers=[item("Abacus")])
    assert native.compile_reason(plan) == "dyn_nonstateful"
    with pytest.raises(ValueError, match="dyn on a non-stateful"):
        fields = dict.fromkeys(native._ITEM_FIELDS, 0)
        fields.update(hook=-1, dyn_len=1)
        native._C.Plan(dict(n_tiles=0, width=1, height=1, money=0, rack=0, grid_number=1, gdn=1, flags=0,
                            cursed_bosses_defeated=0, n_word_queries=0, bx0=0, by0=0, bw=1, bh=1),
                       [], [-1], [], [], [], [fields[k] for k in native._ITEM_FIELDS], [], [7], [], [], [])


def test_out_of_range_fields_fall_back(monkeypatch):
    # int64 values that do not fit the native field type are rejected, never truncated.
    monkeypatch.setattr(native, "LETTER_VALUES", {**native.LETTER_VALUES, "a": 2**40})
    plan = plan_of(grid(3), stickers=[item("Abacus")])
    reason = native.compile_reason(plan)
    assert reason.startswith("encode_error:ValueError") and "tile.letter_value" in reason
    check(plan, [0, 1, 2])


def test_any_build_exception_falls_back(monkeypatch):
    rows = grid(3)
    rows[2][2] = gt("ScatteredItem", item={"class": "MysteriousAmulet", "levels": [2]})
    plan = plan_of(rows, stickers=[item("Abacus")])

    def boom(*a, **k):
        raise KeyError("malformed scattered tile")

    monkeypatch.setattr(C, "_scattered", boom)
    assert native.compile_reason(plan).startswith("encode_error:KeyError")
    monkeypatch.undo()
    assert key(*plan.score_fast_value((0, 1, 2))) == key(C._score_fast(plan, [0, 1, 2]).score, False)


def test_prev_words_encoded():
    hist = [{"score": 10, "skipped": False, "green_tile_count": 0, "red_tile_count": 1},
            {"score": 4 * 10**30, "skipped": False, "green_tile_count": 0, "red_tile_count": 0},
            {"score": 5, "skipped": True, "green_tile_count": 1, "red_tile_count": 0}]
    plan = plan_of(grid(3), stickers=[item("Abacus")], historic_words_exact=hist)
    assert len(plan.prev_words) == 3
    nat = native.handle(plan)
    assert nat and nat.h.n_prev_words == 3 and nat.h.last_prev == 1
    rows = [native._encode_prev(native.EncodeCtx(plan, plan._fastcalc), w) for w in plan.prev_words]
    f = native._PREV_FIELDS
    assert rows[0][f.index("score")] == 10 and rows[0][f.index("score_ok")] == 1
    assert rows[1][f.index("score_ok")] == 0  # beyond int64: hooks must not read it
    assert rows[2][f.index("skipped")] == 1


def test_state_check_mode_catches_non_stateful_writes(monkeypatch):
    # MushroomUpgrade's hook writes its state; compiled as non-stateful it must be caught.
    rows = [[gt(type="Red"), gt(type="Red")], [gt(), gt()]]
    plan = plan_of(rows, stickers=[item("MushroomUpgrade")])
    monkeypatch.setattr(C, "_STATEFUL", C._STATEFUL - {"MushroomUpgrade"})
    assert native.compile_reason(plan) is None
    assert not native.handle(plan).h.item_stateful(0)
    with pytest.raises(RuntimeError, match="non-stateful"):
        native.score_value(plan, [0, 1])
    native.set_state_check(False)
    assert native.score_value(plan, [0, 1]) is not None


@pytest.mark.parametrize("body", ["ABI_VERSION = 1\n", "ABI_VERSION = 2\n", "ABI_VERSION = 3\n", "raise RuntimeError('init failed')\n"])
def test_foreign_or_broken_module_falls_back(tmp_path, body):
    (tmp_path / "cws_native.py").write_text(body)
    code = ("from cursed_words_solver.engine import native, calc; "
            "print(native.AVAILABLE, calc._NATIVE_ON, native.LOAD_ERROR is not None)")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path), str(ROOT)])}
    env.pop("CWS_REQUIRE_NATIVE", None)
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "False", "True"]
    env["CWS_REQUIRE_NATIVE"] = "1"
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True)
    assert out.returncode != 0 and "CWS_REQUIRE_NATIVE" in out.stderr


def test_capybara_expected_score_native_orders():
    """``solver._expected_score`` / ``capybara_score_range`` score each slot ordering through
    ``score_fast_value``: native for the first 512 orders compiled on the plan, Python after
    that (orders_full), with the same EV / min / max as the Python scorer."""
    from cursed_words_solver.engine import solver as S

    rows = grid(3)
    rows[0][0] = gt("Number", number=3, value=3, type="Blue")
    # order-sensitive: + then x differs from x then +
    plan = plan_of(rows, stickers=[item("Abacus", values=[0, 4]), item("LabCoat", values=[3]),
                                   item("Abacus", values=[0, 2]), item("LabCoat", values=[2])],
                   stamps=[item("Stiletto"), item("LabCoat", values=[2])])
    path = (0, 1, 4)
    orderings = S._orderings(plan, 2, random.Random(0), limit=10**9)
    assert len(orderings) > 512
    before = collections.Counter(native.STATS)
    got = S._expected_score(plan, path, "", orderings)
    C.use_fastcalc(False)
    want = S._expected_score(plan, path, "", orderings)
    C.use_fastcalc(True)
    assert got == want and len({o for o in (got[1], got[2])}) == 2
    assert native.handle(plan).orders_full  # 512 native orders, the rest fell back
    assert sum((native.STATS - before).values()) == len(orderings) - 512
    # a fresh plan stays below the cap with the EV sample (_CAPYBARA_SAMPLES orderings)
    plan.invalidate_score_cache()
    sample = S._orderings(plan, 2, random.Random(0))
    before = collections.Counter(native.STATS)
    assert S._expected_score(plan, path, "", sample) == _py_expected(S, plan, path, sample)
    assert native.STATS == before and not native.handle(plan).orders_full


def _py_expected(S, plan, path, orderings):
    C.use_fastcalc(False)
    try:
        return S._expected_score(plan, path, "", orderings)
    finally:
        C.use_fastcalc(True)
