"""Per-class item encoders for the native scorer (``engine/native.py``).

The generic encoder (``native._encode_item``) already copies every item's class id,
levels, variables, colours, catalog facts and the integer state slots
(``native.STATE_SLOTS``).  A class needs an encoder here only when its hook reads
something else: a string / float / dict state value, a plan constant worth computing
once in Python, or data about other items.  One function per porting batch; each
registers its classes with ``@reg(<class name>)``.  Batch engineers edit only their
own ``encode_bN``.

Encoder signature: ``fn(ectx, inst, rec)``.
* ``ectx`` (``native.EncodeCtx``): ``plan``, ``pc`` (the ``calc._PlanCache``),
  ``srep_id(str)``, ``piece_id(str)``, ``suit_id(str)``, ``colour(str)``,
  ``rarity_id(str)``, ``word_query(str) -> bit``.
* ``inst``: the ``ItemInst`` (never mutate it).
* ``rec`` (``native.RecBuilder``): ``set_state(slot, int)``, ``clear_state(slot)``,
  ``handled(key)`` (a non-int state value the native hook does not need, or that this
  encoder converted), ``extras(list[int])`` (read-only int64 slice, ``Plan::extra``),
  ``dyn(list[int])`` (mutable int64 slice reset per call, ``ItemState::dyn``; classes in
  ``calc._STATEFUL`` only, else ``Unsupported("dyn_nonstateful")``).
Raise ``native.Unsupported(reason)`` to keep the plan (or that scattered tile) on Python.
A hooked class's state keys must all be consumed: any non-None key that is neither an int
``STATE_SLOTS`` value, ``native.IGNORED_STATE_KEYS`` nor ``rec.handled`` makes the plan
fall back.  Plan constants go into per-item ``rec.extras`` (computed from ``ectx.plan``).
"""

from __future__ import annotations

from typing import Callable

Encoder = Callable[..., None]
ENCODERS: dict[str, Encoder] = {}


def _reg(cls: str) -> Callable[[Encoder], Encoder]:
    def deco(fn: Encoder) -> Encoder:
        if cls in ENCODERS:
            raise ValueError(f"duplicate native encoder for {cls}")
        ENCODERS[cls] = fn
        return fn

    return deco


def encode_b1(reg=_reg) -> None:
    """Batch 1: local tile hooks + NumbersGiraffe / AlembicFlask / Stiletto / no-ops."""

    @reg("EightBall")
    def _eight_ball(ectx, inst, rec):
        # items.py:250: t.piece == state["selected_piece"] (str or None).
        piece = inst.state.get("selected_piece")
        rec.handled("selected_piece")
        if piece is None:
            rec.clear_state("selected_piece")
        elif isinstance(piece, str):
            rec.set_state("selected_piece", ectx.piece_id(piece))
        else:  # a non-str never equals a tile piece string
            rec.set_state("selected_piece", -1)

    def _counter(key: str):
        # MushroomUpgrade / NestEgg: per-call counters with no score effect.
        def enc(ectx, inst, rec):
            rec.handled(key)
            v = inst.state.get(key)
            if type(v) is not int:
                rec.clear_state(key)

        return enc

    reg("MushroomUpgrade")(_counter("red_count"))
    reg("NestEgg")(_counter("blue_used"))


def encode_b2(reg=_reg) -> None:
    """Batch 2: path tile hooks (Telescope prev-word count, MutatingDNA map, ErrorItem)."""
    from cursed_words_solver.engine import native
    from cursed_words_solver.engine.model import BLUE, PURPLE, RED

    @reg("Telescope")
    def _telescope(ectx, inst, rec):
        # items.py:436: the prev_words part of `count` is a plan constant per colour.
        colour = inst.colours[0] if inst.colours else RED
        extra = 0
        for w in ectx.plan.prev_words:
            if w.tile_types:
                extra += sum(1 for tt in w.tile_types if tt == colour or (tt == PURPLE and colour in (RED, BLUE)))
            else:
                rc = w.red_count
                if type(rc) is not int and type(rc) is not bool:
                    raise native.Unsupported("telescope:red_count")
                extra += rc
        rec.extras([extra])  # out of int64: Unsupported

    @reg("MutatingDNA")
    def _dna(ectx, inst, rec):
        # items.py:343: state["letter_counts"] (srep -> int), mutated per call.  dyn[2k] =
        # key present, dyn[2k+1] = count, for every srep id k of the grid's tiles.
        counts = inst.state.get("letter_counts")
        rec.handled("letter_counts")
        if "letter_counts" in inst.state and not isinstance(counts, dict):
            raise native.Unsupported("dna:letter_counts")  # setdefault returns it as is
        counts = counts or {}
        ids = [ectx.srep_id(t.srep) for t in ectx.plan.grid.tiles]
        size = max(ids, default=-1) + 1
        table = [0] * (2 * size)
        by_id = {}
        for t, k in zip(ectx.plan.grid.tiles, ids):
            by_id[t.srep] = k
        for key, v in counts.items():
            if not isinstance(key, str):
                continue  # never equals a tile srep
            k = by_id.get(key)
            if k is None:
                continue  # not a grid srep: never looked up
            if type(v) is not int and type(v) is not bool:
                raise native.Unsupported("dna:count")
            table[2 * k] = 1
            table[2 * k + 1] = int(v)
        rec.dyn(table)

    @reg("ErrorItem")
    def _error(ectx, inst, rec):
        # items.py:265/783: glitch_used None would raise in Python on a hit.
        if "glitch_used" in inst.state and inst.state["glitch_used"] is None:
            raise native.Unsupported("error:glitch_used")


def encode_b3(reg=_reg) -> None:
    """Batch 3: curse-type word hooks (hooks_b3.cpp)."""

    @reg("CrystalBall")
    def _crystal_ball(ectx, inst, rec):
        # items.py:726: `chosen in _selection_curse_types(...)` (list equality).  Native
        # slot = the curse bitmask of that name; a name that is no base curse type (a DLC
        # name, a non-str) never matches -> 0.  None -> absent (the hook returns).
        from cursed_words_solver.engine.native import _CURSE_BITS

        chosen = inst.state.get("chosen_curse")
        rec.handled("chosen_curse")
        if chosen is None:
            rec.clear_state("chosen_curse")
        elif isinstance(chosen, str):
            rec.set_state("chosen_curse", _CURSE_BITS.get(chosen, 0))
        else:
            rec.set_state("chosen_curse", 0)

    @reg("MovieCamera")
    def _movie_camera(ectx, inst, rec):
        # items.py:1001: `bonus = state.get("bonus", 0)` then int arithmetic.  A present
        # None (Python then fails on None + int / a None word bonus) or a bool (stays a
        # bool in the word bonus) is kept on Python; other non-ints fall back generically.
        if "bonus" in inst.state:
            v = inst.state["bonus"]
            if v is None:
                from cursed_words_solver.engine.native import Unsupported

                raise Unsupported("state:MovieCamera.bonus_none")
            if type(v) is bool:
                from cursed_words_solver.engine.native import Unsupported

                raise Unsupported("state:MovieCamera.bonus_bool")


def encode_b4(reg=_reg) -> None:
    """Batch 4: path-shape word hooks + GoldenRecord.

    Every batch-4 state value is a plain int slot (generic encoder).  The only gap is a
    key present with value None: ``state.get(k, 0)`` then returns None, and the Python
    hook raises on the arithmetic (Ruler ``None + jumps``, ShavedIce / TileNinja
    ``None * k``), while the generic slot would read 0.  Keep those plans on Python.
    (CoinPurse / Lollipop / Avocado only test truthiness: None behaves like 0.)"""

    def _none_is_error(key: str):
        def enc(ectx, inst, rec):
            if key in inst.state and inst.state[key] is None:
                from cursed_words_solver.engine.native import Unsupported

                raise Unsupported(f"none_state:{inst.cls}.{key}")

        return enc

    reg("Ruler")(_none_is_error("distance"))
    reg("ShavedIce")(_none_is_error("freezes"))
    reg("TileNinja")(_none_is_error("used"))

    @reg("Lollipop")
    def _lollipop(ectx, inst, rec):
        # items.py:943: `_add(step, bonus)` puts the raw value into the word bonus, so a
        # bool would stay a bool there (Python-only typing corner): keep it on Python.
        if type(inst.state.get("bonus")) is bool:
            from cursed_words_solver.engine.native import Unsupported

            raise Unsupported("state:Lollipop.bonus_bool")


def encode_b5(reg=_reg) -> None:
    """Batch 5: context word hooks (hooks_b5.cpp).

    Plan constants (grid.available aggregates, the "" srep id, the "rare" rarity id) go into
    per-item extras; BirthdayCake's float bonus becomes float32 bits in the ``bonus`` slot;
    MichaelsBook's ``current_word`` becomes a word-query bit in ``spare0``.  A state key
    present with value None, which makes the Python hook raise (``None + int``), keeps the
    plan on Python."""
    import numpy as np

    from cursed_words_solver.engine import packet as P
    from cursed_words_solver.engine.items import _c_int
    from cursed_words_solver.engine.model import NORMAL, RED, VOID

    INT64_MAX, INT64_MIN = P.INT64_MAX, P.INT64_MIN

    def Unsupported(reason: str) -> Exception:  # native imports this module: resolve lazily
        from cursed_words_solver.engine.native import Unsupported as U

        return U(reason)

    def _none_is_error(inst, key: str) -> None:
        if key in inst.state and inst.state[key] is None:
            raise Unsupported(f"none_state:{inst.cls}.{key}")

    @reg("BaseCamp")
    def _base_camp(ectx, inst, rec):
        # items.py:525: _c_int(sum of grid.available t.value with P.add).
        total = 0
        for t in ectx.plan.grid.available:
            total = P.add(total, t.value)
        rec.extras([_c_int(total)])

    def _empty_srep(ectx, inst, rec):
        # items.py:543/674/932: `not prev.first_srep` -> compare the interned id with "".
        rec.extras([ectx.srep_id("")])

    reg("BentoBox")(_empty_srep)
    reg("Chips")(_empty_srep)
    reg("Limnophila")(_empty_srep)

    @reg("Steak")
    def _steak(ectx, inst, rec):
        rec.extras([ectx.rarity_id("rare")])

    @reg("DustyCoffin")
    def _dusty_coffin(ectx, inst, rec):
        # items.py:762 / fast :1316: per-srep counts of available tiles of the colour.
        colour = inst.colours[0] if inst.colours else VOID
        grid = ectx.plan.grid
        ids = [ectx.srep_id(t.srep) for t in grid.tiles]
        counts = [0] * (max(ids, default=-1) + 1)
        total = 0
        for t in grid.available:
            if t.is_type(colour):
                counts[ectx.srep_id(t.srep)] += 1
                total += 1
        rec.extras([total, *counts])

    @reg("FireExtinguisher")
    def _fire_ext(ectx, inst, rec):
        # items.py:799 / fast :1331: available tiles of the colour, by grid idx.
        colour = inst.colours[0] if inst.colours else RED
        grid = ectx.plan.grid
        flags = [0] * len(grid.tiles)
        total = 0
        for t in grid.available:
            if t.is_type(colour):
                if not (0 <= t.idx < len(grid.tiles)) or grid.tiles[t.idx] is not t:
                    raise Unsupported("fire_ext:tile_idx")
                flags[t.idx] = 1
                total += 1
        rec.extras([total, *flags])

    @reg("Parrot")
    def _parrot(ectx, inst, rec):
        rec.extras([sum(1 for t in ectx.plan.grid.available if not t.is_type(NORMAL))])

    @reg("Bicycle")
    def _bicycle(ectx, inst, rec):
        _none_is_error(inst, "bonus")

    @reg("Neapolitan")
    def _neapolitan(ectx, inst, rec):
        _none_is_error(inst, "count")

    @reg("BirthdayCake")
    def _birthday_cake(ectx, inst, rec):
        # items.py:562: np.float32(state.get("bonus", 0.0)), kept as float32 bits.
        rec.handled("bonus")
        v = inst.state.get("bonus", 0.0)
        if type(v) is bool or (type(v) is int and INT64_MIN <= v <= INT64_MAX) or isinstance(v, float):
            with np.errstate(over="ignore"):
                f = np.float32(v)
        else:
            raise Unsupported("state:BirthdayCake.bonus")
        if not np.isfinite(f):
            raise Unsupported("state:BirthdayCake.bonus_nonfinite")
        rec.set_state("bonus", int(np.array([f], dtype=np.float32).view(np.uint32)[0]))

    @reg("MichaelsBook")
    def _michaels_book(ectx, inst, rec):
        # items.py:972: `current and current in ctx.words` -> the word-query bit (-1 never).
        _none_is_error(inst, "count")
        w = inst.state.get("current_word")
        rec.handled("current_word")
        if "spare0" in inst.state:
            raise Unsupported("state:MichaelsBook.spare0")
        rec.set_state("spare0", ectx.word_query(w) if isinstance(w, str) and w else -1)


def encode_b6(reg=_reg) -> None:
    """Batch 6: poker word hooks + Scissors.  Only Hanafuda needs a plan constant."""
    from cursed_words_solver.engine.model import SUIT_NONE

    @reg("Hanafuda")
    def _hanafuda(ectx, inst, rec):
        # items.py:851: suited tiles of grid.available (the hook subtracts the path's).
        rec.extras([sum(1 for t in ectx.plan.grid.available if t.suit != SUIT_NONE)])


for _fn in (encode_b1, encode_b2, encode_b3, encode_b4, encode_b5, encode_b6):
    _fn()
