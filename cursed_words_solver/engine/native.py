"""Native (C++) exact scorer glue: compiles an ``EnginePlan`` for ``cws_native``.

Python stays the reference and the fallback.  ``EnginePlan.score_fast_value`` asks this
module for ``(score, nondeterministic)``; ``None`` means "use ``calc._score_fast``".
That happens when:

* the extension is missing, ``CWS_NO_NATIVE=1`` or ``CWS_NO_FASTCALC=1`` is set, or
  ``EnginePlan.score`` is not ``calc._score_fast`` (reference mode, a patched scorer);
* the plan does not compile (``compile_reason(plan)``): ``dlc_ref``, a hooked class (a
  container part or Snapshot target included) without a registered native hook, a patched
  hook registry entry, a value of an unexpected type or out of int64 range, ... (spec
  scoring_frame.md 7);
* the call does not finish natively: a status code from the extension (``STATS``).

Loading never breaks the engine: a missing, foreign or stale-ABI ``cws_native`` only sets
``LOAD_ERROR`` and keeps everything on Python, unless ``CWS_REQUIRE_NATIVE=1`` (tests, CI),
which turns any load problem into an ImportError.  In a source checkout the module's
``SOURCE_HASH`` is compared with ``native/src``: a mismatch sets ``STALE`` and warns (and
fails under ``CWS_REQUIRE_NATIVE=1``).  ``CWS_NATIVE_CHECK=1`` turns on the extension's
state check mode (``set_state_check``: a hook writing a non-stateful item's state raises).

The compiled plan lives in ``plan._fastcalc.native`` (``calc._PlanCache``), so
``invalidate_score_cache`` drops it and it is never pickled or copied.
"""

from __future__ import annotations

import collections
import hashlib
import os
import warnings
from pathlib import Path
from typing import Any

from cursed_words_solver.engine import calc as _calc
from cursed_words_solver.engine import packet as P
from cursed_words_solver.engine import dlc_rules as _dlc_rules
from cursed_words_solver.engine.dlc_rules import CONTAINERS as _CONTAINERS
from cursed_words_solver.engine.item_data import ITEMS
from cursed_words_solver.engine.items import SUBMISSION_HOOKS, TILE_HOOKS, WORD_HOOKS
from cursed_words_solver.engine.model import (
    BLUE,
    CACTUS,
    CONSONANTS,
    G_ARROW,
    G_BLANK,
    G_CARD,
    G_CHESS,
    G_CURRENCY,
    G_FRACTION,
    G_ITEM,
    G_LETTER,
    G_NONE,
    G_NUMBER,
    GLITCH,
    GOLD,
    GREEN,
    LETTER_VALUES,
    LETTERS,
    NORMAL,
    PINK,
    PURPLE,
    RED,
    SHINY,
    VOID,
    VOWELS,
    WHITE,
    make_item,
)

DISABLED = os.environ.get("CWS_NO_NATIVE") == "1" or os.environ.get("CWS_NO_FASTCALC") == "1"
# Fail loudly instead of falling back when the extension is missing / unusable (tests, CI).
REQUIRE = os.environ.get("CWS_REQUIRE_NATIVE") == "1" and not DISABLED
ABI_VERSION = 4
LOAD_ERROR: str | None = None  # why the extension is not used (None: loaded and usable)

_C: Any = None
if not DISABLED:
    try:  # pragma: no cover - depends on the build
        import cws_native as _C
    except Exception as e:  # ImportError, or a C++ exception at module init (duplicate hook class)
        _C = None
        LOAD_ERROR = f"import: {type(e).__name__}: {e}"

# Generic integer state slots (native/src/plan.h CWS_STATE_SLOTS, same order).
STATE_SLOTS = (
    "count", "bonus", "distance", "used", "freezes", "glitch_used", "red_count", "blue_used",
    "target_number", "dice_number", "selected_piece", "chosen_curse", "mushy", "broken",
    "spare0", "spare1",
)
_SLOT = {k: i for i, k in enumerate(STATE_SLOTS)}

TILE_TYPES = {NORMAL: 0, RED: 1, BLUE: 2, PURPLE: 3, GOLD: 4, SHINY: 5, VOID: 6, WHITE: 7, PINK: 8,
              GREEN: 9, CACTUS: 10, GLITCH: 11}
TT_UNKNOWN = 255
GLYPHS = {G_BLANK: 0, G_LETTER: 1, G_NUMBER: 2, G_FRACTION: 3, G_CHESS: 4, G_CARD: 5, G_CURRENCY: 6,
          G_ARROW: 7, G_ITEM: 8, G_NONE: 9}
_SUITS0 = {"none": 0, "clubs": 1, "diamonds": 2, "hearts": 3, "spades": 4, "joker": 5}
_PIECES0 = {"none": 0, "pawn": 1, "knight": 2, "bishop": 3, "rook": 4, "queen": 5, "king": 6}
_CURSE_BITS = {"Card": 1, "Chess": 2, "Currency": 4, "Arrow": 8, "Number": 16, "Blank": 32,
               "ScatteredItem": 64, "Wobbly": 128}
_SF_ATOG = frozenset("abcdefg")
_SF_VTOZ = frozenset("vwxyz")
_SF_JQK = frozenset("jqk")

# Classes a path scattered item can use to change variable letters (dlc_rules.variable_letter
# `has(...)` tests, COLOUR_CLASSES, CONTAINERS): wobbly is then path-dependent (spec C12),
# compiled into per-class wobbly tables (_vl_keys) or, where that is not exact, SC_VL.
VL_RELEVANT = frozenset({
    "EvilMonkey", "Bagel", "RedEnvelope", "CreepyCrawly", "MolluscShell", "MoonCake", "ShoshinshaMark",
    "CremeCaramel", "SpicyPepper", "Automobile", "SluggishZombie", "Jellyfish", "CardShark", "Chameleon",
    "Queen", "Flamingo", "Coral", "TestTube", "Syringe", "Microscope", "NumbersBunchOfGrapes",
    "RandomAccessMemory", "Snapshot", "Frankenstein", "IceCube",
})
assert set(_dlc_rules.COLOUR_CLASSES) | set(_CONTAINERS) <= VL_RELEVANT
# Item.ApplyItemToScore replacements / redirects (calc._apply).
_SPECIAL = frozenset({"Scissors", "LiterarySaga", "Snapshot"})
# Containers calc._score_fast expands (each nested part once, F11) / redirects (Snapshot ->
# nested[0]).  native/src/plan.h ItemKind.
_EXPANDED = ("RandomAccessMemory", "Frankenstein")
IK_NORMAL, IK_CONTAINER, IK_REDIRECT = 0, 1, 2

INT64_MAX = P.INT64_MAX
INT64_MIN = P.INT64_MIN

# Registry snapshot taken at import (calc is fully loaded: every hook is registered). A plan
# whose classes' current registry entries differ (a test monkeypatch) stays on Python.
_EXPECTED = {c: (TILE_HOOKS.get(c), WORD_HOOKS.get(c), SUBMISSION_HOOKS.get(c))
             for c in set(TILE_HOOKS) | set(WORD_HOOKS) | set(SUBMISSION_HOOKS)}


# State keys no non-DLC scorer reads (dlc_ref plans never compile): raw export fields
# (dlc_rules.item_field) and the foil flag (dlc_items).  Any other state key of a hooked
# class must be a STATE_SLOTS int or be consumed by its encoder (rec.handled), else the
# plan stays on Python.
IGNORED_STATE_KEYS = frozenset({"_fields", "_foil"})


def _source_hash(src: Path) -> str | None:
    """native/cmake/src_hash.cmake's digest of ``src`` (None if there are no sources)."""
    files = sorted(f.name for f in src.iterdir() if f.is_file() and f.suffix in (".cpp", ".h"))
    if not files:
        return None
    acc = "".join(f"{n}:{hashlib.sha256((src / n).read_bytes()).hexdigest()}\n" for n in files)
    return hashlib.sha256(acc.encode()).hexdigest()


SRC_DIR = Path(__file__).resolve().parents[2] / "native" / "src"


def _load() -> tuple[str | None, bool]:
    """(load error or None, stale): the loaded module's ABI, layout and source digest."""
    if _C is None:
        return LOAD_ERROR or "unavailable", False
    try:
        abi = getattr(_C, "ABI_VERSION", None)
        if abi != ABI_VERSION:
            return f"abi: module {abi!r}, expected {ABI_VERSION}", False
        if tuple(_C.state_slots()) != STATE_SLOTS:
            return "layout: state slots differ", False
        stale = False
        if SRC_DIR.is_dir():
            want = _source_hash(SRC_DIR)
            stale = want is not None and want != getattr(_C, "SOURCE_HASH", None)
        return None, stale
    except Exception as e:  # a foreign module / partial build
        return f"layout: {type(e).__name__}: {e}", False


STALE = False
if DISABLED:
    LOAD_ERROR = "disabled (CWS_NO_NATIVE=1 or CWS_NO_FASTCALC=1)"
else:
    LOAD_ERROR, STALE = _load()
    if STALE:
        msg = (f"cws_native ({getattr(_C, '__file__', '?')}) was built from other sources than {SRC_DIR}; "
               "rebuild it (native/build.ps1)")
        if REQUIRE:
            raise ImportError(msg + " [CWS_REQUIRE_NATIVE=1]")
        warnings.warn(msg, RuntimeWarning, stacklevel=2)
    if REQUIRE and LOAD_ERROR is not None:
        raise ImportError(f"cws_native required (CWS_REQUIRE_NATIVE=1) but not usable: {LOAD_ERROR}")

AVAILABLE = (not DISABLED) and LOAD_ERROR is None
NATIVE_IDS: dict[str, int] = dict(_C.hook_classes()) if AVAILABLE else {}
STATUS_NAMES: list[str] = list(_C.status_names()) if AVAILABLE else []
_ORDER_MISS = 1
_STATE_WRITE = STATUS_NAMES.index("state_write") if AVAILABLE else -1
_TILE_FIELDS: list[str] = list(_C.tile_fields()) if AVAILABLE else []
_ITEM_FIELDS: list[str] = list(_C.item_fields()) if AVAILABLE else []
_PREV_FIELDS: list[str] = list(_C.prev_fields()) if AVAILABLE else []

# Per-call fallback reasons (status name -> count) and compile results (reason -> plans).
STATS: collections.Counter = collections.Counter()
COMPILE_STATS: collections.Counter = collections.Counter()

from cursed_words_solver.engine import native_items as _native_items  # noqa: E402


class Unsupported(Exception):
    """The plan (or a scattered tile) cannot be scored natively; the reason is the message."""


def has_python_hook(cls: str) -> bool:
    return cls in TILE_HOOKS or cls in WORD_HOOKS or cls in SUBMISSION_HOOKS or cls in _SPECIAL


def python_kinds(cls: str) -> str | None:
    """The native hook kinds a registration of ``cls`` must have (``cws_native.hook_kinds``
    letters: T tile, W word, S submission, A whole apply), or None: must not be registered."""
    if cls == "Scissors":
        return "A"  # calc._apply / scissors_steps replace the whole ApplyItemToScore
    if cls in _SPECIAL:
        return None  # LiterarySaga / Snapshot redirect or contain other items: Python only
    k = ("T" if cls in TILE_HOOKS else "") + ("W" if cls in WORD_HOOKS else "") + ("S" if cls in SUBMISSION_HOOKS else "")
    return k or None


def _kind_mismatches() -> dict[str, str]:
    """Registered native classes whose hook kinds differ from the Python registries
    (a dropped word / submission hook, a class without a Python hook): never compiled."""
    out = {}
    for cls, got in dict(_C.hook_kinds()).items():
        want = python_kinds(cls)
        if want != got:
            out[cls] = f"native {got!r}, python {want!r}"
    return out


# Registry snapshot check (import time: calc has registered every hook).
KIND_MISMATCH: dict[str, str] = _kind_mismatches() if AVAILABLE else {}
if KIND_MISMATCH and REQUIRE:
    raise ImportError(f"cws_native hook kinds differ from items.py registries: {KIND_MISMATCH}")


def set_state_check(on: bool) -> None:
    """Extension check mode: a call whose hooks changed a non-stateful item's state raises."""
    if AVAILABLE:
        _C.set_state_check(bool(on))


set_state_check(os.environ.get("CWS_NATIVE_CHECK") == "1")


def _hooks_intact(cls: str) -> bool:
    cur = (TILE_HOOKS.get(cls), WORD_HOOKS.get(cls), SUBMISSION_HOOKS.get(cls))
    return _EXPECTED.get(cls, (None, None, None)) == cur


def _i64(v: Any, what: str) -> int:
    if type(v) is bool:
        return int(v)
    if type(v) is not int:
        raise Unsupported(f"type:{what}")
    if not (INT64_MIN <= v <= INT64_MAX):
        raise Unsupported(f"range:{what}")
    return v


class _Failed:
    """Falsy compile result remembering why (cached in ``_PlanCache.native``)."""

    __slots__ = ("reason",)

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __bool__(self) -> bool:
        return False


class NativeHandle:
    __slots__ = ("h", "queries", "recmap", "recs", "insts", "hooked", "orders_full")

    def __init__(self, h, queries, recmap, recs, insts):
        self.h = h
        self.queries = queries  # word query strings (bit k)
        self.recmap = recmap  # id(ItemInst) -> record index
        self.recs = recs  # record field dicts (hook id read by the order compiler)
        self.insts = insts  # keeps the keyed instances alive
        self.orders_full = False


class EncodeCtx:
    """Plan-wide interning and pools shared by the item encoders."""

    def __init__(self, plan, pc) -> None:
        self.plan = plan
        self.pc = pc
        self._srep: dict[str, int] = {}
        self._piece = dict(_PIECES0)
        self._suit = dict(_SUITS0)
        self._rarity: dict[str, int] = {}
        self.queries: list[str] = []
        self.extras: list[int] = []
        self.dyn: list[int] = []
        self.parts: list[int] = []  # IK_CONTAINER part records

    def srep_id(self, s: str) -> int:
        return self._srep.setdefault(s, len(self._srep))

    def piece_id(self, s: str) -> int:
        return self._piece.setdefault(s, len(self._piece))

    def suit_id(self, s: str) -> int:
        return self._suit.setdefault(s, len(self._suit))

    def rarity_id(self, s: str) -> int:
        return self._rarity.setdefault(s, len(self._rarity))

    @staticmethod
    def colour(s: Any) -> int:
        return TILE_TYPES.get(s, TT_UNKNOWN) if isinstance(s, str) else TT_UNKNOWN

    def word_query(self, s: str) -> int:
        """Bit k of the per-call word bits: ``s in ctx.words`` (MichaelsBook)."""
        if s in self.queries:
            return self.queries.index(s)
        if len(self.queries) >= 64:
            raise Unsupported("word_queries")
        self.queries.append(s)
        return len(self.queries) - 1


class RecBuilder:
    def __init__(self, ectx: EncodeCtx, f: dict[str, int]) -> None:
        self.ectx = ectx
        self.f = f
        self._handled: set[str] = set()

    def set_state(self, slot: str, v: int) -> None:
        k = _SLOT[slot]
        self.f[f"st{k}"] = _i64(v, f"state:{slot}")
        self.f["st_has"] |= 1 << k

    def clear_state(self, slot: str) -> None:
        k = _SLOT[slot]
        self.f[f"st{k}"] = 0
        self.f["st_has"] &= ~(1 << k)

    def handled(self, key: str) -> None:
        self._handled.add(key)

    def extras(self, vals: list[int]) -> None:
        pool = self.ectx.extras
        self.f["extra_off"] = len(pool)
        self.f["extra_len"] = len(vals)
        pool.extend(_i64(v, "extras") for v in vals)

    def dyn(self, vals: list[int]) -> None:
        if not self.f["stateful"]:
            # dyn is mutable per-call state: only calc._STATEFUL classes get a per-call copy.
            raise Unsupported("dyn_nonstateful")
        pool = self.ectx.dyn
        self.f["dyn_off"] = len(pool)
        self.f["dyn_len"] = len(vals)
        pool.extend(_i64(v, "dyn") for v in vals)


def _encode_item(ectx: EncodeCtx, inst, *, scattered: bool = False) -> dict[str, int]:
    cls = inst.cls
    f = dict.fromkeys(_ITEM_FIELDS, 0)
    if cls == "Snapshot":
        f["hook"] = -1  # applied through its target record (_container: IK_REDIRECT)
    elif has_python_hook(cls):
        if cls not in NATIVE_IDS:
            raise Unsupported(f"unported:{cls}")
        if cls in KIND_MISMATCH:
            raise Unsupported(f"kinds:{cls}")
        if not _hooks_intact(cls):
            raise Unsupported(f"patched:{cls}")
        f["hook"] = NATIVE_IDS[cls]
    else:
        f["hook"] = -1
    if len(inst.levels) > 4 or len(inst.variables) > 4:
        raise Unsupported(f"components:{cls}")
    f["nlev"] = len(inst.levels)
    for i, v in enumerate(inst.levels):
        f[f"lev{i}"] = _i64(v, f"level:{cls}")
        if not (-(1 << 31) <= v < (1 << 31)):
            raise Unsupported(f"range:level:{cls}")
    f["nvar"] = len(inst.variables)
    for i, v in enumerate(inst.variables):
        f[f"var{i}"] = _i64(v, f"var:{cls}")
    cols = list(inst.colours or ())
    f["ncol"] = min(len(cols), 4)
    for i, c in enumerate(cols[:4]):
        f[f"col{i}"] = ectx.colour(c)
    info = inst.info
    if info is not None:
        f["has_info"] = 1
        f["cost"] = _i64(info.cost, "cost")
        f["animal"] = int(bool(info.animal))
        f["rarity"] = ectx.rarity_id(info.rarity)
        f["ncomp"] = len(info.components)
        f["is_sticker"] = int(len(info.components) == 1)
    else:
        f["rarity"] = ectx.rarity_id("common")
    f["is_scattered"] = int(bool(inst.is_scattered))
    f["scatter_idx"] = _i64(inst.scatter_idx, "scatter_idx")
    f["stateful"] = int(cls in _calc._STATEFUL or bool(inst.nested))
    rec = RecBuilder(ectx, f)
    unresolved = []
    for k, slot in enumerate(STATE_SLOTS):
        if slot not in inst.state:
            continue
        v = inst.state[slot]
        if v is None:
            continue
        if type(v) is int or type(v) is bool:
            if INT64_MIN <= v <= INT64_MAX:
                f[f"st{k}"] = int(v)
                f["st_has"] |= 1 << k
                continue
        unresolved.append(slot)
    enc = _native_items.ENCODERS.get(cls)
    if enc is not None:
        enc(ectx, inst, rec)
    if f["hook"] >= 0:
        left = [s for s in unresolved if s not in rec._handled]
        left += [k for k, v in inst.state.items()
                 if v is not None and k not in _SLOT and k not in IGNORED_STATE_KEYS and k not in rec._handled]
        if left:
            raise Unsupported(f"state:{cls}.{left[0]}")
    return f


def _letter_find(s: str) -> int:
    return LETTERS.index(s) if s in LETTERS else -1  # substring test: "" -> 0 (spec R6)


def _srep_flags(s: str) -> int:
    return ((1 if s in VOWELS else 0) | (2 if s in CONSONANTS else 0) | (4 if s in _SF_ATOG else 0)
            | (8 if s in _SF_VTOZ else 0) | (16 if s == "q" else 0) | (32 if s in _SF_JQK else 0)
            | (64 if s in LETTERS else 0))


def _encode_prev(ectx: EncodeCtx, prev) -> list[int]:
    """One ``plan.prev_words`` row (``state.HistWord``) in ``cws_native.prev_fields()`` order."""
    d = dict.fromkeys(_PREV_FIELDS, 0)
    sc = prev.score
    if type(sc) is int and INT64_MIN <= sc <= INT64_MAX:
        d["score"] = sc
        d["score_ok"] = 1
    d["skipped"] = int(bool(prev.skipped))
    fs = prev.first_srep
    if not isinstance(fs, str):
        raise Unsupported("prev:first_srep")
    d["first_srep_id"] = ectx.srep_id(fs)
    d["first_is_letter"] = int(bool(prev.first_is_letter))
    d["first_letter_find"] = _letter_find(fs)
    d["first_srep_flags"] = _srep_flags(fs)
    d["red_count"] = _i64(prev.red_count, "prev:red_count")
    d["green_count"] = _i64(prev.green_count, "prev:green_count")
    types = tuple(prev.tile_types)
    d["n_types"] = len(types)
    for tt in types:
        k = TILE_TYPES.get(tt) if isinstance(tt, str) else None
        d["tc_unknown" if k is None else f"tc{k}"] += 1
    return [d[name] for name in _PREV_FIELDS]


def _plan_unsupported(plan) -> str | None:
    if plan.dlc_ref:
        return "dlc_ref"
    items = [plan.character_item, *plan.stickers, *plan.stamps]
    for it in items:
        if it is not None and it.cls != "Snapshot" and has_python_hook(it.cls):
            if it.cls not in NATIVE_IDS:
                return f"unported:{it.cls}"
            if it.cls in KIND_MISMATCH:
                return f"kinds:{it.cls}"
            if not _hooks_intact(it.cls):
                return f"patched:{it.cls}"
    if _dup_stateful([plan.character_item, *plan.stickers, *plan.stamps]):
        return "dup_stateful"
    return None


def _dup_stateful(slots) -> bool:
    """One stateful (or nested) ItemInst in two slots: Python clones it once per slot
    (calc._orders clone_st / clone_sp), so two independent states; one record here."""
    seen = set()
    for it in slots:
        if it is None or not _calc._needs_clone(it):
            continue
        if id(it) in seen:
            return True
        seen.add(id(it))
    return False


# Classes whose variable_letter clause depends on the tile's position in the path / the live
# selection (dlc_rules.variable_letter EvilMonkey / Bagel / MolluscShell): no per-class table.
_VL_POSITIONAL = frozenset({"EvilMonkey", "Bagel", "MolluscShell"})


def _vl_relevant_inst(inst) -> bool:
    """Can this scattered instance change ``variable_letter`` (its class, or a nested part's)?"""
    return inst.cls in VL_RELEVANT or bool(inst.nested)


def _vl_keys(plan, pc, gt) -> tuple[dict[int, int], list[list[int]], set[int]]:
    """Path-dependent wobbly (``calc._score_fast`` F2) as per-class tables.

    With a known item on the path, ``_score_fast`` takes ``sels[i].wobbly`` from the memo
    ``pc.vlx[(tile, frozenset(path classes))]``, filled with
    ``plan.variable_letter(cur, tiles, tiles, True)`` by the first path with that class set.
    ``dlc_rules.variable_letter`` is an OR of per-instance clauses (each ``has(X)`` test
    reads only X's presence and X's own colours; the inventory part is ``recs.vl``), as long
    as no clause depends on path positions (EvilMonkey / Bagel / Mollusc Shell, or a
    position-dependent plan). So the memo value is ``vl | OR`` over the path's scattered
    instances of ``variable_letter(t, [x], [x], True)`` -- exactly, and independent of
    which path filled it, when every board tile of one class ``ITEMS[slug].cls`` (the memo
    key) yields the same vector. Returns (tile idx -> key index, rows per key over the grid,
    tiles that stay on Python: ``SC_VL``)."""
    items = [t for t in gt if t.glyph == G_ITEM and t.item]
    vlk: dict[int, int] = {}
    rows: list[list[int]] = []
    bad: set[int] = set()
    if not items:
        return vlk, rows, bad
    base = [int(bool(pc.recs[k].vl)) for k in range(len(gt))]
    if plan.__dict__.get("_vl_pathdep", True):
        # position-dependent wobbly: any known path item makes the memo history-dependent
        return vlk, rows, {t.idx for t in items}
    vec: dict[int, list[int]] = {}
    for x in items:
        inst = plan.scattered_inst(x)
        if not _vl_relevant_inst(inst):
            vec[x.idx] = base  # adds no clause
            continue
        if inst.cls in _VL_POSITIONAL or any(p.cls in _VL_POSITIONAL for p in inst.nested):
            bad.add(x.idx)
            continue
        vec[x.idx] = [int(bool(plan.variable_letter(t, [x], [x], True))) for t in gt]
    groups: dict[str, list] = {}
    for x in items:
        if x.item in ITEMS:
            groups.setdefault(ITEMS[x.item].cls, []).append(x)
        elif x.idx not in bad and vec[x.idx] != base:
            bad.add(x.idx)  # not in the memo key: the memo would ignore it
    for _cls, xs in groups.items():
        if any(x.idx in bad for x in xs) or any(vec[x.idx] != vec[xs[0].idx] for x in xs):
            bad.update(x.idx for x in xs)
            continue
        v = vec[xs[0].idx]
        if v == base:
            continue
        if len(rows) >= 64:
            bad.update(x.idx for x in xs)
            continue
        for x in xs:
            vlk[x.idx] = len(rows)
        rows.append(v)
    return vlk, rows, bad


def _scat_code(ectx: EncodeCtx, plan, pc, t, recs: list, recmap: dict, insts: list) -> int:
    _calc._scattered(plan, pc, t)
    tmpl = pc.scat[t.idx]
    cls = tmpl.cls
    if cls == "LiterarySaga":
        return -3
    if not has_python_hook(cls) and cls not in _EXPANDED:
        return -2
    mark = (len(recs), len(insts), len(ectx.parts))
    try:
        k = _new_rec(ectx, tmpl, recs, insts)
    except Unsupported:
        del recs[mark[0]:], insts[mark[1]:], ectx.parts[mark[2]:]
        return -3
    recmap[id(tmpl)] = k
    return k


def _new_rec(ectx: EncodeCtx, inst, recs: list, insts: list) -> int:
    """A record of its own for ``inst`` (and, for a container, its parts / target)."""
    f = _encode_item(ectx, inst)
    k = len(recs)
    recs.append(f)
    insts.append(inst)
    _container(ectx, inst, f, recs, insts)
    return k


def _part_rec(ectx: EncodeCtx, part, recs: list, insts: list) -> int | None:
    """The record ``calc._apply_dyn(part)`` applies (None: it adds no step).  Every part is
    cloned with its container in Python, so it gets a record of its own, never shared with
    a slot item (identity tests such as ``s is not inst`` stay false)."""
    cls = part.cls
    if cls == "Snapshot":
        if not part.nested:
            return None
        tgt = part.nested[0]  # _apply_dyn: hooks of nested[0], looked up by its class
        if not (tgt.cls in TILE_HOOKS or tgt.cls in WORD_HOOKS or tgt.cls in SUBMISSION_HOOKS):
            return None  # Snapshot(Scissors / Snapshot / container / hookless): no step
        return _new_rec(ectx, tgt, recs, insts)
    if cls == "LiterarySaga":
        raise Unsupported("literary_saga")  # DLC (literary_saga_steps): dlc_ref plans only
    if cls == "Scissors" or cls in TILE_HOOKS or cls in WORD_HOOKS or cls in SUBMISSION_HOOKS:
        return _new_rec(ectx, part, recs, insts)
    return None  # no hooks (a nested container included: never expanded again, spec C8)


def _container(ectx: EncodeCtx, inst, f: dict[str, int], recs: list, insts: list) -> None:
    """calc._score_fast F11 / _apply_dyn for a container record ``f`` of ``inst``.

    RandomAccessMemory / Frankenstein (IK_CONTAINER): each nested part once, in order, the
    entry's repeats ignored (``_orders`` reps -1); Snapshot (IK_REDIRECT): ``nested[0]`` is
    applied ``reps`` times, or nothing."""
    cls = inst.cls
    if cls in _EXPANDED:
        parts = []
        for part in inst.nested:
            r = _part_rec(ectx, part, recs, insts)
            if r is not None:
                parts.append(r)
        f["kind"] = IK_CONTAINER
        f["parts_off"] = len(ectx.parts)
        f["parts_len"] = len(parts)
        ectx.parts.extend(parts)
    elif cls == "Snapshot":
        f["kind"] = IK_REDIRECT
        f["target"] = -1
        if inst.nested:
            r = _part_rec(ectx, inst, recs, insts)
            if r is not None:
                f["target"] = r


def _frankenstein_extras(ectx: EncodeCtx, recs: list, insts: list, slot_recs: set[int]) -> None:
    """Arrivals / Departures ``inst in ctx.stickers[k].nested`` (items.py:488, 498): the slot
    Frankenstein records whose nested list contains the record's instance (identity or
    dataclass ==).  Static: only an equal-slug part can compare equal, and neither class is
    stateful.  Read by hooks_b5.cpp in_frankenstein_at."""
    franks = [k for k in sorted(slot_recs) if insts[k].cls == "Frankenstein" and insts[k].nested]
    if not franks:
        return
    for k, it in enumerate(insts):
        if it.cls in ("Arrivals", "Departures") and recs[k]["hook"] >= 0:
            if recs[k]["extra_len"]:
                raise Unsupported(f"extras:{it.cls}")
            hits = [fk for fk in franks if it in insts[fk].nested]
            if hits:
                recs[k]["extra_off"] = len(ectx.extras)
                recs[k]["extra_len"] = len(hits)
                ectx.extras.extend(hits)


def _compile(plan, pc):
    reason = _plan_unsupported(plan)
    if reason is not None:
        return _Failed(reason)
    try:
        return _build(plan, pc)
    except Unsupported as e:
        return _Failed(str(e))
    except Exception as e:  # cws_native.Plan rejected the encoding, or a malformed board item
        # (e.g. a scattered tile off the path that _score_fast never builds): stay on Python.
        return _Failed(f"encode_error:{type(e).__name__}:{e}")


def _build(plan, pc) -> NativeHandle:
    grid = plan.grid
    gt = grid.tiles
    ectx = EncodeCtx(plan, pc)
    recs: list[dict[str, int]] = []
    recmap: dict[int, int] = {}
    insts: list = []
    # Slot items (hookless ones too: hooks may read other items), each container followed
    # by its part / target records.
    for it in [plan.character_item, *plan.stickers, *plan.stamps]:
        if it is not None and id(it) not in recmap:
            recmap[id(it)] = _new_rec(ectx, it, recs, insts)
    slot_recs = set(recmap.values())
    # plan.unpacked: ctx.unpacked holds the ORIGINAL instances (calc.py:1509-1510), never
    # the per-call clones.  A stateful item gets its own record (never applied, so its
    # per-call state stays the compiled initial values, and `is` against the slot clone is
    # false); a non-stateful one is the same object in Python, so it shares the record.
    unpacked = []
    unpacked_recs: dict[int, int] = {}
    # (No non-DLC hook reads ctx.unpacked; containers and their parts are plain records here.)
    for it in plan.unpacked:
        if _calc._needs_clone(it):
            r = unpacked_recs.get(id(it))
            if r is None:
                r = unpacked_recs[id(it)] = len(recs)
                insts.append(it)
                recs.append(_encode_item(ectx, it))
        else:
            r = recmap.get(id(it))
            if r is None:
                r = recmap[id(it)] = len(recs)
                insts.append(it)
                recs.append(_encode_item(ectx, it))
        unpacked.append(r)
    # Tiles
    sreps = [t.srep for t in gt]
    rank = {s: k for k, s in enumerate(sorted(set(sreps)))}
    gsrep: dict[tuple, int] = {}
    full_moon = plan.full_moon
    fm_pool: list[int] = []
    avail_by_g: dict[tuple, list[int]] = {}
    if full_moon:
        for t in grid.available:
            avail_by_g.setdefault(t.moon_key, []).append(t.idx)
    kokeshi = plan.kokeshi
    vl_key, vl_rows, vl_bad = _vl_keys(plan, pc, gt)
    flat: list[int] = []
    nf = len(_TILE_FIELDS)
    for k, t in enumerate(gt):
        if t.idx != k:
            raise Unsupported("tile_idx")
        rec = pc.recs[k]
        s = sreps[k]
        g = GLYPHS.get(t.glyph)
        tt = TILE_TYPES.get(t.tile_type)
        if g is None:
            raise Unsupported("glyph")
        if tt is None:
            raise Unsupported("tile_type")
        d = dict.fromkeys(_TILE_FIELDS, 0)
        d["value"] = _i64(rec.value, "value")
        d["tile_type"] = tt
        d["glyph"] = g
        d["suit"] = ectx.suit_id(t.suit)
        d["piece"] = ectx.piece_id(t.piece)
        d["white"] = int(bool(t.white))
        if t.number is not None:
            d["number"] = _i64(t.number, "number")
            d["has_number"] = 1
        if t.fraction is not None:
            a, b = t.fraction
            d["frac_a"] = _i64(a, "fraction")
            d["frac_b"] = _i64(b, "fraction")
            d["has_frac"] = 1
        d["srep_id"] = ectx.srep_id(s)
        d["gsrep_id"] = gsrep.setdefault((t.glyph, s), len(gsrep))
        d["srep_rank"] = rank[s]
        d["letter_find"] = _letter_find(s)
        d["srep_flags"] = _srep_flags(s)
        d["letter_value"] = LETTER_VALUES.get(t.letter, 1)
        d["was_consumable"] = int(bool(t.was_consumable))
        d["was_glitch"] = int(bool(t.was_glitch))
        d["in_void"] = int(bool(t.in_void))
        d["x"] = _i64(t.x, "x")
        d["y"] = _i64(t.y, "y")
        cb = 0
        for c in t.curse_types(False):
            b = _CURSE_BITS.get(c)
            if b is None:
                raise Unsupported("curse_type")
            cb |= b
        d["curse_base"] = cb
        d["vl"] = int(bool(rec.vl))
        d["cursed"] = int(bool(rec.cursed))
        d["bits"] = rec.bits
        if t.glyph == G_CURRENCY:
            d["cur_money"] = LETTER_VALUES.get(t.letter, 1) if kokeshi else 1
        d["scat"] = -1
        d["vlk"] = -1
        if t.glyph == G_ITEM and t.item:
            d["item_known"] = int(t.item in ITEMS)
            d["scat"] = -4 if k in vl_bad else _scat_code(ectx, plan, pc, t, recs, recmap, insts)
            d["vlk"] = vl_key.get(k, -1)
            raw = make_item(t.item, t.item_level)
            if raw.info is not None:
                d["raw_has_info"] = 1
                d["raw_cost"] = _i64(raw.info.cost, "cost")
                d["raw_animal"] = int(bool(raw.info.animal))
                d["raw_ncomp"] = len(raw.info.components)
            d["raw_level0"] = _i64(raw.level(0), "level")
            d["raw_nlevels"] = len(raw.levels)
            d["raw_rarity"] = ectx.rarity_id(raw.rarity)
            d["raw_slug"] = (1 if t.item == "hungry_snake" else 0) | (2 if t.item == "martini" else 0)
        if full_moon:
            lst = avail_by_g.get(t.moon_key, ())
            d["fm_off"] = len(fm_pool)
            d["fm_len"] = len(lst)
            fm_pool.extend(lst)
        flat.extend(d[name] for name in _TILE_FIELDS)
    assert len(flat) == nf * len(gt)
    _frankenstein_extras(ectx, recs, insts, slot_recs)
    # grid._by_xy over the bounding box of all keys
    keys = list(grid._by_xy)
    if keys:
        bx0 = min(x for x, _ in keys)
        by0 = min(y for _, y in keys)
        bw = max(x for x, _ in keys) - bx0 + 1
        bh = max(y for _, y in keys) - by0 + 1
    else:
        bx0 = by0 = 0
        bw = bh = 1
    if bw * bh > 1 << 16:
        raise Unsupported("grid_bbox")
    at_xy = [-1] * (bw * bh)
    for (x, y), t in grid._by_xy.items():
        at_xy[(y - by0) * bw + (x - bx0)] = t.idx
    # Bosses, poison
    bosses: list[int] = []
    kinds = {"ReducedLetterValue": 0, "StealsMoney": 1, "NegativeMoney": 2}
    for name, mod in plan.boss_mods:
        kd = kinds.get(name)
        if kd is not None:
            bosses += [kd, _i64(mod, "boss_mod")]
    prev_rows: list[int] = []
    for prev in plan.prev_words:
        prev_rows += _encode_prev(ectx, prev)
    poison: list[int] = []
    for prev in plan.prev_words:
        if prev.green_count > 0:
            v = P.mul(prev.green_count, P.scale(prev.score, 0.1))
            if isinstance(v, float):
                poison += [0, 1 if v > 0 else -1]
            else:
                poison += [_i64(v, "poison"), 0]
    ch = plan.challenges
    flags = ((1 if plan.hourglass_odd else 0) | (2 if "TheBonesRound" in ch else 0) | (4 if "Lexographer" in ch else 0)
             | (8 if "PlayingFavourites" in ch else 0) | (16 if plan.sicilian else 0) | (32 if plan.martini_all else 0)
             | (64 if kokeshi else 0) | (128 if plan.king_of_bridge else 0) | (256 if full_moon else 0)
             | (512 if plan.hungry_snake else 0))
    header = dict(
        n_tiles=len(gt), width=_i64(grid.width, "width"), height=_i64(grid.height, "height"),
        money=_i64(plan.money, "money"), rack=_i64(pc.rack, "rack"), grid_number=_i64(plan.grid_number, "grid_number"),
        gdn=_i64(pc.gdn, "gdn"), flags=flags, cursed_bosses_defeated=_i64(plan.cursed_bosses_defeated, "cbd"),
        n_word_queries=len(ectx.queries), bx0=bx0, by0=by0, bw=bw, bh=bh,
    )
    items_flat = [r[name] for r in recs for name in _ITEM_FIELDS]
    h = _C.Plan(header, flat, at_xy, fm_pool, bosses, poison, items_flat, ectx.extras, ectx.dyn, unpacked, [],
                prev_rows, [b for row in vl_rows for b in row], ectx.parts)
    return NativeHandle(h, tuple(ectx.queries), recmap, recs, insts)


def _all_items_order(plan) -> list:
    """``Ctx.all_items()`` for the current slots (state.py:127-149)."""
    out = []
    ch, st, sp = plan.character_item, plan.stickers, plan.stamps
    if ch is not None:
        out.append(ch)
    if "PlayingFavourites" in plan.challenges:
        for i, item in enumerate(st):
            if item is not None and i + 1 < len(st) and st[i + 1] is not None and st[i + 1].cls == "LeftHumanHand":
                out.append(item)
        out.extend([i for i in st if i is not None and i.cls == "LeftHumanHand"][:1])
        right = [k for k, i in enumerate(sp) if i is not None and i.cls == "RightHumanHand"][:1]
        out.extend(sp[k] for k in right)
        if right and right[0] < 4 and right[0] + 1 < len(sp) and sp[right[0] + 1] is not None:
            out.append(sp[right[0] + 1])
        return out
    out.extend(i for i in st if i is not None)
    out.extend(i for i in sp if i is not None)
    return out


def _compile_order(nat: NativeHandle, plan) -> bool:
    """Adds the current slot order (calc._orders) to the native plan; False = fallback."""
    if nat.orders_full:
        return False
    stickers, stamps, ch = plan.stickers, plan.stamps, plan.character_item
    rm = nat.recmap
    for it in [ch, *stickers, *stamps]:
        if it is not None and id(it) not in rm:
            return False  # a new instance (not compiled): stay on Python
    if _dup_stateful([ch, *stickers, *stamps]):
        return False  # one stateful instance in two slots: two clones in Python
    human_boy = max(0, ch.var(1) - 1) if plan.favourite_stamps and ch is not None else 0
    entries: list[int] = []
    for kind, slot in _calc._order_template(plan):
        inst = ch if kind == "pin" else (stickers[slot] if kind == "sticker" else stamps[slot])
        reps = 1
        if kind == "stamp" and slot in plan.favourite_stamps:
            reps += human_boy
        if kind == "stamp" and slot in plan.overhand:
            reps += max(0, plan.overhand[slot])  # calc._orders: range(negative) applies nothing
        r = rm[id(inst)]
        f = nat.recs[r]
        if f["kind"] == IK_CONTAINER:
            entries += [r, 1]  # calc._orders reps -1: parts once each, no repeats
            continue
        if (f["target"] if f["kind"] == IK_REDIRECT else f["hook"]) < 0:
            continue  # no scoring hook: the Python apply adds no step
        if not (-(1 << 31) <= reps < (1 << 31)):
            return False
        entries += [r, reps]
    def rid(it):
        return -1 if it is None else rm[id(it)]
    k = nat.h.add_order(ch, list(stickers), list(stamps), rid(ch), [rid(s) for s in stickers],
                        [rid(s) for s in stamps], [rid(s) for s in _all_items_order(plan)], entries)
    if k < 0:
        nat.orders_full = True
        return False
    return True


def handle(plan):
    """The plan's compiled native plan (``NativeHandle``) or a falsy ``_Failed``."""
    pc = plan.__dict__.get("_fastcalc") or _calc._plan_cache(plan)
    nat = pc.native
    if nat is None:
        nat = pc.native = _compile(plan, pc)
        COMPILE_STATS["native" if nat else nat.reason] += 1
    return nat


def compile_reason(plan) -> str | None:
    """None if the plan compiles natively, else why not."""
    if not AVAILABLE:
        return "unavailable"
    nat = handle(plan)
    return None if nat else nat.reason


def word_bits(nat: NativeHandle, word: str, words: list[str] | None = None) -> int:
    word_list = words if words is not None else (word.lower().split() if word else [])
    bits = 0
    for k, q in enumerate(nat.queries):
        if q in word_list:
            bits |= 1 << k
    return bits


def _status_name(r: int) -> str:
    return STATUS_NAMES[r] if 0 <= r < len(STATUS_NAMES) else str(r)


def enabled() -> bool:
    """Native scoring may run now: the extension loaded, not disabled, and
    ``EnginePlan.score`` is ``calc._score_fast`` (not the reference or a patch)."""
    return AVAILABLE and _calc.EnginePlan.score is _calc._score_fast


def score_value(plan, path, word: str = "", words: list[str] | None = None):
    """``(score, nondeterministic)`` of ``plan.score(path, word, words=words)`` computed
    natively, or None: the caller runs ``calc._score_fast`` (the FALLBACK signal)."""
    if not enabled():
        return None
    return score_value_unchecked(plan, path, word, words)


def score_value_unchecked(plan, path, word: str = "", words: list[str] | None = None):
    """``score_value`` without the ``enabled()`` test (``EnginePlan.score_fast_value``)."""
    pc = plan.__dict__.get("_fastcalc")
    nat = pc.native if pc is not None else None
    if nat is None:
        nat = handle(plan)
    if not nat:
        return None
    bits = 0
    if word or words is not None:
        # calc._score_fast F0 word gates: these calls go to _score_ref there.
        if (words is not None and len(words) > 1) or " " in word.strip():
            STATS["words"] += 1
            return None
        if nat.queries:
            bits = word_bits(nat, word, words)
    r = nat.h.score(plan, path, bits)
    if r.__class__ is tuple:
        return r
    if r == _ORDER_MISS and _compile_order(nat, plan):
        r = nat.h.score(plan, path, bits)
        if r.__class__ is tuple:
            return r
    if r == _STATE_WRITE:
        _state_write_error(plan)
    STATS[_status_name(r)] += 1
    return None


def _state_write_error(plan):
    names = sorted({it.cls for it in [plan.character_item, *plan.stickers, *plan.stamps] if it is not None})
    raise RuntimeError(f"cws_native check mode: a hook wrote a non-stateful item's state (plan items {names})")


def score_paths(plan, paths: list, words: list[str] | None = None) -> list:
    """Batch ``score_value``: one ``(score, nondeterministic)`` per path, native where
    possible (one call, GIL released while scoring), ``plan.score`` for the rest.
    ``words``: one word per path (None = every word ``""``)."""
    n = len(paths)
    out: list = [None] * n
    nat = handle(plan) if enabled() else None
    if nat:
        todo = range(n)
        bits = None
        if words is not None:
            todo = [i for i in todo if " " not in words[i].strip()]
            if len(todo) < n:
                STATS["words"] += n - len(todo)
            if nat.queries:
                bits = [word_bits(nat, words[i]) for i in todo]
        sub = paths if len(todo) == n else [paths[i] for i in todo]
        res = nat.h.score_paths(plan, sub, bits)
        if any(r == _ORDER_MISS for r in res if r.__class__ is not tuple) and _compile_order(nat, plan):
            res = nat.h.score_paths(plan, sub, bits)
        if len(todo) == n:
            out = res
        else:
            for i, r in zip(todo, res):
                out[i] = r
    for i in range(n):
        r = out[i]
        if r.__class__ is not tuple:
            if r is not None:
                if r == _STATE_WRITE:
                    _state_write_error(plan)
                STATS[_status_name(r)] += 1
            res = plan.score(list(paths[i]), words[i] if words is not None else "")
            out[i] = (res.score, res.nondeterministic)
    return out
