"""Native exact search (``engine/native_search.py`` + ``native/src/search.cpp``) vs the Python
``ExactSearch.run`` + ``solver._distinct``: the ordered candidate lists (path, word, score
value, int vs inf type, nondeterministic flag) must be identical. Spec: native/spec/search.md.
"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("numba")

from cursed_words_solver.engine import native, native_search  # noqa: E402
from cursed_words_solver.engine import packet as P  # noqa: E402
from cursed_words_solver.engine.calc import EnginePlan  # noqa: E402
from cursed_words_solver.engine.search import ExactSearch  # noqa: E402
from cursed_words_solver.engine.solver import _distinct, trie_for  # noqa: E402
from cursed_words_solver.models import Loadout, LoadoutItem, TileColor  # noqa: E402

if not native_search.AVAILABLE:  # CWS_REQUIRE_NATIVE=1 turns a missing module into an import error
    pytest.skip(f"cws_native search unavailable ({native.LOAD_ERROR or 'no search_run'})", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).parent))
from test_jit_parity import _CAPTURES, FIXTURES, _scaled_budgets, _search, _stamps  # noqa: E402

_ROWS = ["catsx", "atexF", "stack", "xtaHs", "acats"]
_WILD = ["c?ts1", "2te?x", "st3ck", "x?a4s", "ac5?s"]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(ExactSearch, "enum_cache_size", 0)
    native.set_state_check(True)
    ExactSearch._enum_cache.clear()
    yield
    native.set_state_check(False)


def _norm(cands):
    return [(c.path, c.word, repr(c.score), type(c.score).__name__, bool(c.nondeterministic)) for c in cands]


def _identity(x):
    return x


def _cmp(make, rank=None, req=frozenset(), *, expect=True, limit=None):
    """Native ``find`` vs Python ``_distinct(run(...))`` on two fresh searches."""
    xs = make()
    got = native_search.find(xs, rank, req, limit=limit)
    if not expect:
        assert got is None
        return None
    assert got is not None, dict(native_search.STATS)
    rf = rank or _identity
    ref = _distinct(make().run(top_n=0, rank=lambda s: rf(P.to_int(s))), req)
    if limit:
        ref = ref[:limit]
    assert _norm(got) == _norm(ref)
    # raw form: run(top_n=0) without rank, no _distinct
    raw = native_search.find(make(), None, distinct=False, raw=True)
    assert raw is not None
    assert _norm(raw) == _norm(make().run(top_n=0))
    return got


def _tight(rows, loadout=None, **kw):
    def make():
        xs = _search(rows, loadout, **kw)
        xs.exhaustive_node_budget = xs.min_start_node_budget = 50
        xs.subset_path_budget = 400
        xs.beam_fixed_width = 8
        return xs
    return make


def _rank(extras):
    from cursed_words_solver.rules.quest_scoring import search_rank_function

    return search_rank_function(Loadout(extras=extras))


def test_plain_and_dynamic_inventory_boards() -> None:
    assert _cmp(lambda: _search(["catsx", "atexx", "stack", "xtacs", "acats"]))
    xs = _search(_ROWS)
    assert xs.super_inv.classes - xs.base_inv.classes  # Full Moon / Hungry Snake picked up mid-path
    assert _cmp(lambda: _search(_ROWS))
    assert native.compile_reason(xs.plan) is None


def test_budget_overflow_subset_tier_and_beam() -> None:
    for loadout in (None, _stamps("number_go_up"), _stamps("test_tube")):
        _cmp(lambda: _search(_WILD, loadout))
        got = _cmp(_tight(_WILD, loadout))
        assert got
    # Microscope with a value-0 tile is a DLC search (Python); without one it runs natively
    _cmp(lambda: _search(_WILD, _stamps("microscope")), expect=False)
    nums = ["c1ts2", "3texx", "st4ck", "x5a6s", "ac7xs"]
    _cmp(lambda: _search(nums, _stamps("microscope")))
    _cmp(_tight(nums, _stamps("microscope")))
    xs = _tight(_WILD)()
    native_search.find(xs, None)
    assert xs.stats.extra["exhaustive"] is False  # beam ran


def test_scattered_letter_items_and_portals() -> None:
    rows = ["jests", "zxtea", "cSxat", "Rsack", "aJZCs"]
    colors = {(0, 1): TileColor.WHITE, (2, 3): TileColor.RED}
    _cmp(lambda: _search(rows, colors=colors))
    _cmp(lambda: _search(rows, _stamps("full_moon", "card_shark"), colors=colors))
    _cmp(_tight(rows, colors=colors))
    # owned class also scattered (spec C1): super == base classes, valid_word still widens colours
    _cmp(lambda: _search(["catsx", "atexR", "stack", "xtacs", "acats"], _stamps("red_envelope")))


def test_number_go_up_scattered(monkeypatch) -> None:
    import test_jit_parity

    monkeypatch.setitem(test_jit_parity._ITEM_KEYS, "N", "number_go_up")
    rows = ["c1t2s", "3teNx", "st4ck", "x5a6s", "ac7ts"]
    _cmp(lambda: _search(rows))
    _cmp(lambda: _search(rows, _stamps("number_go_up")))
    _cmp(_tight(rows))


def test_accumulator_words_and_michaels_book() -> None:
    acc = Loadout(stickers=[LoadoutItem("bar_chart", "bar_chart", 1)], extras={"accumulator_words": '["xta", "cat", "one"]'})
    xs = _search(_ROWS, acc)
    assert xs.acc_trie is not None
    _cmp(lambda: _search(_ROWS, acc))
    _cmp(_tight(_WILD, acc))
    num_only = Loadout(stickers=[LoadoutItem("bar_chart", "bar_chart", 1)], extras={"accumulator_words": '["12", "3"]'})
    _cmp(lambda: _search(_WILD, num_only))  # root-only accumulator trie (spec C8)
    book = _stamps("michael_s_book")
    _cmp(lambda: _search(_ROWS, book))
    _cmp(_tight(_WILD, book))


def test_challenges_and_rank_kinds() -> None:
    chromo = Loadout(extras={"challenge_game_class": "Chromaphobia"})
    colors = {(0, 0): TileColor.RED, (2, 2): TileColor.BLUE}
    _cmp(lambda: _search(_ROWS, chromo, colors=colors))
    for center in ("7", "-1", "99"):
        up = Loadout(extras={"challenge_game_class": "UpAndUp", "up_and_up_center_index": center})
        _cmp(lambda: _search(_ROWS, up))
    tw = {"challenge_game_class": "TwoWrongs"}
    rank = _rank(tw)
    assert native_search.rank_spec(rank)[0] == native_search.RK_NEG

    def two_wrongs():
        xs = _search(_WILD, Loadout(extras=tw))
        xs.max_exact_paths = 20  # 4-group shortlist
        return xs
    _cmp(two_wrongs, rank)
    bull = {"challenge_game_class": "Bullseye", "encounter_remaining_target": "37"}
    rank = _rank(bull)
    assert native_search.rank_spec(rank) == (native_search.RK_BULLSEYE, 37.0)
    _cmp(lambda: _search(_WILD, Loadout(extras=bull)), rank)
    _cmp(lambda: _search(_WILD), float)
    assert native_search.rank_spec(lambda s: s) is None  # unknown callables fall back
    assert native_search.find(_search(_ROWS), lambda s: -s) is None


def test_shortlist_required_and_limit() -> None:
    def short():
        xs = _search(_WILD)
        xs.max_exact_paths = 25
        return xs
    _cmp(short)
    got = _cmp(lambda: _search(_ROWS))
    first = got[0].path
    _cmp(lambda: _search(_ROWS), req=frozenset(first[:1]))
    _cmp(lambda: _search(_ROWS), limit=3)
    assert native_search.find(_search(_ROWS), None, frozenset({999})) == []


def test_fallbacks() -> None:
    qrows = ["quits", "aqtea", "stqck", "xtaqs", "acats"]
    _cmp(lambda: _search(qrows, _stamps("queenie")), expect=False)  # "qu" tokens
    honey = Loadout(stickers=[LoadoutItem("honeypot", "honeypot", 1)], extras={"wolf_max_length": "4"})
    _cmp(lambda: _search(_ROWS, honey), expect=False)
    big = ["catsxcats", "atexxatex", "stackstac", "xtacsxtac", "acatsacat", "teastease", "eatseatsx", "setsatsea"]
    _cmp(lambda: _search(big), expect=False)  # > 64 tiles
    _cmp(lambda: _search(["FcatH", "RateS", "stZck", "JtaCs", "acTts"]), expect=False)  # > 5 item classes
    xs = _search(_ROWS)
    xs.use_native = False
    assert native_search.find(xs, None) is None
    two = Loadout(extras={"challenge_game_class": "Chromaphobia", "challenge_classes": '["Cursophobia"]'})
    xs = _search(_ROWS, two)
    assert xs.plan.dlc_ref and native_search.find(xs, None) is None  # scorer: dlc_ref


def test_patched_search_functions_fall_back(monkeypatch) -> None:
    """A replaced ExactSearch / engine.search function (test shadows) keeps the search in Python."""
    from cursed_words_solver.engine import search as S

    assert native_search.find(_search(_ROWS), None) is not None
    orig = ExactSearch.enumerate
    with monkeypatch.context() as m:
        m.setattr(ExactSearch, "enumerate", lambda self, *a, **k: orig(self, *a, **k))
        assert native_search.gate(_search(_ROWS)) == "patched"
    with monkeypatch.context() as m:
        m.setattr(S, "_np_advance", lambda *a, **k: None)
        assert native_search.gate(_search(_ROWS)) == "patched"
    xs = _search(_ROWS)
    xs.beam_search = lambda *a, **k: None
    assert native_search.gate(xs) == "patched"
    assert native_search.gate(_search(_ROWS)) is None


def test_python_scored_calls_and_interrupt(monkeypatch) -> None:
    """Every scattered tile on Python (per-call FALLBACK): results still identical; a
    KeyboardInterrupt in the Python scorer propagates, any other error falls back."""
    rows = ["jests", "zxtea", "cSxat", "Rsack", "aJZCs"]
    monkeypatch.setattr(native, "_scat_code", lambda *a, **k: -3)
    _cmp(lambda: _search(rows))
    xs = _search(rows)
    assert native_search.find(xs, None) and xs.stats.extra["native_python_scored"] > 0

    def interrupt(*a):
        raise KeyboardInterrupt

    def fail(*a):
        raise RuntimeError("scorer")

    xs = _search(rows)
    xs.plan.score_fast_value = interrupt
    with pytest.raises(KeyboardInterrupt):
        native_search.find(xs, None)
    xs = _search(rows)
    xs.plan.score_fast_value = fail
    assert native_search.find(xs, None) is None


def test_solver_uses_native(monkeypatch) -> None:
    from test_jit_parity import _tile

    from cursed_words_solver.engine import solver
    from cursed_words_solver.models import Board
    from cursed_words_solver.sim.game.agent import _NameDictionary

    board = Board(tiles=[[_tile(r, c, ch) for c, ch in enumerate(line)] for r, line in enumerate(_ROWS)], money=0)
    calls = []
    orig = native_search.find
    monkeypatch.setattr(native_search, "find", lambda *a, **k: calls.append(1) or orig(*a, **k))
    d = _NameDictionary({"cat", "cats", "act", "at", "tea", "sat", "eat", "stack", "taste"})

    def words(**kw):
        r, info = solver.exact_find_best_words(d, board, Loadout(), top_n=5, **kw)
        return [(x.word, x.path, x.score, x.rank_score) for x in r], info

    a, info = words()
    assert info.get("native_search") and a
    monkeypatch.setattr(ExactSearch, "use_native", False)
    b, _ = words()
    assert a == b
    monkeypatch.setattr(ExactSearch, "use_native", True)
    words(deadline=time.perf_counter() + 5)
    assert len(calls) == 2  # a deadline search never calls it


@pytest.fixture(scope="module")
def cands():
    from cursed_words_solver.sim.game.agent import Candidates

    return Candidates(effort=0.05, cheap_floor=True)


@pytest.mark.parametrize("budgets", ["train", "default"])
def test_capture_fixtures(cands, monkeypatch, budgets) -> None:
    from test_engine_captures import _load

    from cursed_words_solver.rules.quest_scoring import search_rank_function
    from cursed_words_solver.sim.replay import prepare_replay

    if budgets == "train":
        _scaled_budgets(monkeypatch)
    trie = trie_for(cands.dictionary)
    covered = 0
    for rel in _CAPTURES:
        prep, err = prepare_replay(_load(FIXTURES / rel))
        assert prep is not None, (rel, err)
        rank = search_rank_function(prep.loadout)

        def make():
            return ExactSearch(EnginePlan.build(prep.board, prep.loadout), trie)
        if native_search.find(make(), rank) is None:
            continue
        _cmp(make, rank)
        covered += 1
    assert covered >= 5, dict(native_search.STATS)


def test_cwenv_run(cands, monkeypatch) -> None:
    """Training workload (CWEnv + Candidates(effort=0.05, cheap_floor=True)): every
    deterministic search of a few steps, native vs Python."""
    import collections

    from cursed_words_solver.engine import solver
    from cursed_words_solver.rl.env import CWEnv

    seen = []
    orig = solver.exact_find_best_words

    def both(dictionary, board, loadout, **kw):
        if kw.get("deadline") is None and kw.get("cancel_check") is None and len(seen) < 40:
            res = []
            for use in (True, False):
                monkeypatch.setattr(ExactSearch, "use_native", use)
                r, _ = orig(dictionary, board, loadout, **kw)
                res.append([(x.word, tuple(x.path), x.score, x.rank_score, x.breakdown.get("nondeterministic"))
                            for x in r])
            monkeypatch.setattr(ExactSearch, "use_native", True)
            assert res[0] == res[1]
            seen.append(1)
        return orig(dictionary, board, loadout, **kw)

    monkeypatch.setattr(solver, "exact_find_best_words", both)
    before = native_search.STATS["native"]
    env = CWEnv(cands)
    for character, crown, seed in (("BonesTheDog", 6, 71), ("SamGambit", 2, 75)):
        rng = random.Random(seed)
        st = env.reset(character=character, crown=crown, seed=seed)
        for _ in range(12):
            if env.done or not st.cands:
                break
            by = collections.defaultdict(list)
            for k, c in enumerate(st.cands):
                by[c.action.kind].append(k)
            pick = by["submit"][0] if by["submit"] else (by["leave"][0] if by["leave"] else 0)
            if by["buy"] and rng.random() < 0.5:
                pick = by["buy"][0]
            _, done = env.step(st.cands[pick].action)
            if done:
                break
            st = env.current()
    assert seen and native_search.STATS["native"] > before
