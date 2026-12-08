"""Native exact search glue (spec ``native/spec/search.md``): one ``cws_native.search_run``
call replaces a deterministic ``ExactSearch.run`` + ``solver._distinct``.

Python keeps building the static tables (movement, matchers, masks) exactly as
``engine/_jit.py`` does; the extension runs the letter / node-set DFS, tiers, passes,
needs_check validation, shortlist, beam, scoring through the compiled plan
(``engine.native``), rank, stable sort and ``_distinct``, with the GIL released. A score
call the native frame does not finish goes back to ``plan.score_fast_value``.

``find`` returns the candidate list, or None (FALLBACK: run the Python search). The
result is bit-identical to Python (paths, words, order, tie-breaks, score value and
int vs inf type, nondeterministic flag). ``STATS`` counts outcomes per reason.

Everything the native search does not reproduce falls back: a deadline / cancel /
parallel search (the caller's gate), DLC searches, Michael's finale, Honeypot, Queenie
tokens in any matcher table, more than 5 movement / letter item classes, more than 64
tiles, a plan the native scorer does not compile, ``plan.rng``, an unknown rank callable,
``ExactSearch.use_native = False`` (tests), a replaced ExactSearch / engine.search
function (monkeypatched shadows) and ``CWS_NO_NATIVE_SEARCH=1``.
"""

from __future__ import annotations

import collections
import math
import os
import time
import types
from typing import Any

import numpy as np

from cursed_words_solver.engine import native
from cursed_words_solver.engine.item_data import ITEMS
from cursed_words_solver.engine.model import G_FRACTION, G_ITEM, G_NUMBER, NORMAL

DISABLED = os.environ.get("CWS_NO_NATIVE_SEARCH") == "1"
STATS: collections.Counter = collections.Counter()

_C = native._C if native.AVAILABLE else None
AVAILABLE = (not DISABLED) and _C is not None and hasattr(_C, "search_run")

RK_FLOAT, RK_NEG, RK_BULLSEYE, RK_INT, RK_RAW = 0, 1, 2, 3, 4
_BUDGETS = ("exhaustive_node_budget", "min_start_node_budget", "subset_path_budget", "max_exact_paths",
            "beam_fixed_width")
_I64 = (1 << 63) - 1


class _Fallback(Exception):
    pass


# ---------------------------------------------------------------------------- rank kinds

_RANK_CODES: list = []


def _rank_codes():
    """(quest_scoring module, NEG lambda code, BULLSEYE lambda code, bullseye_heap_rank)."""
    if not _RANK_CODES:
        from cursed_words_solver.rules import quest_scoring as QS

        neg = bull = None
        for c in QS.search_rank_function.__code__.co_consts:
            if isinstance(c, types.CodeType) and c.co_name == "<lambda>":
                if "bullseye_heap_rank" in c.co_names:
                    bull = c
                elif c.co_names == ("float",):
                    neg = c
        _RANK_CODES.append((QS, neg, bull, QS.bullseye_heap_rank))
    return _RANK_CODES[0]


def rank_spec(rank) -> tuple[int, float] | None:
    """(kind, target) of the ``rank`` argument of ``exact_find_best_words`` (a
    ``quest_scoring.search_rank_function`` result, or None), or None: unknown callable.
    Every rank use is ``rank_fn(to_int(score))``; None ranks the int itself."""
    if rank is None:
        return RK_INT, 0.0
    if rank is float:
        return RK_FLOAT, 0.0
    code = getattr(rank, "__code__", None)
    if code is None:
        return None
    QS, neg, bull, bhr = _rank_codes()
    g = getattr(rank, "__globals__", None)
    if g is not QS.__dict__ or "float" in g:
        return None
    if code is neg and neg is not None:
        return RK_NEG, 0.0
    if code is bull and bull is not None and QS.bullseye_heap_rank is bhr and rank.__closure__:
        t = rank.__closure__[0].cell_contents
        if type(t) is float and math.isfinite(t) and t > 0:
            return RK_BULLSEYE, t
    return None


# ---------------------------------------------------------------------------- tries

_TRIES: dict[int, tuple] = {}


def _native_trie(trie, cache: bool = True):
    cache = cache and len(trie.starts) >= 4096  # small tries (item names, accumulators): rebuilt
    if cache:
        hit = _TRIES.get(id(trie))
        if hit is not None and hit[0] is trie:
            return hit[1]
    for a in (trie.starts, trie.counts, trie.childs):
        if getattr(a, "itemsize", 4) != 4:
            raise _Fallback("trie_layout")
    h = _C.SearchTrie(bytes(trie.starts), bytes(trie.counts), bytes(trie.chars), bytes(trie.childs),
                      bytes(trie.is_word))
    if cache:
        if len(_TRIES) >= 4:
            _TRIES.clear()
        _TRIES[id(trie)] = (trie, h)
    return h


# ---------------------------------------------------------------------------- tables


def _matcher_table(search, inv, D: int):
    """``_jit._build_tables``' matcher arrays for ``inv`` (bytes, bytes, ngu), or None
    (multi-letter tokens)."""
    from cursed_words_solver.engine import _jit as J

    tiles = search.tiles
    T = len(tiles)
    ngu = bool(inv.number_go_up)
    m_wild = np.zeros(T * D * 2, dtype=np.uint8)
    m_mask = np.zeros(T * D * 2, dtype=np.int64)
    depth_inv = inv.flamingo_first is not None or inv.microscope
    for i, t in enumerate(tiles):
        sens = depth_inv or t.glyph in (G_NUMBER, G_FRACTION)
        for asc in ((False, True) if ngu else (True,)):
            base = None
            for d in range(D):
                if base is None or sens:
                    wild, codes, tokens = search._matcher(t, d, inv, asc if ngu else None)
                    if tokens:
                        return None
                    base = (wild, J._mask(codes))
                for a in ((1,) if asc else (0,)) if ngu else (0, 1):
                    m_wild[(i * D + d) * 2 + a] = base[0]
                    m_mask[(i * D + d) * 2 + a] = base[1]
    return m_wild.tobytes(), m_mask.tobytes(), ngu


def _jit_matcher(args):
    m_wild, m_mask, ngu = args[6], args[7], args[9]
    return m_wild.astype(np.uint8).tobytes(), m_mask.astype(np.int64).tobytes(), bool(ngu)


def build_tables(search) -> dict[str, Any]:
    """Static inputs of ``cws_native.search_run`` (raises ``_Fallback``)."""
    from cursed_words_solver.engine import search as S

    try:
        from cursed_words_solver.engine import _jit as J
    except Exception as e:  # numba missing: the table builder lives in _jit
        raise _Fallback(f"no_jit:{type(e).__name__}") from None
    tiles = search.tiles
    T = len(tiles)
    if T > 64:
        raise _Fallback("tiles>64")
    rel = S._MOVE_CLASSES | S._LETTER_CLASSES
    pickup = 0
    for t in search.grid.available:
        if t.glyph == G_ITEM and t.item in ITEMS and ITEMS[t.item].cls in rel:
            pickup |= 1 << t.idx
    tb = J.tables(search, search.base_inv)
    # No movement / letter item on the board: super_inv is built exactly like base_inv
    # (no extra classes, no extra colours), so its matchers are the base ones.
    ts = tb if not pickup else J.tables(search, search.super_inv)
    if tb is None or ts is None:
        raise _Fallback("tables")  # >5 classes, tokens (Queenie "qu")
    args_b, Tb, inv_bit = tb
    args_s = ts[0]
    D = int(args_b[8])
    if Tb != T or D != max(1, search.max_len) or int(args_s[8]) != D:
        raise _Fallback("tables_shape")
    all_allowed, portal, moon_off, moon_dat, prim_off, prim_dat = args_b[:6]
    NT = int(portal.shape[0])
    # valid_word inventory (spec C1): the move / letter classes of the path's item tiles,
    # always (not only when movement is dynamic).
    tile_cls = {t.idx: ITEMS[t.item].cls for t in tiles
                if t.glyph == G_ITEM and t.item in ITEMS and ITEMS[t.item].cls in rel}
    classes = sorted(set(tile_cls.values()))
    if len(classes) > 5:
        raise _Fallback("vw_classes")
    vbit = {c: 1 << k for k, c in enumerate(classes)}
    vw_bit = np.zeros(T, dtype=np.int64)
    for i, c in tile_cls.items():
        vw_bit[i] = vbit[c]
    base_m = _jit_matcher(args_b)
    super_m = base_m if ts is tb else _jit_matcher(args_s)
    vw_w, vw_m, vw_n = [base_m[0]], [base_m[1]], [base_m[2]]
    for m in range(1, 1 << len(classes)):
        cs = frozenset(c for c in classes if m & vbit[c])
        iv = search._inv_cache.get(cs)
        if iv is None:
            iv = S._Inventory(search.plan, cs)
            search._inv_cache[cs] = iv
        mt = _matcher_table(search, iv, D)
        if mt is None:
            raise _Fallback("tokens_vw")
        vw_w.append(mt[0])
        vw_m.append(mt[1])
        vw_n.append(mt[2])
    values = []
    for t in tiles:
        v = t.value
        if type(v) is not int or abs(v) > (1 << 55):
            raise _Fallback("tile_value")
        values.append(v)
    plan = search.plan
    chs = search.challenges
    bad = 0
    for t in tiles:
        if ("Chromaphobia" in chs and t.tile_type != NORMAL) or ("Chromaphilia" in chs and t.tile_type == NORMAL) or (
                "Cursophobia" in chs and plan.is_cursed(t)):
            bad |= 1 << t.idx
    up_active = "UpAndUp" in chs and search.up_and_up_center is not None
    up_center = int(search.up_and_up_center) if up_active else -1
    if up_active and not (-(1 << 62) < up_center < (1 << 62)):
        up_center = -1  # outside the grid either way: every path fails path_allowed
    return dict(
        T=T, D=D, min_len=int(search.min_len), max_len=int(search.max_len),
        all_allowed=np.asarray(all_allowed, dtype=np.int32).tobytes(), NT=NT,
        portal=np.asarray(portal, dtype=np.uint8).tobytes(),
        moon_off=np.asarray(moon_off, dtype=np.int64).tobytes(), moon_dat=np.asarray(moon_dat, dtype=np.int32).tobytes(),
        prim_off=np.asarray(prim_off, dtype=np.int64).tobytes(), prim_dat=np.asarray(prim_dat, dtype=np.int32).tobytes(),
        inv_bit=np.asarray(inv_bit, dtype=np.int64).tobytes(), vw_bit=vw_bit.tobytes(),
        base_wild=base_m[0], base_mask=base_m[1], base_ngu=base_m[2],
        super_wild=super_m[0], super_mask=super_m[1], super_ngu=super_m[2],
        vw_wild=vw_w, vw_mask=vw_m, vw_ngu=vw_n,
        is_num=np.asarray(args_b[10], dtype=np.uint8).tobytes(),
        num_val=np.asarray(args_b[11], dtype=np.float64).tobytes(),
        value=np.asarray(values, dtype=np.int64).tobytes(),
        pickup_mask=pickup, path_bad_mask=bad, up_active=bool(up_active), up_center=up_center,
        two_pass=search.super_inv.classes != search.base_inv.classes,
        ngu_super=bool(search.super_inv.number_go_up),
        word_scored="MichaelsBook" in plan.item_classes,
        two_wrongs="TwoWrongs" in chs,
    )


# ---------------------------------------------------------------------------- entry


def _patched(search) -> bool:
    """True when a function the native search reproduces is no longer the imported one:
    replaced on ExactSearch or engine.search (monkeypatch), or shadowed on the instance."""
    from cursed_words_solver.engine import search as S

    cls_fns, mod_fns = S._NATIVE_ORIGINALS
    d = vars(S.ExactSearch)
    for k, v in cls_fns:
        if d.get(k) is not v:
            return True
    g = vars(S)
    for k, v in mod_fns:
        if g.get(k) is not v:
            return True
    inst = getattr(search, "__dict__", None)
    return bool(inst) and any(k in inst for k, _ in cls_fns)


def gate(search) -> str | None:
    """Why this search cannot run natively (None: it can, as far as the search goes)."""
    from cursed_words_solver.engine.search import ExactSearch

    if not AVAILABLE:
        return "unavailable"
    if not getattr(search, "use_native", True):
        return "off"
    if not native.enabled():
        return "scorer_off"
    if type(search) is not ExactSearch:
        return "subclass"
    if _patched(search):
        return "patched"
    if search.dlc_mode:
        return "dlc"
    if search.finale:
        return "finale"
    if search.honeypot:
        return "honeypot"
    if search.plan.rng is not None:
        return "rng"
    return None


def find(search, rank, required_indices=frozenset(), limit: int | None = None, *, distinct: bool = True,
         raw: bool = False):
    """``_distinct(search.run(top_n=0, rank=lambda s: rank_fn(P.to_int(s))), required_indices)[:limit]``
    computed natively, or None (FALLBACK). ``rank``: the ``exact_find_best_words`` rank
    argument. ``distinct=False, raw=True, rank=None`` instead reproduces ``search.run(top_n=0)``."""
    from cursed_words_solver.engine.search import Candidate

    t0 = time.perf_counter()
    reason = gate(search)
    if reason is not None:
        STATS[reason] += 1
        return None
    spec = (RK_RAW, 0.0) if raw and rank is None else rank_spec(rank)
    if spec is None:
        STATS["rank"] += 1
        return None
    req = 0
    for i in required_indices or ():
        if type(i) is not int:
            STATS["required"] += 1
            return None
        if not (0 <= i < len(search.tiles)):
            # _distinct keeps nothing: no path holds that index
            STATS["native_empty"] += 1
            return [] if distinct else None
        req |= 1 << i
    plan = search.plan
    try:
        params = {k: getattr(search, k) for k in _BUDGETS}
        for k, v in params.items():
            if type(v) is not int or not (0 <= v <= _I64):
                raise _Fallback("budget")
        if search.max_len < 1:
            if not search._available_allowed:
                STATS["native_empty"] += 1
                return []
            raise _Fallback("max_len")
        nat = native.handle(plan)
        if not nat:
            raise _Fallback(f"scorer:{nat.reason}")
        oi = nat.h.find_order(plan)
        if oi < 0:
            if native._compile_order(nat, plan):
                oi = nat.h.find_order(plan)
            if oi < 0:
                raise _Fallback("order")
        tables = build_tables(search)
        tables.update(params)
        tables.update(rank_kind=spec[0], rank_target=float(spec[1]), distinct=bool(distinct), required_mask=req,
                      limit=int(limit or 0) if distinct else 0)
        trie = _native_trie(search.trie)
        acc = _native_trie(search.acc_trie, cache=False) if search.acc_trie is not None else None
        status, why, cands, stats = _C.search_run(trie, acc, tables, nat.h, oi, list(nat.queries),
                                                  plan.score_fast_value)
    except _Fallback as e:
        STATS[str(e)] += 1
        return None
    except (ValueError, TypeError, OverflowError) as e:  # a table the extension rejected
        STATS[f"error:{type(e).__name__}"] += 1
        return None
    if status != 0:
        STATS[f"abort:{why}"] += 1
        return None
    STATS["native"] += 1
    st = search.stats
    st.nodes += stats["nodes"]
    st.paths = stats["paths"]
    st.valid_paths = len(cands)
    st.timed_out = not stats["exhaustive"]
    st.enum_sec = time.perf_counter() - t0
    st.score_sec = 0.0
    st.extra["exhaustive"] = bool(stats["exhaustive"]) and not stats["beam"]
    st.extra["native_search"] = True
    st.extra["native_python_scored"] = stats["python_scored"]
    return [Candidate(p, w, s, nd) for p, w, s, nd in cands]
