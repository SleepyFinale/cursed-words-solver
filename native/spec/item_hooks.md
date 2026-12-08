# Item scoring hooks — C++ port spec

Scope: every scoring hook registered by `cursed_words_solver/engine/items.py` and
`cursed_words_solver/engine/dlc_items.py`, as they run inside the fast scorer
`calc._score_fast` (`calc.py:1753`). The spec covers the hook ABI, the shared helpers, a catalogue
of each hook, the usage measured on the PPO training workload, and six porting batches.

Citations are `file:line`. Paths are relative to `cursed_words_solver/engine/` unless they start
with another directory.

---

## 0. TL;DR for the porting lead

* There are **128 base hooks** (`items.py`: 91 word, 36 tile, 1 submission) and **115 DLC hooks**
  (`dlc_items.py`: 71 word, 37 tile, 7 submission). There are also two whole-`ApplyItemToScore`
  replacements: Scissors (`items.py:1234`) and LiterarySaga (`dlc_items.py:1223`).
* **No DLC hook ever runs on the fast path.** Every DLC hook class is in
  `dlc_rules.NEW_ITEM_CLASSES` (`dlc_rules.py:68`, checked: no overlap or omission). Any plan that
  holds one has `dlc_ref=True` (`calc.py:777-783`), and `_score_fast` hands it to `_score_ref`
  (`calc.py:1755`). The training sim has no DLC port yet. In the measurement **0 of 1,107,387**
  score calls took the reference path. So the C++ v1 ports the base hooks and leaves DLC plans on
  the Python fallback (batch 7, deferred).
* Measured on the training workload (6 full PPO runs, 637 env steps, 1,738 `plan.score` calls per
  step): **54 distinct hooked classes** occurred. A plan can stay native only when *all* of its
  hooks are ported, so coverage is counted on the joint set of hooked classes per call. The top 28
  classes cover 90% of calls, 47 cover 99%, and all 54 cover 100% (§4.3).
* Batches B1–B5 together cover 99.1% of calls and B6 adds the last 0.9% (§5). B3, which covers
  curse types and cursed tiles, is the hottest: JackOLantern runs in 58% of calls, Broom 43%,
  Oden 27%. B1 (local tile hooks) holds MysteriousAmulet, which runs in 63% of calls.
* No hook result in the sample was `inf` and none was nondeterministic, but parity tests must
  still exercise both (§6).

---

## 1. Where hooks run (fast path), and the step model

### 1.1 Data model the hooks mutate

* `Step` (`state.py:21`) has `ts` (per-path-position tile scores: a ScorePacket, either an int64 or
  ±inf), `money:int`, `consumables:int` (occupied rack slots, at most 10), and
  `wb: WordBonus|None` (`state.py:12`: `value:int`, `mult:bool`). `item`, `note` and `float_mult`
  are only for the trace. `float_mult` is read only by the mask probe (`calc.py:1559`), so C++ can
  drop it.
* `Step.next()` (`state.py:32`) copies `ts`, `money` and `consumables` and starts with a fresh
  `wb=None`. The fast path inlines this as `Step(list(prev.ts), prev.money, prev.consumables)`
  (`calc.py:1934`, `calc.py:1737`).
* `_mult(step, p)` sets `step.wb = WordBonus(p, True)` and `_add(step, v)` sets
  `WordBonus(v, False)` (`items.py:90-95`). **The last assignment in a step wins.** Every base item
  applies at most one wb per step.
* `_tmul(step,i,f)` is `ts[i] = P.mul(ts[i], f)` and `_tadd(step,i,a)` is
  `ts[i] = P.add(ts[i], a)` (`items.py:98-103`). The ScorePacket ops are in `packet.py`: `add` at
  `:32`, `mul` at `:50` (`inf*0=0`, checked int64 that overflows to ±inf), `div` at `:65`, `scale`
  at `:80`.
* Final score (`calc.py:1679`, same as `final_score` at `calc.py:1325`): sum the last step's `ts`
  with `P.add`, then fold every step's `wb` **in step order**. A mult bonus does
  `total = div(mul(total, v), 100)` (truncating). An add bonus does `total = add(total, v)`. Hooks
  only produce `ts`, `money`, `consumables` and `wb`. The fold belongs to the core-scorer spec.

### 1.2 Per-item application on the fast path

* For each resolved item entry and each repeat, `_score_fast` (`calc.py:1932-1946`) does this:
  `step = copy(prev)`. If there is a tile hook, it runs `for i in range(n): th(target, step, i,
  ctx)`; for a hook in `LOCAL_TILE_HOOKS` it runs only where `mask[path[i]]`. If there is a word
  hook, it runs `wh(target, step, ctx)` next. Then it appends the step. **The tile hook and the
  word hook share one step.** Only ErrorItem has both in the base game.
* Per-call (cloned) instances go through `_apply_dyn` (`calc.py:1713`). It builds the same
  tile+word step, then **a separate step for a submission hook** (`calc.py:1745-1750`). Plans with
  a submission-hook class always take this route (`_resolve` returns `"dyn"`, `calc.py:1584`). The
  only base submission hook is GoldenRecord.
* Scissors (`items.py:1234`) emits one step per pair, each with `wb = (var+100, mult)`. With no
  pairs it emits a single blank step (`prev.next()`, no wb). Scissors ignores tile and word hooks.
* Snapshot uses `target = inst.nested[0]` and runs the target class's hooks with the *target*
  instance (`calc.py:1208-1211`, `calc.py:1575-1578`). RandomAccessMemory and Frankenstein apply
  each nested part through `_apply_dyn` (`calc.py:1919-1922`). **Recommendation:** in v1, a plan
  holding RandomAccessMemory, Frankenstein, Snapshot or IceCube falls back to Python. None appeared
  in the training sample.
* Repeats: Human Boy favourite stamps and Overhand repeat a stamp `reps` times
  (`calc.py:1642-1646`). Each repeat is a new step that runs the hooks on **the same instance
  object**, so a stateful counter accumulates across repeats within one call (Ruler, Bicycle,
  ErrorItem and others).
* `hourglass_odd` reverses the item order (`calc.py:1915-1916`). That is core-scorer work; hooks
  are not affected.
* The default item order is: scattered items on the path (in path order), then the pin, the
  stickers and the stamps (`calc.py:1886-1914`, `_order_template` at `calc.py:1595`).

### 1.3 Per-call item state (cloning)

* `_STATEFUL` (`calc.py:1307-1313`) lists the classes whose hooks mutate `inst.state`. Base:
  Bicycle, BirthdayCake, MovieCamera, Neapolitan, MichaelsBook, MutatingDNA, Ruler, ErrorItem,
  MushroomUpgrade, NestEgg. DLC: Owl, Gloves, MagicBeans, Basket, FrostBite, InfiniteLoop,
  Stopwatch, LifeBelt, LucrativeInvestment, Horoscope, DeadBattery.
* These classes and every item with `nested` are cloned **once per score call**
  (`calc.py:1829-1836`, `ItemInst.clone` at `model.py:394`; `letter_counts` is deep-copied). The
  clone's state is seeded from the plan's item state and dropped at the end of the call.
* C++: each call copies the plan's per-instance mutable state (a few scalars, plus the DNA map) into
  a scratch struct, and the hooks mutate that scratch. Only `score` and `nondeterministic` are
  returned, so `final_states` (`calc.py:1966-1974`) is not needed.
* Non-stateful items are shared and must never be written. That is an invariant, not a rule to
  port.

### 1.4 Ctx fields the hooks read on the fast path (`calc.py:1840-1854`, template at `calc.py:1505`)

| field | fast-path value | constant per plan? |
|---|---|---|
| `tiles` | grid tiles at `path` (path order); `all_tiles` is the same list (`state.py:87`) | per call |
| `sels[i]` | `Selection` (`model.py:344`): `method` (normal/chess_take/en_passant), `move_distance`, `wobbly` | per call, from core |
| `cursed[i]` | `_TileRec.cursed` = `glyph != letter or suit != none or vl` (`calc.py:1470`) | per grid tile |
| `variable_letter[i]` | `_TileRec.vl` = `plan.variable_letter(t)` (`calc.py:1469`) | per grid tile |
| `words` | `word.lower().split()` (`calc.py:1818`) | per call |
| `stickers`, `stamps`, `character_item` | slot lists (stateful items cloned) | per call (clones) |
| `grid` | `width`, `height`, `available` (tiles not in the void), `adjacent()` | plan |
| `prev_words` | `plan.prev_words` (`HistWord`, `state.py:38`) | plan |
| `grid_number` | `plan.grid_number` | plan |
| `grid_data_number` | `pc.gdn` (0 on Michael's finale, else `grid_number`; `calc.py:1489-1490`) | plan |
| `hungry_snake`, `martini` (= `plan.martini_all`), `cursed_bosses_defeated`, `challenges` | plan scalars | plan |
| `nondeterministic` | in/out flag; also set by glitch tiles on the path (`calc.py:1851`) | per call |

`ctx.all_items()` (`state.py:127`) returns the pin, then non-None stickers, then non-None stamps.
Under the `PlayingFavourites` challenge it returns a reduced set instead (`state.py:135-146`). That
case is rare, so C++ can fall back on it. `ctx.last_prev_word()` (`state.py:154`) is the last
`prev_words` entry with `skipped == False`.

### 1.5 Fast-path-only hook variants and masks

* `FAST_HOOKS` (`items.py:1379-1384`) swaps in variants of DustyCoffin, FireExtinguisher,
  YellowGlasses and MapleLeaf that compute the same thing using per-plan precompute
  (`items.py:1316-1376`). C++ only needs the arithmetic, which is identical to the reference ports.
* `LOCAL_TILE_HOOKS` (`items.py:1265-1269`): Abacus, ArtistsPalette, CelestialBody, DeepSeaHorror,
  EightBall, ElectricGuitar, FishCake, GlassOfMilk, LabCoat, MahjongRedDragon, Moai,
  MysteriousAmulet, Queen, QueenOfSpades, SequoiaSapling, SlySpy, Stilton, WadOfCash.
  * The effect of each of these on `ts[i]` depends only on `(item, grid tile)`. `_hook_mask`
    (`calc.py:1538`) probes each grid tile and skips the tiles where the hook cannot act.
  * **C++ recommendation:** precompute, per (item instance, grid tile), one op from
    `{NONE, ADD k, MUL k}`. The tile hook then becomes a table lookup.
  * Stiletto (`SCALE f`) and NumbersGiraffe (`MUL i+1`, which depends on the path position) are not
    in the set. Both are still trivial.

### 1.6 Tile predicates used everywhere (`model.py`)

* `is_type(tt)` (`model.py:202`): true if `tile_type == tt`. A purple tile also matches red and
  blue. `extra_types` (Handbag) also counts, but only on DLC plans, so it is always empty on the
  fast path. `is_type(NORMAL)` is false for purple.
* `is_number()` is glyph ∈ {number, fraction} (`model.py:248`). `is_blank()` is glyph blank
  (`:251`). `is_chess()` is glyph chess (`:254`).
* `srep` (`model.py:258`) is the string identity used for equality, grouping and the
  vowel/consonant tests. **Intern it per plan**: `srep_id[grid tile]`. Precompute these per-tile
  flags:
  * `srep in VOWELS` (`model.py:133`: "aeiou") and `srep in CONSONANTS` (`model.py:134`).
  * `letter_index` = `LETTERS.index(srep)` if srep is in "a..z", else -1 (`model.py:132`).
  * `srep in "abcdefg"`, `srep in "vwxyz"`, `srep == "q"`, `srep in {"j","q","k"}`.
  * The srep of a number tile is `str(number)`; a fraction is `<frac:a/b>`; a non-joker card falls
    through to `letter`.
* `curse_types(vl)` (`model.py:308`), as a **bitmask**:
  * `Card` if `suit != none or glyph == bespoke_card`;
  * then one glyph bit: Chess, Currency, Arrow, Number (number or fraction), Blank,
    ScatteredItem, or the DLC glyphs;
  * then `Wobbly` if `vl`.
  * The selection form `_selection_curse_types` (`items.py:118-123`, memoised at `items.py:131`)
    also adds `Wobbly` when `sels[i].wobbly`. Precompute the per-grid-tile base mask; per call the
    mask is `base | (Wobbly if vl or sel.wobbly)`. Ordering matters to no hook: all of them use set
    semantics.
* `_is_take(ctx,i)` is `sels[i].method in {chess_take, en_passant}` (`items.py:114`). Dagger alone
  uses `method == chess_take` only (`items.py:742`).
* `_cursed(ctx,i,lst)` (`items.py:146`) is `ctx.cursed[i]` on the fast path. The `_vl_pathdep`
  branch needs EvilMonkey, Bagel or MolluscShell, all DLC, so it never applies.
* `_distinct_colours(tiles)` (`items.py:106`) is the set of distinct raw `tile_type`s other than
  `normal`. **It uses raw `tile_type`, not `is_type`.** Purple counts once as purple.
* `grid.adjacent(t, wrap)` (`model.py:701`):
  * The 8-neighbourhood by (x, y), skipping `in_void`, deduplicated by idx, in the order
    `dx` = -1, 0, 1 then `dy` = -1, 0, 1. Order does not matter to any base hook.
  * If `wrap` is set and `x == 0` (or `x == width-1`), it also adds column `width-1` (or `0`) at
    `dy` ∈ {-1, 0, 1}, **without** the void filter, deduplicated.
  * Edge case: on a 1-wide grid, the wrap branch adds the tile itself.
  * `wrap = ctx.hungry_snake or any(path tile is the scattered item "hungry_snake")`
    (`items.py:427`, `items.py:454`).
* `are_adjacent(a,b)` (`model.py:728`): `|dx| <= 1 and |dy| <= 1` and not the same cell. It never
  wraps.
* `ItemInst.var(i)` is `variables[i]`, or 0 when out of range (`model.py:388`).
  `level(i)` is `levels[i]`, or **1** when out of range (`model.py:391`). The colour argument is
  `inst.colours[0]` if the item has colours, else the per-hook default listed below.

### 1.7 Float32 helpers (exactness)

* `P.round_to_int(v)` (`packet.py:92`) is `int(round(float(np.float32(v))))`: round half to even,
  applied to the float32 value. In C++: `(int64)std::nearbyint((double)(float)v)` with the default
  rounding mode.
* `P.scale(a, f)` (`packet.py:80`): if `a` is ±inf, return `a`. Otherwise compute
  `(double)(float)a * (double)(float)f`, round half to even, and return it **unclamped**. A Python
  int can exceed int64 here; see the risks in §6.
* `fraction_float()` (`model.py:299`) is `(double)a / (double)b`, or 0 when b == 0. Hooks then cast
  it to float32.
* Hooks that use float32 arithmetic: BirthdayCake, Brain, Cartwheeler, MirrorBall (Banana),
  Stiletto. DLC: HotDog, Raven, Sloth, Duck, Weightlifter, and the dice `_chance` helpers. Compile
  them with strict IEEE float: no `-ffast-math` or `/fp:fast`, SSE only, `FLT_EVAL_METHOD == 0`.
  Make each `np.float32` op one `float` op.

---

## 2. Base hook catalogue (`items.py`)

Legend:
* **Kind**: T = tile (`fn(inst, step, i, ctx)`), W = word, S = submission.
* **Reads**: `t` = `tiles[i]` for a T hook. Path aggregates are spelled out.
* **Writes**: `ts[i]`, `wb`, `money` or `cons` (consumables).
* **State**: `st.x` = `inst.state["x"]`. "plan" = constant per plan, precomputable.
* **Pure**: Y means the hook has no side effects beyond `step`/`ctx.nondeterministic` and does not
  depend on prior calls. "S" means it mutates per-call item state (an `_STATEFUL` clone).
* **Diff**: t = trivial, m = medium, h = hard.

### 2.1 Tile hooks

| Class (in-game) | Line | Kind | Reads | Arithmetic / effect | State / deps | Pure | Diff |
|---|---|---|---|---|---|---|---|
| Abacus | items.py:168 | T (local) | t.glyph, t.tile_type | if `is_number(t) and not is_type(NORMAL)`: `ts[i] += var(1)` | — | Y | t |
| AlembicFlask | items.py:175 | T | tiles[i-1], tiles[i], tiles[i+1] glyph | if `t` is a number and (prev is a number, **or else** next is a number): `ts[i] += var()` (added once) | — | Y | t |
| ArtistsPalette | items.py:195 | T (local) | t.tile_type | `not is_type(NORMAL)`: `ts[i] += var()` | — | Y | t |
| Builder | items.py:201 | T | t.was_consumable; count of `was_consumable` on the path | if `t.was_consumable` and `n >= 2`: `ts[i] *= n` | — | Y | t |
| BunchOfGrapes (Bubble Tea) | items.py:209 | T | `n` = path tiles with `srep == t.srep` (t itself included) | `n >= 2`: `ts[i] *= n` | — | Y | t |
| CelestialBody | items.py:217 | T (local) | t.suit | `suit != none`: `ts[i] += var()` | — | Y | t |
| Cocktail | items.py:223 | T | raw tile_type of the path | `var() >= 1` and `i` is the **first** path index whose raw `tile_type == t.tile_type` (normal counts too): `ts[i] *= var()` | — | Y | t |
| DeepSeaHorror | items.py:244 | T (local) | is_type(colour, default void) | `ts[i] += var()` | colours | Y | t |
| EightBall (Magic 8 Ball) | items.py:250 | T (local) | t.glyph, t.piece | chess and `piece == st.selected_piece`: `ts[i] += var()` | st.selected_piece (str or None) | Y | t |
| ElectricGuitar | items.py:258 | T (local) | is_type(colour, default red), srep ∈ a..g | `ts[i] += var()` | colours | Y | t |
| ErrorItem | items.py:265 | T (+W, §2.2) | colour default glitch: hit = `t.was_glitch` if the colour is glitch, else `is_type(colour)` | on a hit: `st.glitch_used += 1`, `ctx.nondeterministic = True` | **S**: glitch_used (accumulates over tiles and repeats) | S | m |
| FishCake | items.py:275 | T (local) | is_type(colour, default shiny) | `var() >= 1`: `ts[i] *= var()` | colours | Y | t |
| GlassOfMilk | items.py:281 | T (local) | glyph blank | `ts[i] += var()` | — | Y | t |
| JollyRoger | items.py:287 | T | sels[0..i] | if no take at any j < i and a take at i: `cons = min(10, cons+1)`, so only the first take on the path counts | — | Y | t |
| Kangaroo | items.py:296 | T | t.glyph, t.piece, `sels[i+1].move_distance` | `i+1 < len(sels)`, chess, piece ∈ {bishop, rook}: `ts[i] += sels[i+1].move_distance * var()` | the move_distance comes from the core's chess selection (`calc.py:1709-1710`) | Y | t (needs sels) |
| LabCoat | items.py:303 | T (local) | is_number | `ts[i] *= var()` (var can be 0, and inf*0 = 0) | — | Y | t |
| MahjongRedDragon | items.py:309 | T (local) | t.was_consumable | `ts[i] *= var(1)` | — | Y | t |
| MapleLeaf | items.py:315 (fast :1356) | T | the first `limit = var()` path tiles with `is_type(colour, default red)` | `limit >= 1` and `i` is among them: `ts[i] *= 3` | colours | Y | t |
| Moai | items.py:331 | T (local) | cursed[i], is_type(NORMAL) | `ts[i] += var()` | cursed (plan) | Y | t |
| MushroomUpgrade | items.py:337 | T | is_type(colour, default red) | `st.red_count += 1`. **No score effect** (there is no word hook) | S | S | t (no-op for the score) |
| MutatingDNA | items.py:343 | T | srep; map `st.letter_counts` (srep → int) | if `srep` is in the map: `ts[i] += counts[srep]` and `counts[srep] += 1`; else `counts[srep] = 1`. Order-dependent along the path. | **S**: dict seeded from extras (`calc.py:199-204`). Intern its keys to srep ids; drop keys that are not grid sreps | S | m |
| MysteriousAmulet | items.py:354 | T (local) | cursed[i] | `ts[i] += var()` | cursed (plan) | Y | t |
| NestEgg | items.py:360 | T | is_type(colour, default blue) | `st.blue_used += 1`. **No score effect** | S | S | t (no-op) |
| NumbersGiraffe (Giraffe) | items.py:366 | T | is_number | `ts[i] *= (i+1)` (path position, 1-based) | — | Y | t |
| PokerFace | items.py:372 | T | **tiles[0] only** | `t0.suit != none` and `t0.glyph` ∈ {letter, chess, bespoke_card}, and face = (joker suit, or `srep` ∈ {j,q,k}, or chess queen/king): `wb = mult(var()*100)`. Rewrites the same wb on every i. | — | Y | t |
| Queen (Queenie) | items.py:383 | T (local) | srep == "q" | `ts[i] *= 5` | — | Y | t |
| QueenOfSpades (Down Under) | items.py:389 | T (local) | — | `var() != 1`: `ts[i] *= var()` (every tile) | — | Y | t |
| SequoiaSapling | items.py:395 | T (local) | srep ∈ VOWELS | `ts[i] += var()` | — | Y | t |
| SlySpy | items.py:401 | T (local) | srep ∈ CONSONANTS | `ts[i] *= var()` | — | Y | t |
| Stiletto | items.py:407 | T | is_type(colour, default red) | `ts[i] = P.scale(ts[i], float(f32(gdn) / f32(2)))` | grid_data_number (plan) | Y | t (float) |
| Stilton | items.py:414 | T (local) | is_type(colour, default blue) | `ts[i] += var()` | colours | Y | t |
| Sushi | items.py:420 | T | t, `grid.adjacent(t, wrap)` raw tile_type | `var() >= 1`, `is_type(NORMAL)`, and ≥2 distinct non-normal raw `tile_type`s among the neighbours: `ts[i] *= var()` | grid (plan); wrap | Y | m (adjacency) |
| Telescope | items.py:436 | T | is_type(colour, default red) for `tiles[0..i]`; `prev_words` (**all**, skipped words included) | if t matches: `count` = matches in `tiles[:i+1]`, plus, for each prev word, the number of its `tile_types` equal to the colour (purple counts for red and blue), or `red_count` when `tile_types` is empty (a legacy export, whatever the colour) → `ts[i] += var()*count` | prev_words (plan) | Y | m |
| Tombstone | items.py:451 | T | `grid.adjacent(t, wrap)`, is_type(colour, default void) | `n` = matching neighbours; `n > 0`: `ts[i] += n*var()` | grid; wrap | Y | m |
| WadOfCash | items.py:460 | T (local) | glyph currency | `var(1) > 0`: `ts[i] += var(1)` | — | Y | t |
| Zebra | items.py:466 | T | sels[i+1] | `i+1 < n` and `_is_take(i+1)`: `ts[i] *= var()` | — | Y | t |

### 2.2 Word hooks

Unless stated otherwise, "tiles" means the whole path (n ≥ 1 on the fast path, since search never
scores empty paths). Many hooks return early when `not ctx.tiles`. Keep those guards.

| Class (in-game) | Line | Reads | Effect | State | Pure | Diff |
|---|---|---|---|---|---|---|
| Ambulance | items.py:184 | `t.value` (export GetValue, **not ts**) of the path tiles, summed with P.add | `not (total >= 0)` (so negative, or −inf): `mult(var()*100)` | — | Y | t |
| Arrivals | items.py:482 | slot of `inst` in `ctx.stickers` **by identity** | slot 0: `mult(var())` (a percent, not ×100); else if slot 0 is a Frankenstein whose `nested` contains `inst` (dataclass `==`): `mult(var())` | slot index (plan) | Y | t (fall back on containers) |
| Avocado | items.py:502 | st.mushy | `mult(-200 if mushy else 200)`, unconditional | st.mushy (bool) | Y | t |
| Axe | items.py:507 | n | `0 < n <= 3`: `mult(var())` | — | Y | t |
| BabyBottle | items.py:513 | count of glyph blank | `== 2`: `mult(var())` | — | Y | t |
| BarOfSoap | items.py:519 | `_distinct_colours` | `cons = min(10, cons + k)` | — | Y | t |
| BaseCamp | items.py:525 | `t.value` of `grid.available`, summed with P.add | `add(var() * _c_int(total))`, where `_c_int` (`items.py:535`) is the low 32 bits sign-extended, or 0 if inf | **plan constant**: precompute | Y | t |
| BentoBox | items.py:543 | `last_prev_word().first_srep`, `tiles[0].srep` | `prev` exists, `first_srep != ""`, and equal: `mult(150)` | prev_words | Y | t |
| Bicycle | items.py:552 | count of `suit != none` | `st.bonus += var(1)*count`; `bonus > 0`: `add(bonus)` | **S** st.bonus (int) | S | t |
| BirthdayCake | items.py:562 | number/fraction tiles | `best = max f32(value)` (init −1000f; fraction → `f32(fraction_float)`, number → `f32(number or 0)`). `bonus = f32(st.bonus)`; if `best != −1000f`: `bonus = bonus + best*f32(var())` (f32 ops). Store `st.bonus`; `bonus != 0`: `add(round_to_int(bonus))` | **S** st.bonus (float) | S | m (f32) |
| BlessingOfTheFairies | items.py:581 | cursed_bosses_defeated | `mult(100 + 50*k)`, unconditional | plan | Y | t |
| Blueberries | items.py:586 | tiles[-1] is_type(colour, default blue) | `mult(100*var())` | — | Y | t |
| Bone | items.py:592 | n | `n > 0`: `mult(var())` | — | Y | t |
| Boomerang | items.py:598 | first/last is_number | n == 1 and t0 is a number, or n > 1 and first and last are numbers: `mult(100*var())` | — | Y | t |
| Brain | items.py:609 | number/fraction tiles | `total` = f32 sum (as in BirthdayCake); `total >= 7`: `mult(var())` | — | Y | t (f32) |
| Broom | items.py:622 | curse masks of sel 0 and sel n−1 | `n >= 2`, both masks nonzero, and the masks differ: `mult(var())` | curse masks | Y | t |
| Burrito | items.py:632 | `ctx.stickers` (not stamps), path scattered items | `total` = Σ `level(0)` over non-None stickers `s is not inst` with `levels` nonempty, plus Σ `level(0)` over path scattered items (`make_item(slug, item_level)`, `items.py:155`) with levels and `t.idx != inst.scatter_idx`; `total > 0`: `mult(100 + var()*total)` | plan + path | Y | m |
| Cartwheeler | items.py:643 | n | `num` = f32 1, multiplied by f32(−1.1) n times; `mult(round_to_int(num*100f))` | — | Y | t (f32) |
| ChequeredFlag | items.py:651 | grid_number | `== 1`: `mult(var()*100)` | plan | Y | t |
| CherryPie | items.py:657 | count is_type(colour, default red) | `>= 3`: `mult(100*var())` | — | Y | t |
| Chick | items.py:664 | stickers, path scattered | `n` = stickers with levels and `level(0) == 1` (**self included**), plus scattered with exactly one level equal to 1; `n > 0`: `mult(100 + 20n)` | plan + path | Y | m |
| Chips | items.py:674 | last_prev_word, tiles[0] | t0 glyph letter, `prev.first_is_letter`, both sreps in a..z, and `idx(t0) > idx(prev)`: `mult(var())` | prev_words | Y | t |
| CircusTent | items.py:685 | colours, default [blue, red, normal] | n > 0 and, for each of the first 3 colours, some tile `is_type(c)`: `mult(var())` | colours | Y | t |
| ClapperBoard | items.py:692 | sels | number of takes `> 1`: `mult(var()*100)` | — | Y | t |
| CoinPurse (Piggy Bank) | items.py:698 | st.count | n > 0 and count != 0: `mult(100 + 3*count)` | st (plan) | Y | t |
| ConfettiItem | items.py:705 | `_distinct_colours` | `>= 5`: `mult(100*var())` | — | Y | t |
| CreakyChair | items.py:711 | OR of all sel curse masks | popcount `>= 3`: `mult(100*var())` | — | Y | t |
| CreditCard | items.py:720 | step.money | `> 0`: `add(money*var())` | — | Y | t |
| CrystalBall | items.py:726 | st.chosen_curse (a name, `calc.py:232-237`) | if any sel's curse mask has that bit: `add(var())`. An unknown name never matches | st (plan) | Y | t |
| Dagger | items.py:737 | sels (`method == chess_take` only), chess king | `n > 0`: `add(var()*n)` | — | Y | t |
| Dango | items.py:748 | `_distinct_colours` k | `k != 1`: `mult(100*k)`, so **k = 0 multiplies by 0** | — | Y | t |
| Dartboard | items.py:232 | Σ `t.value` (P.add) | `st.target_number` set and `total == target`: `add(var())` | st (plan) | Y | t |
| Departures | items.py:492 | slot of inst in stickers | slot 4, or a Frankenstein at slot 4 containing inst: `add(var())` | plan | Y | t |
| Dove | items.py:755 | chess tiles, `white` | chess tiles exist and #white == #black: `money += #chess` | — | Y | t |
| DustyCoffin | items.py:762 (fast :1316) | path sreps; `grid.available` | `n = #{available tiles with is_type(colour, default void) and srep ∉ path sreps}`. Fast form: `total − Σ_{distinct path srep r} cnt[r]`. `n > 0`: `add(var()*n)` | plan precompute | Y | t |
| Egg | items.py:771 | tiles[0].srep ∈ VOWELS | `mult(var())` | — | Y | t |
| EmptyJar | items.py:777 | step.money | `money <= 0`: `mult(200)` (no n check) | — | Y | t |
| ErrorItem | items.py:783 | st.glitch_used (from its own tile hook, same step), st.broken | n > 0, not broken, `used > 0`: `mult(100*(used+1))` | **S** | S | m |
| FerrisWheel | items.py:790 | first/last raw tile_type | both `!is_type(NORMAL)` and raw types differ: `mult(var())` | — | Y | t |
| FireExtinguisher | items.py:799 (fast :1331) | available is_type(colour, default red), excluding path tiles | `n > 0`: `add(n*var())` (fast: `total − |path ∩ set|`) | plan precompute | Y | t |
| Footprints | items.py:808 | `are_adjacent` on consecutive pairs | jumps (non-adjacent pairs) `>= 3`: `mult(var()*100)` | — | Y | t |
| FullBattery | items.py:818 | all is_number | `mult(100*n)` | — | Y | t |
| Giraffe (Slide) | items.py:824 | `get_straight(tiles, 3 if martini else 5)` (§3) | `add(var())` | martini (plan) | Y | h (poker) |
| GraduationCap | items.py:836 | n | `add(var()*n)` | — | Y | t |
| HamSandwich | items.py:842 | first/last srep | n == 1 or equal: `add(var())` | — | Y | t |
| Hanafuda | items.py:851 | `level(0)` → x = 2/3/4; `get_x_of_a_kind(x)`; available suited tiles not on the path | `n > 0`: `add(n*var())` | plan + path | Y | m |
| HeadInTheClouds | items.py:863 | consecutive adjacency | n > 0 and no adjacent consecutive pair: `mult(150)` | — | Y | t |
| HeartOnFire | items.py:874 | longest run of is_type(colour, default red) | `best != 1`: `mult(100*best)`, so **best = 0 multiplies by 0** | — | Y | t |
| HiVisJacket | items.py:889 | step.consumables | `> 0`: `mult(100 + var()*cons)`, then `cons -= 1` | — | Y | t |
| HungryHippo | items.py:896 | — | `add(var())`, unconditional | — | Y | t |
| JackOLantern | items.py:901 | `cursed[i]` | any: `money += var()` | cursed (plan) | Y | t |
| JigsawPiece | items.py:907 | Σ **step.ts** (current) with P.add | `== 0`: `add(var())` | — | Y | t |
| Kadomatsu | items.py:916 | `get_x_of_a_kind(3)` | `add(var())` | — | Y | m |
| LasVegas | items.py:922 | suits: jokers count J, distinct non-joker suits S | n > 0 and `S + J >= min(var(), 4)`: `mult(100*var())` | — | Y | t |
| Limnophila | items.py:932 | as Chips | `idx(t0) − idx(prev) == 1`: `mult(150)` | prev_words | Y | t |
| Lollipop | items.py:943 | st.bonus | `!= 0`: `add(bonus)` | st (plan) | Y | t |
| LuckyDice | items.py:950 | st.dice_number | n > 0 and target set: the first number-glyph tile with `number == target` gives `add(var())`; else the first dice tile (DLC) | st (plan) | Y | t |
| LuckyScarf | items.py:965 | first and last is_type(colour, default red) | `mult(100*var())` | — | Y | t |
| MichaelsBook | items.py:972 | `st.current_word`, `ctx.words` | if current is non-empty and in words: `st.count += 1`; `count != 0`: `add(count*30)` | **S** | S | t |
| MirrorBall (Banana) | items.py:982 | srep counts, in order of first appearance | `num` = f32 1; for each group with count ≥ 3: `num *= f32(c)/f32(2)` (f32 division, then f32 multiply; first-appearance order); `num > 1`: `mult(round_to_int(num*100f))` | — | Y | m (f32 order) |
| MischievousImp | items.py:995 | cursed | n > 0 and all cursed: `mult(100*var())` | cursed | Y | t |
| MovieCamera | items.py:1001 | takes; `CHESS_VALUES[t.piece]` (`model.py:130`) | for the first `var()` takes (`_is_take`), in path order: `bonus += value(piece of tiles[i])`; store `st.bonus`; `!= 0`: `add(bonus)` | **S** st.bonus | S | t |
| Neapolitan | items.py:1017 | `_distinct_colours` | `>= 3`: `st.count += 1`; `count != 0`: `mult(100 + 5*count)` | **S** | S | t |
| NewEruptingVolcano (Erupting Volcano) | items.py:1026 | n | `mult(150)` | — | Y | t |
| Newspaper | items.py:1032 | all is_type(NORMAL) | `mult(var())` (n = 0 also passes) | — | Y | t |
| Oden | items.py:1038 | OR of the curse masks, popcount k | `k != 1`: `mult(100*k)`, so **k = 0 multiplies by 0** | — | Y | t |
| Onigiri | items.py:1049 | n > 0 and all NORMAL | `add(var())` | — | Y | t |
| OrnateKey | items.py:1055 | no tile is NORMAL | `mult(var())` | — | Y | t |
| PairOfSocks | items.py:1061 | count is_type(colour, default blue) | `== 2`: `mult(var())` | — | Y | t |
| Parrot | items.py:1068 | all NORMAL; available non-NORMAL count | `n > 0`: `add(var()*n)` | plan const | Y | t |
| Peacock | items.py:1077 | `get_flush(tiles, 3 if martini or a path scattered item is "martini", else 5)` | `mult(100*var())` | plan + path | Y | m |
| Pear | items.py:1084 | `get_x_of_a_kind(2)` | `money += var()` | — | Y | m |
| PeasOfAPod | items.py:1090 | `get_x_of_a_kind(4)` | `mult(100*var())` | — | Y | m |
| Pneumonia | items.py:1096 | distinct letter-glyph vowel sreps | `k > 0`: `add(k*var())` | — | Y | t |
| PocketMoney | items.py:1103 | grid_number == 1, first is_number tile | number glyph: `money += number`; fraction: `money += numerator` | plan | Y | t |
| Postbox | items.py:1113 | cursed | n > 0 and none cursed: `mult(100*var())` | cursed | Y | t |
| Rainbow | items.py:1119 | `_distinct_colours` k | `k > 0`: `add(var(1)*k)` | — | Y | t |
| Ruler | items.py:1126 | jumps (as Footprints) | `st.distance += jumps`; `> 0`: `mult(100 + 2*distance)` | **S** | S | t |
| ShavedIce | items.py:1137 | st.freezes | n > 0: `mult(100 + 20*freezes)` | st | Y | t |
| SillyPuppy | items.py:1143 | `all_items()` excluding `inst` (identity), `info.animal`; path scattered animals with `t.idx != inst.scatter_idx` | `n >= 1`: `mult(100 + 25n)` | plan + path | Y | m |
| StampAlbum | items.py:1153 | Σ `info.cost` over `ctx.stamps` (self included); path scattered items with info and no components | `total > 0`: `add(var()*total)` | plan + path | Y | m |
| Steak | items.py:1163 | `all_items()` with rarity rare (self included), plus path scattered rare items | `n > 0`: `mult(100 + 25n)` | plan + path | Y | m |
| Sunflower | items.py:1173 | step.money | `> 0`: `mult(100 + var()*money)` | — | Y | t |
| SuperEight | items.py:1179 | takes | `n > 0`: `add(var(1)*n)` | — | Y | t |
| TileNinja | items.py:1186 | st.used | `mult(100 + 5*used)`, unconditional | st | Y | t |
| UnderConstruction | items.py:1191 | first and last was_consumable | `mult(var()*100)` | — | Y | t |
| WheezyVixen | items.py:1197 | tiles[0].srep ∈ v..z | `mult(var()*100)` | — | Y | t |
| WindChime | items.py:1203 | count of `suit != none` | `== 5`: `mult(var()*100)` | — | Y | t |
| Wrestlers | items.py:1209 | first/last suit | both suited and (different, or the first is a joker): `mult(var())` | — | Y | t |
| WrigglyWorm | items.py:1218 | n | `>= 10`: `mult(var())` | — | Y | t |
| YellowGlasses | items.py:1224 (fast :1342) | consecutive srep equality | any equal adjacent-in-path pair: `mult(var())` | — | Y | t |

### 2.3 Submission hook and whole-item replacement

| Class | Line | Effect | Diff |
|---|---|---|---|
| GoldenRecord | items.py:830 (S) | its own step after the tile/word step (`calc.py:1745`); `n > 0`: `cons = min(10, cons+1)` | t |
| Scissors | items.py:1234 | `pairs = max_distinct_pairs(tiles)` (§3). With 0 pairs, one blank step; else one step per pair with `wb = mult(var()+100)` | m |

### 2.4 Per-plan precompute that makes hooks cheap

These values are constant per plan:
* the per-tile op for local tile hooks;
* BaseCamp `_c_int(Σ available values)`;
* Parrot's non-normal available count;
* the DustyCoffin, FireExtinguisher and Hanafuda available-tile sets and counts;
* the Burrito, Chick, SillyPuppy, StampAlbum and Steak inventory parts;
* per grid tile, the scattered-catalog facts: `levels` / `level0` / `n_levels`, `info.animal`,
  `info.cost`, `rarity`, `n_components`, and `scatter_idx`;
* Telescope's prev-word count per colour;
* the per-tile srep-id flags and the curse base mask.

Per call, the only extra work is the path part.

---

## 3. Poker helpers (`poker.py`), as booleans

Hooks only test `is not None`, except Scissors, which needs a pair count. Definitions:
* `cards` = path tiles with suit ∉ {none, joker}, in path order.
* `J` = the number of joker-suit tiles (`poker.py:35`).

* **`get_x_of_a_kind(x)`** (`poker.py:227`): true iff `J >= x`, or the maximum count of `cards`
  that share one srep is at least `x − J`. The incremental loop returns as soon as
  `len(group) + J == x`, which is equivalent.
* **`get_flush(req)`** (`poker.py:204`, `_try_flush` at `:105`): true iff `J >= req`, or the
  maximum count of `cards` in one suit is at least `req − J`. The `len(cards)+J < req` guard is
  implied.
* **`get_straight(req)`** (`poker.py:212`): false if `len(cards)+J <= 1`. True if `J >= req`.
  Otherwise test `letters`, then `numbers`:
  * `letters` = cards with glyph letter, stably sorted by srep descending (`poker.py:48`; Python's
    `sorted(reverse=True)` is stable). Rank = `LETTERS.index(srep)`, or −1.
  * `numbers` = cards with glyph **number** only (fractions excluded), stably sorted by
    `int(number)` descending (`poker.py:52`). Rank = `int(number)`.
  * The test (`_straight_or_flush`, `poker.py:56-90`): if `len(X)+J < req`, false. If
    `J >= req` and X is non-empty, true. Otherwise true iff some start `s` in X has
    `#{k ∈ 1..req−1 : no card in X has rank rank(s)−k} <= J`. The suited branch implies the loose
    branch, so the loose missing-rank count decides the boolean.
* **`max_distinct_pairs`** (`poker.py:243`), as a count. 0 if `n < 2`. Otherwise:
  * group the non-joker suited tiles by key `glyph + "_" + srep`, in insertion order;
  * `P2` = the number of groups with ≥ 2 tiles (one pair each);
  * `S1` = the number of groups with exactly 1 tile;
  * `pairs = P2 + min(S1, J) + (J − min(S1, J)) // 2`.

---

## 4. Usage on the training workload

### 4.1 Method

* Script: `C:/Users/TheMi/AppData/Local/Temp/claude/a0015d6c088588bf/11a8822a-cb64-48b3-aad5-dc81405a05e4/scratchpad/spec_hooks/measure_hooks.py`.
  It calls the real `rl.play.play()` with:
  * `init_worker(effort=0.05, cheap=True)`;
  * policy `~/.cursed_words_solver/rl/ppo3g2/weights.pt`, `arrange=True`, `keyed=True`,
    temperature 1.
* Six full runs: BonesTheDog/6/71, SockHead/7/72, SamGambit/2/75, HayleyBayles/3/77, NinaNix/4/81,
  Octacles/5/82.
* The script wraps `EnginePlan.score` at class level. For each call it records the item classes in
  the plan (pin, stickers, stamps and nested items) plus the scattered items on the path. It also
  wraps every hook (keeping the `FAST_HOOKS` mapping) to count invocations. Raw data:
  `usage.json` and `usage2.txt` next to the script. Batch coverage: `batches.py`.
* Totals: **637 env steps, 1,107,387 score calls (1,738 per step)**. Of the 69 s wall time,
  23.0 s was spent in the scorer, a figure inflated by the hook wrappers.
  * Fast path: 100%. Reference fallback: 0.
  * Nondeterministic results: 0. Infinite scores: 0.
  * Path lengths 1–15, mode 10.
  * Items in a plan at call time: 7–11 for 91% of calls.
  * 0.7% of calls have no hooked item.

### 4.2 Per-class usage

"Present" means the class is in the plan; a leading `@` means a scattered tile on the scored path.
"Ran" means the hook actually executed in that call. Masked local tile hooks run only on tiles
where they can act. Invocations exceed calls because of repeats and per-tile calls.

| hook | ran in % of calls | invocations |
|---|---:|---:|
| tile:MysteriousAmulet | 62.8 | 7,570,915 |
| word:JackOLantern | 58.4 | 813,930 |
| word:Broom | 42.9 | 766,195 |
| word:Oden | 27.3 | 311,005 |
| tile:Kangaroo | 22.4 | 2,041,324 |
| word:CrystalBall | 17.3 | 191,321 |
| word:MischievousImp | 17.1 | 189,637 |
| word:Bicycle | 17.1 | 189,632 |
| tile:Abacus | 17.0 | 290,342 |
| word:SuperEight | 15.3 | 169,371 |
| word:GraduationCap | 14.4 | 159,370 |
| word:Ruler | 6.2 | 68,508 |
| word:Egg | 5.5 | 66,060 |
| tile:Moai | 4.3 | 123,025 |
| word:MichaelsBook | 3.7 | 40,993 |
| word:Arrivals | 2.6 | 28,301 |
| word:WheezyVixen | 2.3 | 25,532 |
| word:Footprints | 1.9 | 22,694 |
| tile:ArtistsPalette | 1.7 | 247,731 |
| word:LuckyDice | 1.6 | 17,595 |
| word:Parrot | 1.5 | 22,379 |
| word:Onigiri | 1.5 | 18,532 |
| word:Burrito | 1.4 | 19,839 |
| word:FerrisWheel | 1.3 | 14,830 |
| word:EmptyJar / YellowGlasses / Sushi(T) / Zebra(T) | 0.8–0.9 each | |
| Cocktail(T), MapleLeaf(T), GoldenRecord(S), ClapperBoard, BentoBox, CircusTent, OrnateKey, Telescope(T), DustyCoffin, Brain, NumbersGiraffe(T), HeartOnFire, Peacock, FireExtinguisher, QueenOfSpades(T), PairOfSocks, Kadomatsu, Chips, CreakyChair, PeasOfAPod | 0.2–0.7 each | |
| Newspaper, Pear, Dove, Stilton(T), ElectricGuitar(T), FishCake(T) | < 0.1 each | |

Hookless classes present in most calls: HauntedMirror 81.5%, CursedVHS 80.2%, HauntedHouse 61.1%,
Amphora 59.8%, Supervillain 55.8%, FoodPoisoning 42.1%, StampPadlock 27.7%, MilkyWay, Bucket,
Raccoon, Suitcase, SluggishZombie, Dancer, CarouselHorse, Backpack, GlobeTrotter, StormCloud and
others. They have **no scoring hook**. Any effect they have on the scorer comes from plan build,
selections or variable letters (for example CursedVHS, GlobeTrotter, HumanHands, Martini, FullMoon
and SpicyPepper in `calc.py`), which belongs to the core-scorer spec. For the hook table they are
no-ops.

### 4.3 Coverage: smallest class set that keeps plans native

The table counts the share of calls whose *every* hooked class is ported, adding classes greedily.

| # classes ported (greedy order) | calls fully native |
|---|---:|
| 0 | 0.7% |
| 4: Kangaroo, MysteriousAmulet, JackOLantern, Oden | 15.4% |
| 9: + Bicycle, Broom, GraduationCap, Abacus, CrystalBall | 54.3% |
| 14: + Egg, MichaelsBook, WheezyVixen, MischievousImp, SuperEight | 73.3% |
| 18: + Arrivals, Burrito, Moai, Ruler | 80.8% |
| 28: + Footprints, ArtistsPalette, LuckyDice, EmptyJar, YellowGlasses, Sushi, Parrot, FerrisWheel, Zebra, Onigiri | 90.4% |
| 38: + Cocktail, MapleLeaf, GoldenRecord, ClapperBoard, BentoBox, CircusTent, ElectricGuitar, Peacock, FireExtinguisher, Telescope | 96.1% |
| 47: + DustyCoffin, NumbersGiraffe, OrnateKey, PairOfSocks, Kadomatsu, Brain, HeartOnFire, CreakyChair, QueenOfSpades | 99.2% |
| 54: + Chips, PeasOfAPod, Stilton, Newspaper, Pear, Dove, FishCake | 100% |

Only 54 of the 128 base classes appeared in six runs, and the shop draws vary from run to run. **Port
all base hooks.** The ranking says what to do first and where to test hardest.

---

## 5. Porting batches (independent `.cpp` files)

Shared prerequisite: `hooks_common.h`, owned by one engineer and landed first. It contains:
* `Packet` (int64 + inf flag) with add/mul/div/scale matching `packet.py`;
* `StepState {Packet ts[16]; int money; int cons; bool has_wb; bool wb_mult; int64 wb_val;}`;
* the per-plan `TileFacts` (glyph and tile_type enums, `is_type` bitset with purple expansion,
  srep_id and the srep flags, number, fraction, piece, white, suit, value, was_consumable,
  was_glitch, x, y, in_void, cursed, vl, curse base mask, scattered-catalog facts);
* `ItemRec` (cls id, `var[]`, `level[]`, `colour0` or default, slot kind and index, scatter_idx,
  info facts, plan-state scalars) and a per-call `ItemScratch` for stateful counters;
* `CallCtx` (path idx[], sels[] {method, move_distance, wobbly}, words, prev-word summary,
  plan scalars, `nondet&`);
* the helpers `mult`, `add`, `tmul`, `tadd`, `distinct_colours`, `curse_mask`, `is_take`,
  `adjacent(wrap)`, `are_adjacent`, `last_prev_word`, `round_to_int_f32`;
* the registration table `cls_id → {tile_fn, word_fn, sub_fn, stateful, local_op_fn}`.

A plan whose classes are not all registered falls back to Python.

| Batch | File | Classes | Theme / shared need | Calls touching | Effort |
|---|---|---|---|---:|---|
| **B1** | `hooks_tile_local.cpp` | Abacus, ArtistsPalette, CelestialBody, DeepSeaHorror, EightBall, ElectricGuitar, FishCake, GlassOfMilk, LabCoat, MahjongRedDragon, Moai, MysteriousAmulet, Queen, QueenOfSpades, SequoiaSapling, SlySpy, Stilton, WadOfCash (= `LOCAL_TILE_HOOKS`), plus NumbersGiraffe, AlembicFlask, Stiletto, MushroomUpgrade/NestEgg (score no-ops) | per-(item, grid tile) op table `{NONE, ADD, MUL, SCALE}`; MysteriousAmulet is the hottest hook | 65.7% | small (23 classes, trivial) |
| **B2** | `hooks_tile_path.cpp` | Builder, BunchOfGrapes, Cocktail, MapleLeaf, MutatingDNA, Telescope, PokerFace, JollyRoger, Kangaroo, Zebra, Sushi, Tombstone, ErrorItem (tile + word) | path aggregates, sels (take, move_distance), adjacency with wrap, prev-word colour counts, the DNA map, ErrorItem nondeterminism | 26.1% | medium (13 classes) |
| **B3** | `hooks_word_curse.cpp` | JackOLantern, MischievousImp, Postbox, Broom, CreakyChair, CrystalBall, Oden, ClapperBoard, SuperEight, Dagger, MovieCamera | curse-type bitmask, cursed flags, chess-take selections | **87.1%** | small–medium (11 classes), highest value |
| **B4** | `hooks_word_shape.cpp` | Axe, BabyBottle, BarOfSoap, Blueberries, Bone, Boomerang, CherryPie, CircusTent, ConfettiItem, Dango, Egg, FerrisWheel, FullBattery, GraduationCap, HamSandwich, HeartOnFire, HungryHippo, LuckyScarf, NewEruptingVolcano, Newspaper, Onigiri, OrnateKey, PairOfSocks, Rainbow, UnderConstruction, WheezyVixen, WindChime, Wrestlers, WrigglyWorm, YellowGlasses, Pneumonia, Footprints, HeadInTheClouds, Ruler, Avocado, BlessingOfTheFairies, ChequeredFlag, TileNinja, ShavedIce, CoinPurse, Lollipop, GoldenRecord (S) | path shape, colour, letter predicates; simple state scalars; GoldenRecord's separate submission step | 27.3% | medium (42 classes, all trivial) |
| **B5** | `hooks_word_context.cpp` | Arrivals, Departures, BaseCamp, BentoBox, Chips, Limnophila, Bicycle, BirthdayCake, Brain, Cartwheeler, MirrorBall, Ambulance, Dartboard, Burrito, Chick, SillyPuppy, StampAlbum, Steak, CreditCard, Sunflower, EmptyJar, HiVisJacket, JigsawPiece, Dove, PocketMoney, DustyCoffin, FireExtinguisher, Parrot, MichaelsBook, Neapolitan, LuckyDice | money, consumables, current ts, inventory and scattered catalog, prev words, grid-available precompute, float32 | 26.9% | medium–large (31 classes; f32 and inventory identity) |
| **B6** | `hooks_word_poker.cpp` | Giraffe (Slide), Peacock, Pear, PeasOfAPod, Kadomatsu, Hanafuda, LasVegas, Scissors | the §3 poker booleans and pair count; Scissors' multi-step emission | 0.9% | medium (8 classes; get_straight needs care) |
| B7 (deferred) | `hooks_dlc_word.cpp`, `hooks_dlc_tile.cpp` | all of `dlc_items.py` (§7) | only reachable once `_score_fast` stops routing `dlc_ref` plans to `_score_ref` **and** the core port handles groups, multi-word and lowercase | 0% today | large |

Cumulative native share when the batches land (greedy order; a plan is native only if all its
hooks are ported):

| After | Native share |
|---|---:|
| B3 | 10.8% |
| B1 | 30.7% |
| B4 | 50.9% |
| B5 | 73.6% |
| B2 | 99.1% |
| B6 | 100% |

B1–B5 are all needed before most plans stay native, so start them in parallel after
`hooks_common.h`.

---

## 6. Risks and parity traps (base)

1. **Identity semantics.**
   * Arrivals, Departures and Burrito (`s is not inst`) and SillyPuppy (`i is not inst`) compare
     by object identity. Arrivals' Frankenstein test uses dataclass `==`.
   * Scattered items skip their own tile by `scatter_idx`.
   * Shared (non-cloned) items keep their identity, but cloned stateful items are new objects. None
     of the identity-reading classes is stateful today.
   * In C++, use slot indices, and fall back on container items.
2. **Stateful accumulation across repeats.** Human Boy and Overhand stamp repeats re-run the same
   clone. Bicycle, Ruler, Neapolitan, MovieCamera, MichaelsBook, BirthdayCake and ErrorItem must
   carry their scratch state from one repeat to the next within a call, and reset it at the start
   of the next call.
3. **Zero multipliers.**
   * Dango with k = 0, Oden with k = 0 and HeartOnFire with best = 0 give `mult(0)`.
   * LabCoat, SlySpy and FishCake with var = 0 multiply by 0.
   * `P.mul(inf, 0) = 0` (`packet.py:58-60`). Keep the conditions exact.
4. **Raw tile_type vs is_type.**
   * Raw `tile_type`: Cocktail, Sushi, FerrisWheel's inequality, `_distinct_colours`.
   * `is_type` (purple = red + blue): everything else.
   * Telescope's prev-word count has its own purple rule.
5. **t.value vs ts.** Ambulance, Dartboard and BaseCamp read the exported `t.value`. JigsawPiece
   reads the current `step.ts`. CreditCard, Sunflower, EmptyJar and HiVisJacket read the
   current-step money and consumables, which depend on the step order of earlier items.
6. **`P.scale` is unclamped** (`packet.py:80-89`). Stiletto with a huge tile score can store a
   Python int beyond int64 that only becomes inf on the next `add`, or can cancel. Detect
   `|product| >= 2^63` in C++ and fall back for that call.
   * The dice `_tmul_p` has the same issue, but it is DLC.
7. **Float32 exactness.**
   * BirthdayCake (stored float state, accumulated in f32).
   * MirrorBall: the product order is the first-appearance order of sreps.
   * Cartwheeler: repeated f32 multiplication by −1.1f.
   * Brain: f32 sum compared with 7.
   * All four need strict IEEE single precision and banker's `nearbyint`.
8. **Python ints in wb.**
   * `var()*100`, `money*var()` and `var()*_c_int(total)` all fit easily in int64.
   * BaseCamp's `_c_int` truncation must be ported exactly. It is the low 32 bits sign-extended,
     and 0 for an inf total.
9. **Masks are an optimisation, not a rule.** Never skip a tile for a hook outside
   `LOCAL_TILE_HOOKS`.
10. **Nondeterministic flag.** In base hooks only ErrorItem's tile hook sets it (`items.py:272`).
    Glitch tiles on the path set it in core. Measured: 0 calls in the sample, so parity tests need
    a synthetic case.
11. **Python fallbacks for hooks.**
    * The `FAST_HOOKS` variants defer to the port when the plan cache is missing or the grid is
      foreign (`items.py:1281-1288`). C++ always has the plan.
    * Plans with `PlayingFavourites` (`state.py:135`), containers or `dlc_ref` should fall back
      entirely.

---

## 7. DLC hook catalogue (`dlc_items.py`), deferred batch B7

These hooks are only reachable through `_score_ref` today: `dlc_ref` covers every class here
(`calc.py:777`). In the reference path:
* tile hooks see the concatenated groups (`list4`, `calc.py:1236-1241`);
* word hooks run once per word group, with `ctx.tiles` = that group and `ctx.all_tiles` = all
  groups (`calc.py:1244-1252`);
* submission hooks see the whole path (`calc.py:1253-1258`).

Helpers:
* `_fld(inst, name)` (`dlc_items.py:68`) reads `state["f:"+name]`, else
  `state["_fields"][name]` (`dlc_rules.py:395`), else the default. `_setf` writes `f:`. Every hook
  that calls `_setf` is stateful.
* `_chance(ctx,k,sides)` (`dlc_items.py:131`) is `p = clamp(floor(k), 0, sides) / sides`. When
  `0 < p < 1` it sets `nondeterministic`. With `ctx.rng` set it samples; otherwise it returns `p`.
* `_mult_p`, `_tmul_p`, `_tadd_p` and `_money_p` (`dlc_items.py:147-174`) apply the expected value:
  `round(100 + (pct−100)·p)`, `scale(1 + (f−1)·p)`, and so on.
* Wires: `wire_connected` (`dlc_items.py:195`) needs n ≥ 3, a wire strictly inside the path, and
  `wire_viable(first, last)` (`:180`), which looks at PowerOfFriendship, PowerOfLove, and the
  glyph+srep match.
* Brackets: `bracket_depth`, `non_bracket_tiles_contained` and `max_bracket_depth`
  (`dlc_rules.py:172`, `:224`, `:248`).
* Zodiac: `zodiac_element`, `zodiac_position`, `ZODIAC_*` (`model.py:87-115`).
* Dominoes: `domino()` (`model.py:221`, `:118`).
* Dice: `dice_number()` (`model.py:215`).
* VL: `_vl` / `plan.variable_letter(t, lst)` (`dlc_items.py:102`), which is **path-dependent** and
  makes the hook hard.

Diff: t = trivial, m = medium, h = hard. ND = sets `nondeterministic`.

### 7.1 Word hooks

| Class | Line | Effect (summary) | State | Diff |
|---|---|---|---|---|
| Alien | dlc_items.py:216 | all tiles hyper: `mult(100n)` | — | t |
| AudioMixerItem | :223 | count letter ∈ {d,o,m,i,n}: `cons += k` (cap 10) | — | t |
| Baby | :230 | all lowercase letters: `mult(100*var)` | — | t |
| BettingSlip | :236 | `mult_p(var, chance(dice total, 20))` | ND | m |
| Casino | :242 | any die: `money_p(2, chance(total, 20))` | ND | m |
| HoleInOne | :248 | any die: `mult_p(1000, chance(total, 100))` | ND | m |
| WheelOfFortune | :254 | not Broken and any die: ND only | field | t |
| Chains | :261 | first and last hyper: `mult(100*var)` | — | t |
| ChickenFoot | :268 | n ≥ 3, the ends are not both dominoes, and some domino: `mult(var)` | — | t |
| CrossedFlags | :276 | doubles dominoes: `money += k` | — | t |
| Eyes | :288 | ≥ 2 dice showing 1: `mult(100*var)` | — | t |
| Frisbee | :294 | 6 distinct die faces: `mult(200)` | — | t |
| HotDog | :300 | `k = Σ len(bracket symbol) // 2`; `mult(int(f32(pow(f32(var)/100, k)) * 100f))` | — | m (f32/pow) |
| Meditator | :308 | stickers other than LeftHumanHand all at equal `level(0)`: `mult(200)` | plan | t |
| Mermaid | :318 | ≥ 3 tiles with `_vl(t, all_tiles)`: `mult(var)` | path VL | h |
| MexicanTrain | :324 | Σ domino pips + dice ≥ 20: `mult(100*var)` | — | t |
| MoonRock | :336 | zodiac tiles of ChosenElement: `money += k` | field | t |
| Owl | :344 | no tile `is_cursed_in(all_tiles)`: `WordsSubmitted += 1`; `mult(100 + 5n)` | S | h (path VL) |
| Platform6 | :358 | lowest domino pip (initial value 6), `!= 1`: `mult(100*low)` | — | t |
| Plunger | :372 | first tile that is a number with `number < 0`: `mult(100*number)` | — | t |
| Pretzel | :380 | bracket scopes holding ≥ 4 tiles: `money += k` | — | m |
| Racehorse | :405 | AccumulatedValue != 0: `add` | field | t |
| RailwayTrack | :412 | longest domino run, `!= 1`: `mult(100*best)` | — | t |
| Raven | :426 | foil stickers k: `mult(int(f32(pow(var/100, k)) * 100))` | plan | m |
| SkullAndCrossbones | :434 | ≥ 5 available hyper tiles: `mult(var)` | plan | t |
| Sloth | :440 | f32 Σ numbers ≤ −7: `mult(−var*100)` | — | t |
| Taxi | :454 | ≥ 3 dominoes: `mult(var)` | — | t |
| Tornado | :460 | curse types of available tiles minus the path's; `k != 1`: `mult(100k)` | plan VL | m |
| Tractor | :471 | n ≥ 3, ends not dominoes, a domino inside: `mult(200)` | — | t |
| Bat | :480 | `mult(−100)` | — | t |
| Bingo | :504 | the path's coordinates are exactly a full row, column or diagonal: `mult(var)` | grid | m |
| BoonOfTheCapybara | :510 | n > 0: `mult(var)` | — | t |
| BoonOfTheCobra | :516 | `n >= var`: `add((var−6)*77)` | — | t |
| BoonOfTheFox | :522 | `mult(100 + MoneyStolen*var)` | field | t |
| BoonOfTheHyena | :527 | `mult(100 + ItemsSold*10)` | field | t |
| BoonOfTheMorayEel | :532 | `add(TilesEaten*5)` | field | t |
| BoonOfTheYetiCrab | :537 | `mult(100 + ColoursRemoved*2)` | field | t |
| Bride | :542 | any forever tile and any custom-bag tile: `mult(var*100)` | — | t |
| Cigarette | :548 | ≥ 3 tiles with `value < 0`: `mult(100*var)` | — | t |
| Comet | :554 | ≥ 2 zodiac tiles: `mult(200)` | — | t |
| DesertIsland | :560 | zodiac at both ends, of ChosenElement1 / ChosenElement2: `mult(var*100)` | field | t |
| EmptyPlate | :570 | `mult(var*100)` | — | t |
| Gloves | :575 | `Count += available hyper count`; `> 0`: `mult(100 + count)` | S | t |
| GoldStar | :585 | zodiac at both ends with the same symbol: `mult(var*100)` | — | t |
| Horoscope | :592 | chosen sign present: `Acc += var`; `acc > 0`: `add(acc)` | S | t |
| Hyacinth | :605 | all three symbols of some element present: `mult(var*100)` | — | t |
| Joystick | :617 | path coordinates form a tetromino (`:1191-1220`): `mult(var*100)` | — | m |
| Karategi / YinYang | :623 / :628 | `mult(Multiplier field, default 100)` | field | t |
| Koala | :633 | `value < 0` at both ends: `mult(var)` | — | t |
| Ladder | :640 | `max_bracket_depth != 1`: `mult(100*depth)` (0 multiplies by 0) | — | t |
| LifeBelt | :647 | `EmptyPairsSubmitted += "()" pairs`; `mult(100 + 5*total)` | S | m |
| LucrativeInvestment | :665 | per forever tile: `Count += 1`; every 5th adds `money += count//5` | S | t |
| Mage | :690 | zodiac present and all of one element: `mult(var)` | — | t |
| Medallion | :696 | zodiac of `_chosenElement`: `money += 2` | field | t |
| MoneyAutomobile | :703 | distinct letter vowels: `money += k` | — | t |
| NaughtyList | :715 | `Σ PEOPLE_COUNT[cls]` (`:47`) over `all_items()`, plus path items other than its own tile: `mult(100 + 25n)` | plan | m |
| PrayerBeads | :729 | ≥ 2 distinct zodiac elements: `mult(var)` | — | t |
| Quatrefoil / Trident | :740 / :746 | elements present ≥ 4 → `mult(200)` / ≥ 3 → `mult(var*100)` | — | t |
| Shrugger | :752 | a negative number tile and (a positive number or a fraction): `mult(var)` | — | t |
| SmoothJazz | :761 | all tiles single letters in a..g: `mult(var*100)` | — | t |
| TollingBell | :767 | WordScoreBonus != 0: `add` | field | t |
| TreeRings | :774 | brackets at both ends: `mult(var)` | — | t |
| Tsukimi | :781 | all tiles zodiac of ChosenElement: `mult(100n)` | field | t |
| Weightlifter | :789 | `f = f32(n)/f32(len(words[0]))`; `!= 1`: `mult(int(f*100f))` | words | m |
| WinterCoat | :798 | all `value <= 0`: `mult(−200)` | — | t |
| Zoologist | :804 | ≥ 3 zodiac animals: `mult(var*100)` | — | t |
| FrostBite (W) | :1096 | `Reduction >= 100`: `mult((r//100 + 1)*100)` | S (from T) | t |
| InfiniteLoop (W) | :1110 | `ForeverTilesUsed > 0`: `mult(100 + 2n)` | S | t |
| Stopwatch (W) | :1132 | `Count > 0`: `mult((1+n)*100)` | S | t |

### 7.2 Tile hooks

| Class | Line | Effect | State | Diff |
|---|---|---|---|---|
| BadmintonRacket | :817 | die: `tmul_p(var, chance(face, 10))` | ND | m |
| CricketBat | :824 | die: `tadd_p(var, chance(face, 6))` | ND | m |
| Butterfly | :831 | `_vl(t, tiles)`: `×var` | path VL | h |
| Duck | :837 | some number tile; f32 Σ numbers equals `_targetNumber` within 0.001: **`add(var)`, a wb set from a tile hook** | field | m |
| FigureEightKnot | :853 | domino with pips ≥ 8: `×var` | — | t |
| FuelPump | :860 | i is an end and the wire is connected: `×(#wires)` | — | m |
| Garlic | :869 | hyper: `+var` | — | t |
| LightBulb | :875 | wire and connected: `+var(1)` | — | m |
| MagicBeans | :881 | `_vl`: `+WobblyCount`, then `WobblyCount += 1` | S, path VL | h |
| MagnifyingGlass | :889 | letter: `+var(1)` | — | t |
| Megaphone | :895 | wire: `+var × (#wires before i)` | — | t |
| NestingDolls | :905 | `bracket_depth != 0`: `+var(1)` | — | m |
| NutAndBolt | :911 | wire: `+var` for each wire neighbour in the path | — | t |
| Orangutan | :925 | bracket: `×non_bracket_tiles_contained` (if `!= 0`) | — | m |
| Popcorn | :933 | `+depth*var` | — | m |
| PostOffice | :940 | domino and letter count `!= 1`: `×count` | — | t |
| SafetyGoggles | :948 | wire: `×var` for each wire neighbour (`×1` otherwise) | — | t |
| Saw | :962 | wire and connected: `×var` | — | m |
| Skunk / SpiderWeb / Snowboarder | :968 / :975 / :983 | adjacent hyper → `×var` / `+n*var` / adjacent `value <= 0` → `−n*var` | grid | m |
| Sunset | :991 | zodiac and distinct elements `!= 1`: `×k` | — | t |
| Taco | :999 | `depth > 0`: `×var` | — | m |
| Tangerine | :1005 | domino pips ≥ 4, or die ≥ 4: `×var` | — | t |
| Thermometer | :1015 | `var >= 1` and i == 0: `×var(1)` | — | t |
| Tram | :1021 | domino next to a domino: `+var(1)` | — | t |
| WatermelonSlice | :1030 | domino: `+pips*var`; die: `+face*var` | — | t |
| Basket | :1041 | bracket: `Score += 1` (no score effect) | S | t |
| BoonOfTheBat | :1047 | corner tile: `×5` | grid | t |
| Conifer | :1055 | forever or custom bag: `+var(1)` | — | t |
| IceSkate | :1062 | `−var` | — | t |
| PieceOfString | :1067 | `var >= 1` and is_type(colours[0]) (no default): `×var` | — | t |
| Sunrise | :1073 | zodiac: `+var*position` | — | t |
| Witch | :1080 | zodiac and same element: `+var` | — | t |
| FrostBite (T) | :1089 | negative number: `Reduction −= number` | S | t |
| InfiniteLoop (T) | :1103 | forever or custom bag: `ForeverTilesUsed += 1` | S | t |
| Stopwatch (T) | :1117 | strikes the sign from RequiredSigns; when empty, `Count += 1` and reset | S | m |

### 7.3 Submission hooks (whole path) and specials

| Class | Line | Effect | Diff |
|---|---|---|---|
| Electrician | :1142 | connected: `money += 2` | m |
| Flashlight | :1148 | connected, and the L, I and T wire symbols are all present: `mult(var*100)` | m |
| Rocket | :1154 | connected: `mult(#wires*50)` | m |
| Twinsies | :1160 | duplicate word lengths: `add(var)` | t |
| Zap | :1167 | connected and ≥ 3 wires: `mult(var)` | m |
| Selfie | :1173 | connected: `cons += 2` | m |
| DeadBattery | :1179 | connected: `StoredWireCount += 1` (no score effect) | t |
| LiterarySaga | :1223 | more than one non-empty group: one step `mult(100*num)` | t (needs groups) |

The DLC hooks would form two batches: B7a word hooks (dlc_items.py:216-807 plus the three W
halves) and B7b tile and submission hooks (:817-1183). Neither is worth starting until the core
port supports `dlc_ref` plans (groups, multi-word, path-dependent variable letters).

---

## Review corrections

I checked the claims above against the source and they mostly hold. All 128 base registrations
match their cited `items.py` decorator lines. Each class sits in exactly one batch. No DLC module
re-registers a base class. `_TileRec.cursed` (`calc.py:1470`) matches §1.4. The §3 poker
reductions and the Scissors closed form match `poker.py:204-266`. The corrections and missing
rules follow, most important first.

1. **Unclamped values also break the "no-op" ops (extends §6.6).** `P.add` and `P.mul` clamp
   their result (`packet.py:20-25`). So `P.add(x, 0)` and `P.mul(x, 1)` turn an over-int64 value
   left by Stiletto (`packet.py:80-89`) into ±inf. The masked local hooks skip such tiles
   (`calc.py:1938-1942`), but `ADD 0`, `MUL 1` and the other "NONE" ops in an unmasked `_apply_dyn`
   run do not skip them. Taken with the cancelling case, this means a C++ `Packet` that saturates
   eagerly is wrong. Keep the recommended fallback: when `|(double)(float)a*(double)(float)f| >=
   2^63`, finish that call in Python. As an alternative, carry an int128 "big" state through
   add/mul/clamp, because the value is an exact double.
2. **RandomAccessMemory and Frankenstein ignore repeats.** `_orders` emits `reps=-1` for them
   (`calc.py:1640`), and each nested part runs exactly once through `_apply_dyn`
   (`calc.py:1919-1922`), even on a Human Boy favourite or Overhand stamp. Snapshot holding
   Scissors is a no-op. The Scissors check reads `inst.cls` before the Snapshot redirect
   (`calc.py:1574-1578`, `calc.py:1716`). Snapshot always has `nested`, so it is cloned and goes
   through `_apply_dyn` every call (`calc.py:1574-1578`, `_needs_clone`). The v1 fallback still
   covers all of these.
3. **Scattered item instances are not `make_item(slug, item_level)`.** A scattered item's own hook
   runs on `_scattered()` (`calc.py:1664-1676`). That instance is built from tile metadata
   `scattered_item_state`, or from `make_item(t.item, plan._scatter_level(t))`. Then, for sticker
   items, it gets one `upgrade(0)` per Cable Car. It always runs with `reps=1`, before the slot
   items. It is cloned per call if it is stateful or has nested items. By contrast, Burrito, Chick,
   SillyPuppy, StampAlbum and Steak read `_scattered_on_path` (`items.py:155-162`). That is a fresh
   raw `make_item(t.item, t.item_level)`, with no metadata state, no Cable Car upgrades and no
   `_scatter_level`. §2.4's "scattered-catalog facts" must come from the **raw** form. If the slug
   is unknown, `make_item` returns an item with `info=None` and empty levels, never `None`
   (`model.py:427-430`). So the `item is not None` guards are always true.
4. **Pre-item and post-item steps feed the money and consumables hooks (§6.5).** Before any item
   runs:
   * money starts at `plan.money` and consumables at `min(10, rack_count)` (`calc.py:1856`,
     `calc.py:1488`);
   * the boss steps follow (`calc.py:1859-1861`), and NegativeMoney writes a wb;
   * then TheBonesRound;
   * then currency (+1 per currency tile, or `LETTER_VALUES` with Kokeshi; `calc.py:1873-1878`);
   * then pink tiles (−1 each while money > 0; `calc.py:1879-1884`).

   With `hourglass_odd` the item order is reversed and the boss steps move **after** the items
   (`calc.py:1915-1916`, `calc.py:1948-1950`). This changes what CreditCard, Sunflower, EmptyJar,
   HiVisJacket and BarOfSoap see, and the order in which stateful counters are touched. So
   "hooks are not affected" (§1.2) holds only for the hook code; the C++ driver must reproduce the
   order. Lexographer zeroing and poison come after all hooks (`calc.py:1952-1964`).
5. **The Wobbly bit can differ from `ctx.cursed`.** When a scattered item is on the path,
   `sels[i].wobbly` is the path-dependent `variable_letter(cur, tiles, tiles, True)`
   (`calc.py:1788-1793`), while `ctx.variable_letter[i]` and `ctx.cursed[i]` stay the per-tile
   `rec.vl` and `rec.cursed` (`calc.py:1849-1850`). Broom, Oden, CreakyChair and CrystalBall read
   the selection form. Moai, MysteriousAmulet, JackOLantern, MischievousImp and Postbox read
   `cursed`. Keep both inputs separate; do not derive one from the other.
6. **String membership is a substring test.** `srep in LETTERS` (`items.py:680`, `items.py:938`,
   `poker.py:45`) is a substring test, so `""` matches with index 0. Define `letter_index` as
   `LETTERS.find(srep)`, valid for any substring, rather than "single a–z character".
   `prev.first_srep` is a free-form exported string (`calc.py:1411-1413`, already lowercased only
   on the `previous_word_first_letter` path at `calc.py:1422`). BentoBox, Chips and Limnophila
   compare it **as a string** with the tile srep, so intern it into the same srep table and map
   unseen strings to a no-match id. Telescope's `tile_types` (`calc.py:1409`) are raw export
   strings. Match them to the tile_type enum by exact string equality; an unknown string counts
   for nothing.
7. **CircusTent uses `cols[:3]` of `inst.colours` when that list is non-empty**
   (`items.py:687-688`). With one or two colours, only those are required. The default
   `[blue, red, normal]` applies only when `colours` is empty.
8. **AlembicFlask and NumbersGiraffe do not fit the per-(item, tile) op table (§5 B1).**
   AlembicFlask reads `tiles[i±1]` (`items.py:177-181`) and NumbersGiraffe reads the path position
   `i`. Implement both as ordinary tile hooks. Stiletto does fit the table, as `SCALE` with a
   per-plan factor.
9. **The mask is a probe over int values, not a statement of meaning.** `_hook_mask`
   (`calc.py:1538-1565`) marks a tile active only if one of the probes 7, −3 and 1000003 changes.
   So `MUL 1` and `ADD 0` are masked off. Combined with item 1, a C++ op table must emit `NONE`
   exactly where the probe does, or fall back on big values.
10. **The measurement inflates the "ran" counts for local hooks (§4.2).** `measure_hooks.py`
    wraps the hook functions, and `_hook_mask` probes call those wrappers: once per grid tile, up
    to 3 probes, on each plan's first score call. That adds to `hook_calls` and `_cur_hooks`. The
    invocation counts and the "ran %" for MysteriousAmulet, Abacus, Moai, ArtistsPalette and the
    other local hooks are therefore overstated. The coverage tables (§4.3, §5) use class presence
    (`hookset`) and are unaffected. The 1,738 calls per step also include non-search calls
    (`search.py:1548` scores with `word=""`; only the Michael's Book branch at `search.py:1564`
    passes the word).
11. **Smaller semantics notes.**
    * BirthdayCake: a number ≤ −1000 never beats the −1000f sentinel, so it counts as "no
      number" (`items.py:566-571`).
    * Cartwheeler: use `(float)-1.1` (the rounded double), as `np.float32(-1.1)` does.
    * `ctx.words` is `word.lower().split()` only when `words is None`. A caller-supplied
      single-element `words` is **not** lowercased (`calc.py:1818`).
    * MichaelsBook's `current_word` is lowercased at seed (`calc.py:198`).
    * Arrivals' Frankenstein test is dataclass `==`, so an *equal* Arrivals at another slot also
      matches. That is another reason for the container fallback.
    * Ambulance treats +inf as `>= 0` (no bonus). `P.add(+inf, −inf) = 0` (`packet.py:33-35`).
