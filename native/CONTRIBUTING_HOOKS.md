# Porting item hooks to `cws_native`

`cws_native` is a C++ port of `calc._score_fast` (spec: `native/spec/scoring_frame.md`,
`native/spec/item_hooks.md`; each spec's **Review corrections** section overrides its main
text). Python stays the reference and the fallback: a plan is scored natively only when
**every** hooked item class in it has a registered native hook. Everything else runs
`_score_fast` unchanged. Parity is bit-exact: the same score value, int vs `inf` type, and
`nondeterministic` flag.

The foundation (frame, packet math, registry, encoders, batch 1) is done. Batches 2 to 6 are
stubs, and each one is owned by a single engineer.

## Build

Each engineer builds into a private folder and loads that build through `PYTHONPATH`, so
parallel builds never overwrite each other's module and a running test session never locks
someone else's `.pyd`:

```
# incremental CMake + Ninja build in native\build\b3, module copied to native\build\b3\pkg
powershell -ExecutionPolicy Bypass -File native\build.ps1 -Name b3          # add -Clean for a fresh configure
$env:PYTHONPATH = "$PWD\native\build\b3\pkg"                             # this shell now loads your build
$env:CWS_REQUIRE_NATIVE = "1"                                              # fail, never skip, if it does not load
.venv\Scripts\python.exe -m pytest tests/engine/test_native_parity.py tests/engine/test_native_b3.py -q
```

* `-Install` also copies the module into the venv's site-packages, which every session
  loads by default. Only the foundation does that, with a build that passes the whole native
  suite. The equivalent wheel install (from the repo root; note the `.\`, a bare `native`
  is read as a package name): `.venv\Scripts\python.exe -m pip install --no-build-isolation .\native`.
* The module carries `SOURCE_HASH`, a digest of `native/src/*.cpp|*.h` taken at build time.
  In a checkout, `engine/native.py` compares it with the current sources. A mismatch sets
  `native.STALE` and warns, and with `CWS_REQUIRE_NATIVE=1` it fails the import. In the
  shared main checkout, another batch's edits make your build stale too: rebuild before
  you trust a run.
* All batches link into one module, so a compile error in any `hooks_bN.cpp` breaks every
  build of that checkout. Keep your file compiling, and work in your own worktree if you
  need to keep it broken for a while.
* Close every Python process that has *your* `.pyd` loaded before you rebuild it. Windows
  locks the file.
* Never add fast-math, `/fp:fast`, FMA contraction or x87 code. gcc and clang builds use
  `-O2 -ffp-contract=off -msse2 -mfpmath=sse`.
* After a rebuild, `python -c "import cws_native; print(sorted(cws_native.hook_classes()))"`
  lists the registered classes.
* `CWS_NO_NATIVE=1` disables the native path. `CWS_NO_FASTCALC=1` also disables it, because
  reference mode must never run native code.
* A missing, foreign or old-ABI module never breaks the engine. It sets `native.LOAD_ERROR`
  and everything runs on Python, so the native tests *skip*. `CWS_REQUIRE_NATIVE=1` turns
  that into an import error. Use it whenever you test native code, and CI uses it too.
* `CWS_NATIVE_CHECK=1` (or `native.set_state_check(True)`, which `test_native_parity.py`
  turns on for every test) makes each call verify that no hook changed a non-stateful item's
  state. A violation raises `RuntimeError`.

## Files you own (batch N = 2..6)

| file | what |
|---|---|
| `native/src/hooks_bN.cpp` | your hook functions + `register_batchN()` |
| `cursed_words_solver/engine/native_items.py`, function `encode_bN` only | per-class Python encoders (state that is not a plain int, plan constants) |
| `tests/engine/test_native_bN.py` (new) | your synthetic cases and fuzz run |

Batch class lists are in `item_hooks.md` §5. B2 covers the path tile hooks and ErrorItem, B3
the curse word hooks, B4 the path-shape word hooks and GoldenRecord, B5 the context word
hooks and MichaelsBook, and B6 the poker word hooks and Scissors.

Shared files are owned by the foundation: `packet.h`, `plan.h`, `hooks.h`,
`hooks_common.h`, `poker.h`, `frame.cpp`, `module.cpp`, `registry.cpp`, `engine/native.py`
and `native_fuzz.py`. If you need a new shared helper, a new tile field, a new generic state
slot or a frame change, ask for it rather than editing those files in parallel. **Two
exceptions:**
* fuzzer field generators go in your own `tests/engine/native_fuzz_bN.py` as
  `FIELD_GEN = {"Ruler": lambda rng: {...}}`. `native_fuzz` always imports every
  `native_fuzz_b2..b6` that exists, so fuzz inputs never depend on which test modules a
  pytest-xdist worker imported. Never add entries from a test module;
* you may append one line per class to the fuzzer pools if needed.

## Hook ABI (`hooks.h`, helpers in `hooks_common.h`)

```cpp
void my_tile(const ItemRec& r, ItemState& s, Call& c, int i);   // TILE_HOOKS[cls](inst, step, i, ctx)
void my_word(const ItemRec& r, ItemState& s, Call& c);          // WORD_HOOKS[cls](inst, step, ctx)
void my_sub (const ItemRec& r, ItemState& s, Call& c);          // SUBMISSION_HOOKS: its own step
void my_apply(const ItemRec& r, ItemState& s, Call& c);         // whole ApplyItemToScore (Scissors)

void register_batchN() {
    register_hooks("ClassName", tile_or_nullptr, word_or_nullptr /*, sub, apply */);
}
```

The frame applies one item repeat like this:
1. it opens a step (`wb` empty);
2. it runs your tile hook for `i = 0..n-1`, on **every** tile (there is no mask);
3. it runs your word hook;
4. it closes the step, pushing the `wb` if one was set;
5. it runs a submission hook, if there is one, in its own step.

An `apply` hook replaces all of this and must call `open_step` / `close_step` itself.
Registering a class that is also registered elsewhere throws at import. That import
failure shows up as `native.LOAD_ERROR`, or as an error under `CWS_REQUIRE_NATIVE=1`.

**Hook kinds must match Python.** At import, `native.py` compares
`cws_native.hook_kinds()[cls]` with the class's presence in `items.TILE_HOOKS` (T),
`WORD_HOOKS` (W) and `SUBMISSION_HOOKS` (S). `Scissors` must be exactly `A`, and a class with
no Python hook, `LiterarySaga` and `Snapshot` must not be registered at all. A mismatch goes
into `native.KIND_MISMATCH`, and plans holding that class fall back (`kinds:<cls>`).
`CWS_REQUIRE_NATIVE=1` makes it an import error, and `test_registry_kinds_match_python`
fails on it.

What a hook reads:
* **Path.** `c.n`, `c.t[i]` (a `const Tile*`, in path order), `c.path[i]` (grid index),
  `c.method[i]` / `c.move_dist[i]` / `c.wobbly[i]` (the Selection), `c.wrap` (Hungry Snake,
  or a `hungry_snake` scattered tile on the path), `c.path_martini`, `c.word_bits` (bit k
  means word query k is in `ctx.words`; see encoders).
* **Tile.** Tile facts are the `CWS_TILE_FIELDS` in `plan.h`:
  * `value` is the export `GetValue`;
  * `tile_type` is raw;
  * `srep_id` / `gsrep_id` are interned `srep` and `(glyph, srep)`;
  * `srep_flags` holds the exact Python membership tests;
  * `letter_find` is `LETTERS.index(srep)` or -1;
  * `curse_base` is the curse bitmask without Wobbly;
  * `vl` and `cursed` come from `_TileRec`;
  * the `raw_*` fields are the facts of the raw `make_item(t.item, t.item_level)`, which is
    what Burrito, Chick, SillyPuppy, StampAlbum and Steak read.
* **Plan.** Read the plan through `c.P`: `width`, `height`, `at(x, y)`, `tiles[idx]`, `money`,
  `grid_number`, `gdn`, `cursed_bosses_defeated`, `flags` (`PF_*`), `items[rec]`,
  `extra(rec)`.
  * `unpacked` holds the records of `plan.unpacked`. Python's `ctx.unpacked` holds the
    **original, uncloned** instances. A non-stateful unpacked item shares its slot item's
    record, because it is the same object. A stateful one gets its **own** record, which is
    never applied, so `c.state_of(r)` always shows its compiled initial values, and comparing
    it with the slot record gives "not the same object", as in Python. Never assume an
    unpacked record is a slot record.
  * `prev_words` (a `PrevWord` per `plan.prev_words` entry, skipped ones included) and
    `last_prev_word(P)` (`ctx.last_prev_word()`, or `nullptr`). Each `PrevWord` has
    `score`/`score_ok` (`score_ok == 0`: beyond int64, so call `c.fail(S_HOOK)` if you need
    it), `skipped`, `first_srep_id` (the tile `srep_id` table, so ids are equal exactly when
    the strings are equal), `first_is_letter`, `first_letter_find`, `first_srep_flags`,
    `red_count`, `green_count`, `n_types` and `type_count(tt)` (the number of `tile_types`
    strings exactly equal to TileType `tt`; apply the purple rule yourself) / `tc_unknown`.
  * `plan_extras` is reserved and always empty. Put plan constants into your own records
    with `rec.extras([...])`, computed from `ectx.plan` / `ectx.pc`.
* **Item.** `var(s, k)` (0 when out of range), `level(s, k)` (1 when out of range),
  `colour0(r, default)`, `state_or(s, ST_x, dflt)`, `has_state(s, ST_x)`, and the catalog facts
  in `ItemRec` (`cost`, `animal`, `rarity` id, `ncomp`, `is_sticker`, `is_scattered`,
  `scatter_idx`).
* **Other items** (Arrivals and similar): `c.O->stickers[slot]` / `stamps[slot]` / `pin` are
  record indices (-1 means empty) for the current slot order. `c.O->all_items` is
  `ctx.all_items()` and is already aware of Playing Favourites. `c.state_of(rec)` gives the
  **per-call** state of any record, read-only: clones for stateful items, the compiled values
  otherwise. To test identity (`s is not inst`), compare record indices. A scattered
  template is its own record, and so is each slot item. The same stateful instance in two
  slots (two clones in Python) never compiles (`dup_stateful`).

What a hook writes. Only use the helpers below; they reproduce the Python clamping and
overflow rules (spec C3):
* `tadd(c, i, a)`, `tmul(c, i, f)` and `tscale(c, i, f32)` correspond to `_tadd`, `_tmul` and
  `P.scale`;
* `wb_mult(c, pct)` and `wb_add(c, v)` correspond to `_mult` and `_add`. The last writer in a
  step wins;
* `money_add(c, k)` and `cons_add(c, k)` (which caps at 10) change money and consumables, or
  assign `c.money` / `c.cons` directly after a checked computation;
* `c.nondet = true` sets the nondeterministic flag;
* stateful classes (`calc._STATEFUL`) only: `set_state(s, ST_x, v)`, `s.var[k]` and
  `s.dyn[k]`, always on the hook's **own** `ItemState&`. The frame resets them at the start
  of every call, and they persist across repeats and steps within the call. Any other
  write corrupts the compiled plan for later calls, and with `score_paths` releasing the
  GIL it is also a data race. The check mode catches it.

Exactness rules:
* **Python ints are unbounded.** Do any product or sum that Python computes on raw ints (wb
  values, addends, money) with `ck_add` / `ck_sub` / `ck_mul` / `ck_neg`. On overflow they set
  `c.status = S_OVERFLOW`, and the call FALLs BACK to Python. Never saturate.
* **Float32.** Each `np.float32` op is exactly one `float` op. `np.float32(<python int>)` is
  `f32_of_int(x)`, i.e. `(float)(double)x`, never `(float)x` (spec C1).
  `P.round_to_int` is `round_to_int_f32(x, &ok)`; on `!ok` call `c.fail(S_FLOAT)`.
* **Colours.** Use `is_type()` (purple matches red and blue) except where the spec says raw
  `tile_type` (`_distinct_colours`, Cocktail, Sushi, FerrisWheel).
* **Poker.** Use `poker.h` (`get_flush`, `get_straight`, `get_x_of_a_kind`,
  `max_distinct_pairs`) unchanged.
* If you cannot reproduce a case exactly, call `c.fail(S_HOOK)` and return. Python then scores
  the call. This is always safe.

## Encoding item data (Python, `native_items.encode_bN`)

The generic encoder (`native._encode_item`) already stores, for every item:
* the class id;
* `levels` / `variables` (up to 4);
* `colours` (up to 4, as `TileType` ids, with unknown strings mapped to `TT_UNKNOWN`);
* the catalog facts;
* every state key in `native.STATE_SLOTS` whose value is an int or a bool, as `ST_<key>`.

**A hooked class whose state holds anything else makes the plan fall back**
(`state:<cls>.<key>`), unless its encoder consumes it with `rec.handled(key)`. "Anything
else" means any non-None value that is not an int/bool in a `STATE_SLOTS` key, and any
non-None key outside `STATE_SLOTS` (`current_word`, `letter_counts`, ...). The only
exceptions are `native.IGNORED_STATE_KEYS` (`_fields`, `_foil`: only DLC rules read them,
and DLC plans never compile). So a state value your hook needs can never be dropped
silently. Register an encoder like this:

```python
def encode_b5(reg=_reg) -> None:
    @reg("MichaelsBook")
    def _book(ectx, inst, rec):
        w = inst.state.get("current_word") or ""
        rec.handled("current_word")
        rec.set_state("spare0", ectx.word_query(w) if w else -1)   # bit index into c.word_bits
```

The tools available to an encoder:
* `rec.set_state(slot, int)` and `rec.clear_state(slot)` write a generic state slot.
* `rec.handled(key)` marks a non-int state value as consumed.
* `rec.extras([...int])` attaches a read-only int64 slice (`c.P->extra(r)`).
* `rec.dyn([...int])` attaches a mutable int64 slice that is reset each call (`s.dyn`), for
  example a DNA count table over `srep_id`s. It is **stateful classes only**: on any other
  class it raises `Unsupported("dyn_nonstateful")`, and the extension rejects it too.
* `ectx.srep_id(str)`, `piece_id`, `suit_id`, `rarity_id` and `colour` intern values with the
  plan's tables. A string that never occurs on the grid gets a fresh id that matches nothing.
* `ectx.word_query(str)` returns the bit index of `str in ctx.words`; there are at most 64.
* `ectx.plan` and `ectx.pc` give the `EnginePlan` and its `calc._PlanCache`, for plan
  constants such as the BaseCamp `_c_int(sum)`. Compute plan constants in Python
  (spec C10).
* `raise native.Unsupported("reason")` keeps the plan, or that scattered tile, on Python.
  Any other exception during compilation also leaves the plan on Python
  (`encode_error:<type>:...`). So does an int that does not fit its native field type
  (`int32`/`uint8`/...): the extension raises instead of truncating.

## Containers (ABI 4)

RandomAccessMemory, Frankenstein and Snapshot compile (`native._container`, `plan.h`
`ItemKind`). A RAM / Frankenstein record is `IK_CONTAINER`: the frame applies each part record
once, in order, whatever the entry's repeats, and Hourglass never reverses the parts. A
Snapshot record is `IK_REDIRECT`: its `nested[0]` record is applied `reps` times, or nothing
when the target has no TILE / WORD / SUBMISSION hook (Scissors included). Every part and
target gets a record of its **own**, because Python clones it with its container, so
`self_rec(c, r)` of a part is never a slot record, and `c.O->stickers` / `all_items` never
contain a part. A nested container part is not expanded again (spec C8). A hook that tests
container membership must get it from Python; Arrivals / Departures do so through their
extras (`native._frankenstein_extras`).

## v1 fallbacks the frame already handles (do not re-implement)

At compile time the frame falls back for:
* `dlc_ref` plans;
* unported or monkeypatched hooked classes;
* non-int or out-of-range values (int64 in Python, the field type in the extension);
* one stateful instance in two slots (`dup_stateful`);
* hook kinds that differ from the Python registries (`kinds:<cls>`);
* unknown state keys of a hooked class (`state:<cls>.<key>`).

Per call it falls back for:
* a scattered class on the path that changes variable letters (`native.VL_RELEVANT`);
* unsupported scattered templates;
* int64 overflow and `scale` out of range;
* multi-word words;
* paths longer than 64 tiles;
* an unknown slot order (Capybara) once 512 orders are compiled.

## Checking your batch

```
powershell -ExecutionPolicy Bypass -File native\build.ps1 -Name bN
$env:PYTHONPATH = "$PWD\native\build\bN\pkg"; $env:CWS_REQUIRE_NATIVE = "1"
.venv\Scripts\python.exe -m pytest tests/engine/test_native_parity.py tests/engine/test_native_bN.py -q
.venv\Scripts\python.exe scripts/native_parity.py <recorded .pkl ...> --live --bench   # all recorded calls
```

`scripts/native_parity.py` prints:
* the native coverage;
* the fallback rate per reason (the first unported class per plan, e.g. `unported:Bicycle`);
* the list of still-unported hooked classes;
* mismatches, which must be **0**;
* with `--bench`, the time per call: warm (compiled plans cached), and cold, where each
  plan's caches are dropped first, so native pays its compile (about 150 us per plan).

The recordings used so far are `hp2/calls.pkl` and `hotpath/work.pkl` from the hot-path
work. The committed sample is `tests/fixtures/native/score_calls_sample.pkl.xz`; regenerate
it with `--make-fixture` once more batches land, so that it covers them.

In `test_native_bN.py`:
1. Build plans with the builders in `test_native_parity.py` (`plan_of`, `gt`, `item`; import
   them) and compare them with `check(plan, path)`. That function asserts that native equals
   `_score_fast` and `_score_ref`, and that `score_fast_value` agrees.
2. Cover every branch of every hook, including ±inf (big `var`), negative values, zero
   multipliers, repeats (Overhand / Human Boy on a stamp), Hourglass, and the
   nondeterministic flag where your hooks set it.
3. Fuzz: `F.fuzz(seed, plans, paths_per_plan, classes=sorted(YOUR_CLASSES | BATCH1))` must
   return `bad == []`. Always pass a **fixed** class list, never `F.native_classes()`. That
   list grows as other batches land, which would change your random stream and make your
   test depend on their encoders. Put `FIELD_GEN` entries for the exported fields your
   classes read in `native_fuzz_bN.py`.
4. Assert that `native.compile_reason(plan) is None` for a plan holding each of your classes,
   so that you know the class really runs natively.

Python `_score_fast` and `_score_ref` can themselves disagree in a corner: the path-item
wobbly memo (spec C12). (Negative Overhand used to be one; `_score_fast` now adds
`max(0, overhand)` repeats like `_score_ref`.)

Native follows `_score_fast`. Pass `ref=False` to `check` in that case.
