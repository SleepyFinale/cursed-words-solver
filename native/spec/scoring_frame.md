# Native scorer spec, part 1: the scoring frame

Scope: everything `EnginePlan.score` (live binding = `calc._score_fast`, `calc.py:1980`) does
around the item hooks: what `EnginePlan.build` hands to scoring, the per-call pipeline in
order, the data hooks read and write, ScorePacket arithmetic, a flat "compiled plan" layout,
and the fallback rules. The per-class hook bodies (`items.py`) belong in the items spec. This
document defines the interface those hooks plug into.

Parity target: `_score_fast` (`calc.py:1753-1975`). It must already match `_score_ref`
(`calc.py:986-1171`) bit for bit; `tests/engine/test_fastcalc_parity.py` checks that. The
native result must equal `(res.score, res.nondeterministic)`: the same Python `int`, or
`float('inf')` / `float('-inf')`, and the same flag. The hot loop reads only those two values
(`search.py:1545-1550`, `1563-1565`). `steps`, `trace` and `final_states` are not needed
natively.

---

## 0. Key simplification: there is no need to materialise steps

`final_score` (`calc.py:1325-1340`, fast variant `calc.py:1679-1697`) reads only:
1. the tile scores `ts` of the **last** step, summed, and
2. the `wb` (word bonus) of **every** step, applied in step order after that sum.

No non-DLC hook reads an earlier step, the step count, or `step.wb`. `JigsawPiece` reads
`step.ts`, which is the current step's ts (`items.py:907-913`). `scissors_steps` reads only
`prev` (`items.py:1234-1246`). So the native runtime keeps:

- `ts[n]` : Packet, the running tile scores (each step copies ts forward; `state.py:32-34`)
- `money` : int64, carried forward (`Step.next`, `state.py:34`)
- `consumables` : int32, carried forward
- `wbs[]` : an append-only list of `(Packet value, bool mult)` with one entry per step whose `wb` is set
- `wb_cur` : the open step's single wb slot. A new step starts it empty. Every `_mult` / `_add` **overwrites** it (`items.py:90-95`). It is pushed to `wbs` when the step closes.
- `nondet` : bool

A step that sets no wb adds nothing to the score. Its only effect is on money and
consumables, which carry forward anyway. So "append a step" means: run the hooks with
`wb_cur = none`, then push `wb_cur` if it was set. `Step.float_mult`, `item` and `note` are
trace-only (`state.py:28-30`).

---

## 1. ScorePacket arithmetic (`engine/packet.py`)

Representation: `struct Packet { int64_t v; int8_t inf; }` with `inf` ∈ {-1, 0, +1}.
- Python finite values are `int`. `INF` and `NEG_INF` are `math.inf` / `-math.inf` (`packet.py:14-17`).
- `is_inf(a)` is `isinstance(a, float)` (`packet.py:28-29`). **Any Python float counts as infinite**, including a finite one. See risk R4.
- `INT64_MAX` is a valid finite value and is distinct from `+inf`.

`clamp(x)` (`packet.py:20-25`): if the exact result is > INT64_MAX, return +inf. If it is < INT64_MIN, return -inf. Otherwise return x. Python ints are unbounded, so "exact" means the mathematically exact result. In C++, detect overflow and take the sign from the true result.

| op | rule (cite) | C++ |
|---|---|---|
| `add(a,b)` | `packet.py:32-37`: if either is inf: both inf with **opposite** signs → finite `0`; otherwise return the inf operand (`a` if a is inf, else `b`). Finite: `clamp(a+b)` | `__builtin_add_overflow`. On overflow the sign is sign(a). |
| `sub(a,b)` | `packet.py:40-47`: both inf with the **same** sign → `0`. `a` inf → `a`. `b` inf (a finite) → `-inf` if b>0 else `+inf`. Finite: `clamp(a-b)` | `__builtin_sub_overflow`. On overflow the sign is sign(a) (a≥0 overflows to +). |
| `mul(a,b)` | `packet.py:50-62`: both inf → +inf if the signs match, else -inf. One inf: the finite operand is 0 → `0`; otherwise the sign is `(inf<0) XOR (finite<0)`. Finite: `clamp(a*b)` | `__builtin_mul_overflow`, or `_mul128` on MSVC. On overflow the sign is sign(a) XOR sign(b). |
| `div(a,b)` | `packet.py:65-77`: finite `b==0` raises (unreachable: the only divisor is the literal 100). `a` inf → sign `(a<0) XOR (b<0)`. `b` inf, a finite → `0`. `INT64_MIN / -1` → +inf. Otherwise **truncate toward zero** | Plain C++ `/` truncates. |
| `scale(a,f)` | `packet.py:80-89`: `a` inf → `a`. Otherwise `p = double(float32(a)) * double(float32(f))`, then `int(round(p))`. Python `round` on a double is **banker's (half-to-even)**. **No clamp**, so the result can exceed int64 (see R3). | `float fa=(float)a; float ff=(float)f; double p=(double)fa*(double)ff; double r=std::nearbyint(p);` under FE_TONEAREST. If `r >= 0x1p63` or `r < -0x1p63`, return **FALLBACK**. Otherwise `(int64_t)r`. The product of two float32 values is exact in a double. Do **not** compute it in float32: the comment at `packet.py:83-85` gives 181265 × 0.1f as the counterexample. |
| `round_to_int(x)` | `packet.py:92-94`: `round(float(float32(x)))`, banker's | `std::nearbyint((double)(float)x)` |
| `_c_int(v)` | `items.py:535-540` (BaseCamp): inf → 0. Otherwise the low 32 bits, sign-extended | `(int64_t)(int32_t)(uint32_t)v` |

Build flags: never `-ffast-math`, `/fp:fast` or x87. Use SSE2 and the default rounding mode.
`int64 → float` must round to nearest-even, which `cvtsi2ss` does.

### Final fold (`calc.py:1679-1697`, equal to `final_score`, `calc.py:1325-1340`)
```
total = 0
for v in ts_last:  total = add(total, v)      // clamped fold, left to right
for (val, mult) in wbs (step order):
    total = mult ? div(mul(total, val), 100) : add(total, val)
return total
```
The fast variant takes a plain `sum` only when no partial sum can clamp. That gives the same
result, so C++ always uses the clamped fold. With an empty ts the total is 0. Paths always
have n ≥ 1.

---

## 2. `EnginePlan.build` outputs that scoring reads (`calc.py:585-821`)

Compile these once per plan, after `build` (including its in-place tile edits).

| Field | Source | Used by |
|---|---|---|
| `grid.tiles[idx]` (ETile) | `EGrid.__init__`, `model.py:673-696`. Tile `value` can be adjusted by the GlobeTrotter fix (`calc.py:724-732`) and the void-letter fix (`model.py:686-694`). Handbag adds `extra_types` (`calc.py:766-771`) and forces `dlc_ref`. | initial ts, every hook |
| `grid.width/height`, `grid.at(x,y)`, `grid.available` | `model.py:676-696` | chess selections, adjacency, grid-wide hooks |
| `money` | `calc.py:588` | first step money; NegativeMoney gate (`calc.py:1300`) |
| `rack_count` → `pc.rack = min(10, rack_count)` | `calc.py:825-832`, `1488` | first step consumables |
| `grid_number` | `calc.py:806` (`grid_number_exact` or `grid_number` or 1) | `ctx.grid_number` (ChequeredFlag, PocketMoney) |
| `gdn` (`ctx.grid_data_number`) | `calc.py:1489-1490`: 0 if extras `michael_summoned_bosses_defeated` == "true", else grid_number | Stiletto factor (`items.py:410`) |
| `boss_mods: [(name, mod)]` | `calc.py:734-745`. The name is one of `ReducedLetterValue` / `StealsMoney` / `NegativeMoney` (`calc.py:88-92`) | boss steps |
| `hourglass_odd` | `calc.py:747-749`, `803`: count of `Hourglass` in `unpacked` (or extras `hourglass_count` when that count is 0 and Playing Favourites is off), odd | item order, boss placement |
| `challenges` / `challenge` | `calc.py:589-593`. With more than one challenge, `dlc_ref` is set. | Bones, Lexographer, PlayingFavourites, Sicilian |
| `stickers`, `stamps`, `character_item` | `calc.py:603-664` (exact `item_states` or legacy extras). Slots can be `None`. | item order |
| `unpacked` | `calc.py:667-671`, `714` | `ctx.unpacked`, Hourglass, Cable Car, flags |
| `item_classes` | `calc.py:672-682`, `715-718` | `king_of_bridge`, `full_moon` |
| `favourite_stamps` | `calc.py:754-758`: stamp idx whose left neighbour is `RightHumanHand` | Human Boy repeats |
| `overhand: {stamp_slot: repeats}` | `calc.py:760-763`: sticker `Overhand` at idx i with a non-None stamps[i] → `st.var() or extras overhand_level or 1` | stamp repeats |
| `cable_cars` | `calc.py:807` | scattered-item upgrade |
| `martini_all` | `calc.py:810` (top-level inventory only) | `ctx.martini`, Bones hand size |
| `hungry_snake`, `kokeshi` | `calc.py:812`, `815` (in `unpacked`) | en passant/slide wrap, currency money |
| `king_of_bridge`, `full_moon` | `calc.py:813-814` (in `item_classes`) | chess selections |
| `sicilian` | `calc.py:817` | chess selections |
| `cursed_bosses_defeated` | `calc.py:816` | `ctx` (BlessingOfTheFairies) |
| `prev_words: [HistWord]` | `calc.py:751`, `1391-1430` | poison, Telescope, Bento/Chips/Limnophila |
| `inventory_top`, `inventory_insts` | `calc.py:687-707`, `790-791` | variable-letter computation only |
| `prismatic` | `calc.py:774` | forces `dlc_ref` |
| `dlc_ref` | `calc.py:775-783` | fallback (§7) |
| `rng` | default None | DLC dice only (`ctx.rng` is not set in fast, `calc.py:1840-1854`) |

`HistWord` (`state.py:37-48`): `score:int`, `skipped`, `first_srep`, `first_is_letter`,
`red_count`, `green_count`, `tile_types`.

### `_PlanCache` (`calc.py:1462-1503`): what the fast path precomputes
- `recs[idx]` (`_TileRec`, `calc.py:1462-1475`). `value = t.value`. `vl = plan.variable_letter(t)` (no path, no selection). `cursed = (glyph != letter or suit != none) ? True : vl`. `sel = Selection(wobbly=vl)` is shared. `bits`: GLITCH=1 (tile_type glitch), PINK=2, ITEM=4 (scattered glyph with a non-empty item), CHESS=8 (glyph), CURRENCY=16 (`calc.py:1478`).
- `rack`, `gdn` (`calc.py:1488-1490`). `ctx0` is the Ctx template of plan-only fields (`calc.py:1505-1515`).
- `scat[idx]`: the scattered-item template (`calc.py:1664-1676`). `scr[idx]`: its resolved hook tuple, `_DYN` (applied per call), or None (no hook) (`calc.py:1889-1908`).
- `orders`, `last_order`: slot entries keyed on the identity of the pin and slot items (`calc.py:1620-1661`, `1820-1828`).
- `masks`: per-(item, tile) "tile hook can act" flags, a pure optimisation (`calc.py:1538-1564`). `vlx`, `chess`, `sel`: selection memos (`calc.py:1786-1814`). `hk`: FAST_HOOKS grid facts (`items.py:1281-1384`).
- The cache lives in `plan.__dict__["_fastcalc"]`. It is dropped by `invalidate_score_cache` (`calc.py:982-984`) and is never pickled (`calc.py:976-980`). **Store the native compiled plan in the same lifetime**: drop it in `invalidate_score_cache` and in `__getstate__`.

Invariant (`calc.py:1436-1459`): a scored plan is never mutated, with one exception. Capybara
(`solver.py:180-187`) swaps `plan.stickers` and `plan.stamps` to permutations padded with
`None` to 5 slots (`solver.py:149-150`). `overhand` and `favourite_stamps` are **not**
recomputed after a swap, in either path.

---

## 3. `_score_fast` pipeline, in order

Input: `path` (grid idx list), `word` (string, usually `""`; non-empty only when
`MichaelsBook` is in `item_classes`, `search.py:1530`, `1563-1565`), and optionally a
one-element `words`.

**F0. Fallback gate** (`calc.py:1755-1756`). See §7.

**F1. Path facts** (`calc.py:1761-1772`). `tiles = grid.tiles[path]`. OR the `bits` of the path tiles together. `npink` is the number of path tiles with PINK.

**F2. Selections** (`calc.py:1774-1816`). One per path position: `method` ∈ {NORMAL, TAKE, EN_PASSANT}, `move_distance`, `wobbly`.
- No path items (ITEM bit clear, or no tile's class in ITEMS) and no CHESS bit: `sel[i] = recs[path[i]].sel`, i.e. wobbly = vl[i], NORMAL, distance 0.
- Otherwise, for each i:
  - `wob`. If the path has item classes: `variable_letter(cur, tiles, tiles, manager=True)`, memoised by `(cur.idx, frozenset(path item classes))` (`calc.py:1786-1792`). Otherwise `vl[cur]`.
  - If i>0 and `prev = tiles[i-1]` is chess, apply the chess rule below. The result is memoised by `(prev.idx, cur.idx, wob)`, except under Full Moon (`calc.py:1799-1808`).
  - Otherwise it is a plain selection with that wobbly.
- **Chess rule** (`calc.py:1700-1710`, equal to `EnginePlan.selections`, `calc.py:895-913`):
  1. If `cur` is chess and (`cur.white != prev.white` or `king_of_bridge`): `method = TAKE`.
  2. Otherwise, if `!sicilian && moves_generated(prev, tiles[:i])`: `ep = en_passant(prev, cur)`; if ep exists, `method = EN_PASSANT`.
  3. Independently of 1 and 2: if `!sicilian && prev.piece ∈ {rook, bishop, queen} && moves_generated(prev, tiles[:i])`, then `move_distance = slide_distance(prev, cur)`.
  - `moves_generated(prev, prefix)` (`calc.py:915-924`). If `prev.tile_type == white`, it is false. If `full_moon` and some `t ∈ grid.available` with `t ∉ prefix` (by idx; the prefix includes prev) has `t.srep == prev.srep && t.glyph == prev.glyph`, it is false. Otherwise it is true.
  - `en_passant(pawn, cur)` (`calc.py:926-946`). Game y is `gy(t) = h-1-t.y`.
    - It requires `pawn.piece == pawn` and `cur` not chess.
    - Rank: white needs `gy(pawn) == h-4`; black needs `gy(pawn) == 3`.
    - `dy = white ? +1 : -1`. `dx = cur.x - pawn.x`. With `hungry_snake`, `dx = ((cur.x - pawn.x + 1) mod w) - 1`, where mod is Python's non-negative modulo.
    - It requires `gy(cur)-gy(pawn) == dy` and `dx ∈ {-1, +1}`.
    - `behind = at(cur.x, h-1-(gy(cur)-dy))` must be a chess pawn of the opposite colour.
  - `slide_distance(piece, cur)` (`calc.py:948-972`).
    - Directions: rook/queen use (0,1),(1,0),(0,-1),(-1,0). Bishop/queen use (1,1),(1,-1),(-1,1),(-1,-1). Directions are in (x, game-y).
    - Each direction steps n=1..99. With hungry_snake, `x %= w` (Python mod).
    - The walk stops if it leaves the bounds or returns to the start, if `at()` is missing, or after visiting a chess tile. Visiting a chess tile still counts it as reached.
    - If the tile reached is `cur`, set `best = max(best, n)`.
  - Hooks read only `method` (`items.py:115`, `742`), `move_distance` (`items.py:300`) and `wobbly` (`items.py:121`, `133`). `en_passant` (the tile) is never read.

**F3. Item instances** (`calc.py:1818-1836`).
- `word_list = word.lower().split()`, or `words`.
- Slot entries come from `_orders` (§4).
- Items that need a clone (class in `_STATEFUL`, `calc.py:1307-1313`, or with nested items, `calc.py:1616-1617`) are deep-copied per call. Natively: **reset each stateful item's state to its compiled initial value at the start of every call**. State persists across reps and steps **within** the call.

**F4. Ctx** (`calc.py:1838-1854`).
- `ctx.variable_letter[i] = recs.vl` and `ctx.cursed[i] = recs.cursed`. Both are path-independent, even when the path has items: only `sels.wobbly` is path-aware.
- `nondeterministic = True` if the GLITCH bit is set.

**F5. First step** (`calc.py:1856`): `ts[i] = recs[path[i]].value`, `money = plan.money`, `consumables = pc.rack`.

**F6. Boss steps (forward)**, only when `!hourglass_odd`, in `boss_mods` order (`calc.py:1858-1861`). Each is a new step (`calc.py:1289-1303`):
- `ReducedLetterValue`: `ts[i] = sub(ts[i], mod)` for every i.
- (`prismatic` branch: unreachable, it forces dlc_ref.)
- `StealsMoney`: if `money > 0`, `money = max(money - mod, 0)`.
- `NegativeMoney`: if **`plan.money > 0`** (the plan's starting money, not the running money), `wb = add(-mod * money_running)`. Quirk: the gate and the value read different money.

**F7. Bones Round** (`calc.py:1863-1871`). If `"TheBonesRound" ∈ challenges` and any path tile has `suit != none`: new step; `kind = poker_hand(tiles, martini_all ? 3 : 5)`; if kind ∈ HAND_POINTS, `wb = add(HAND_POINTS[kind])`. See §5.

**F8. Currency money** (`calc.py:1873-1878`). If the CURRENCY bit is set: new step; for each currency tile on the path, `money += kokeshi ? LETTER_VALUES.get(t.letter, 1) : 1`. `t.letter` is the CURRENCY_MAP letter (`model.py:485-489`, `570-571`). Precompute `cur_money[idx]`.

**F9. Pink money** (`calc.py:1879-1884`). If `npink > 0`: new step; repeat npink times: `if money > 0: money -= 1`. Equivalent: `if money > 0: money = max(money - npink, 0)`.

**F10. Item order** (`calc.py:1886-1916`).
- `order = [scattered path items, in path order] ++ [slot entries]`.
- Scattered tile entries (`calc.py:1888-1908`): a tile whose resolved value is None is skipped, because it has no hook. Otherwise the entry is a shared resolved tuple or a per-call instance.
- If `hourglass_odd`, reverse the **whole** list, scattered entries included. Container parts and reps are not reversed.

**F11. Apply items** (`calc.py:1918-1946`). For each `(entry, reps)`:
- Container (`RandomAccessMemory`, `Frankenstein`): for each nested part in order, `apply_dyn(part)` once. No reps.
- Scissors (resolved, `target is None`): `reps ×` scissors (§6).
- Otherwise `reps ×` [one step: tile hook for i = 0..n-1, optionally skipping tiles masked off; then the word hook]. See §6 for `_apply_dyn`, which also covers submission hooks.

**F12. Boss steps (reversed)**, only when `hourglass_odd`, in `reversed(boss_mods)` order (`calc.py:1948-1950`).

**F13. Lexographer** (`calc.py:1952-1957`). If `"Lexographer" ∈ challenges`: new step; `ts[i] = 0` (finite zero) where `sels[i].wobbly || ctx.cursed[i]`.

**F14. Poison** (`calc.py:1959-1964`). For each `prev_word` with `green_count > 0`, in order: a new step with `wb = add(mul(green_count, scale(prev.score, 0.1)))`. The fast path hard-codes 0.1. The reference uses `poison_factor` (`calc.py:1278-1287`), which differs only with Matcha, and Matcha is a DLC class (dlc_ref). **This is path-independent**: compile it to a constant list `poison_wbs[]`, appended after everything else.

**F15. Final fold** (§1). Return `(score, nondet)`.

---

## 4. Slot order and repeats (`calc.py:1595-1661`, ref `calc.py:1086-1142`)

`_order_template`:
- If there is a pin, `("pin", -1)` comes first.
- Without PlayingFavourites: every non-None sticker in slot order, then every non-None stamp.
- With PlayingFavourites (`calc.py:1601-1609`):
  - each sticker i whose right neighbour i+1 is a non-None `LeftHumanHand`;
  - the first `LeftHumanHand` sticker;
  - the first `RightHumanHand` stamp at r;
  - stamp r+1, if `r < 4` and r+1 is non-None.

Repeats per entry (`calc.py:1635-1655`):
- `reps = 1`.
- Add `human_boy` if the entry is a stamp in `favourite_stamps`. `human_boy = max(0, pin.var(1) - 1)`, and it is non-zero only if `favourite_stamps` is non-empty and there is a pin.
- Add `overhand[slot]` if the entry is a stamp in `overhand`.
- Containers (`RAM`, `Frankenstein`) get `reps = -1` and no repeats.
- The same instance is applied reps times **consecutively**. Its state accumulates (for example Ruler with Overhand).

`_resolve` (`calc.py:1567-1592`) for a shared, uncloned item:
- `Scissors` → a special entry.
- `LiterarySaga` → None (DLC).
- `Snapshot` → target = `nested[0]`, or a no-op when nested is empty. In practice a Snapshot always has nested items and so is cloned.
- A class in `SUBMISSION_HOOKS` → "dyn" (per call).
- No tile hook and no word hook → None (no step).
- Otherwise `(inst, target, tile_hook, word_hook)`.

Hooks are looked up by `target.cls`. `FAST_HOOKS` (`items.py:1379-1384`) swaps in hooks with the same arithmetic.

Scattered template (`calc.py:1664-1676`):
- `inst_from_state(board metadata scattered_item_state)` if present, else `make_item(t.item, _scatter_level(t))` (`calc.py:1173-1197`).
- Then `is_scattered = True` and `scatter_idx = t.idx`.
- `cable_cars ×` `upgrade(0)` if `is_sticker` (one component): `levels[0] += 1`, `variables[0] += components[0][1]` (`model.py:412-416`).
- Compile the final levels and variables per board tile.

Capybara swaps change `id(stickers)` and the slot identities. Natively, key compiled orders
on the same identity tuple `okey` (`calc.py:1821`). Rebuild the order (cap 512 like
`_ORDERS_MAX`, `calc.py:1479`), or return FALLBACK.

---

## 5. Bones Round poker (`engine/poker.py`)

Only the hand **kind** affects the score. `HAND_POINTS` (`poker.py:12-32`). Kinds reachable from
`poker_hand`: `straight_flush` 800, `four_of_a_kind` 420, `full_house` 160, `flush` 140,
`straight` 120, `three_of_a_kind` 90, `two_pair` 40, `pair` 20, `high_card` 5. The exotic
flush names are never returned.

Definitions (`poker.py:35-53`):
- `cards` = path tiles with suit ∉ {none, joker}, in **path order**. `J` = the number of jokers (suit joker). Suits attach to any glyph.
- `letters` = cards with glyph LETTER, stable-sorted by srep **descending**. `numbers` = cards with glyph NUMBER (fractions excluded), stable-sorted by `number` descending.
- `rank`: numbers use `number`; letters use the alphabet index of the srep, or -1.

`straight_or_flush(list, J, req)` (`poker.py:56-90`). Kind only, order-independent equivalent:
- If `len(list) + J < req`, the result is none.
- For each card `s` in list, `top = rank(s)`. For k=1..req-1, `need = top - k`. Negative needs are simply missing; there is no wrap.
  - `suited_missing` counts the k with no card of `s.suit` at rank `need`.
  - `loose_missing` counts the k with no card of any suit at rank `need`.
- If some s has `suited_missing ≤ J`, the result is `straight_flush`. Python returns at the first such s.
- Otherwise, if some s has `loose_missing ≤ J`, the result is `straight`.
- Otherwise none.
- The `J >= req && cards` branch (`poker.py:62-63`) is unreachable from `poker_hand`.

`best_of_a_kind(cards, J)` (`poker.py:121-171`):
- `J≥4` → 4oak. `J==3` → cards non-empty ? 4oak : 3oak. `J==2 && !cards` → pair.
- Group cards by srep in insertion order. When a group gets a new member and `len+J == 4`, return 4oak.
- Scan the groups in insertion order:
  - The first group of size 3 becomes `trips`.
  - A group of size 2: if `pair` is unset, set it, and if `trips` is set, return full_house. Else, if `pair2` is unset, set it.
- Then:
  - trips: J>0 → 4oak (unreachable); pair → full_house; else 3oak.
  - pair: J==1 → (pair2 ? full_house : 3oak); J==0 → (pair2 ? two_pair : pair).
  - J==2 → 3oak; J==1 → pair; else high_card.

`try_flush(cards, J, req)` (`poker.py:105-118`):
- `len+J < req` → none. `J ≥ req` → flush.
- Otherwise flush if some suit's count + J ≥ req.

`poker_hand(tiles, req)` (`poker.py:174-201`), in order:
1. No cards and no jokers → none.
2. total == 1 → high_card.
3. `J ≥ req` → straight_flush.
4. Letter SoF is SF → SF.
5. Number SoF is SF → SF.
6. kind ∈ {4oak, full_house} → kind.
7. try_flush → flush.
8. Letter straight → straight.
9. Number straight → straight.
10. Otherwise the kind from best_of_a_kind.

Helpers used by item hooks (same file; their semantics belong with the items spec):
- `get_straight(tiles, req)` (`poker.py:212-224`): total ≤ 1 → no. `J ≥ req` → yes. Letters SoF ∈ {SF, straight} → yes. Numbers SoF ∈ {SF, straight} → yes.
- `get_flush` (`poker.py:204-209`) is `try_flush`.
- `get_x_of_a_kind(x)` (`poker.py:227-240`): yes iff `J ≥ x` or the largest srep group count ≥ `x - J`.
- `max_distinct_pairs` (`poker.py:243-267`), keyed by `(glyph, srep)` over cards (non-joker, non-none).
  - Pair count = `G2 + min(J, G1) + (J - min(J, G1)) // 2`.
  - G2 is the number of groups with ≥2 members. G1 is the number of groups with exactly 1 member.

srep equality: intern `ETile.srep` (`model.py:257-297`) per plan into `srep_id[idx]`. Use the
letter code for the letter sort. Non-DLC letters have a single-character srep.

---

## 6. Hook dispatch ABI and the data hooks see

### Applying one item (`_apply_dyn`, `calc.py:1713-1750`; resolved form `calc.py:1927-1946`)
```
if cls == Scissors:  pairs = max_distinct_pairs(path)
                     if pairs == 0: (empty step: nothing)
                     else repeat pairs: push wb(mult, target.var(0)+100)      // items.py:1234-1246
                     return
target = (cls == Snapshot) ? nested[0] (none -> return) : inst                  // Snapshot(Scissors) is a no-op
th, wh, sh = hooks[target.cls]
if th or wh:  open step; for i in 0..n-1: th(target, S, i, ctx); wh(target, S, ctx); close step
if sh:        open step; sh(target, S, ctx); close step                         // separate wb slot
```
The reference splits tile/word/submission into separate steps when a submission hook exists
(`calc.py:1219-1258`). That scores the same, because word hooks write wb, not ts. The only
non-DLC submission hook is `GoldenRecord`, which does `consumables = min(10, consumables+1)`
when the path is non-empty (`items.py:830-833`).

### Step state a hook may read and write (`state.py:11-35`)
- `S.ts[k]` (Packet). Tile hooks write index i via `_tadd` = `add` and `_tmul` = `mul` (`items.py:98-103`). Stiletto writes `scale(ts[i], float32(gdn)/2.0f)` (`items.py:407-411`). JigsawPiece reads `sum(ts)`.
- `S.wb`: set by `_mult(pct)` (mult) or `_add(v)` (additive), overwriting (`items.py:90-95`). A tile hook can set it too (PokerFace, `items.py:372-380`). The word hook runs after the tile hooks in the same step and can overwrite it.
- `S.money` (int, read and write): CreditCard, Sunflower, EmptyJar read it. Dove, Pear, JackOLantern, PocketMoney write it.
- `S.consumables` (int, read and write, capped at 10 on increment): JollyRoger, BarOfSoap, GoldenRecord, HiVisJacket (decrements).
- `ctx.nondeterministic = True`: glitch path (F4), and the ErrorItem tile hook (`items.py:265-272`).

### Ctx fields (`state.py:51-84`; fast values `calc.py:1505-1515`, `1840-1854`)
Per call: `tiles` (path ETiles), `sels`, `words` (MichaelsBook only, `items.py:972-979`),
`stickers`/`stamps`/`character_item` (per-call lists with clones substituted, read by
Arrivals, Departures, Burrito, Chick, StampAlbum, SillyPuppy and Steak through `all_items()`,
`state.py:127-149`), `variable_letter[i]`, `cursed[i]`, `plan`.

Per plan: `grid` (adjacency, `available`, width/height), `grid_number`, `grid_data_number`,
`prev_words` (+ `last_prev_word()` = the last non-skipped word, `state.py:154-158`),
`unpacked`, `hungry_snake`, `martini` (= martini_all), `cursed_bosses_defeated`,
`challenge`, `challenges`.

In the fast path these are None or empty: `groups` (None) and `rng` (None). `all_tiles` is the
same list as `tiles` (`state.py:86-89`). `flags` is `{}` and is never read by non-DLC hooks.

Curse types of a selection (`items.py:118-137`; `model.py:308-340`):
- `Card` if `suit != none` or glyph is card.
- One glyph kind: Chess / Currency / Arrow / Number (number or fraction) / Blank / ScatteredItem.
- `Wobbly` if `variable_letter[i]` or `sels[i].wobbly`.
- Hooks only test membership or the size of the distinct set. A **bitmask** is exact.

`_cursed(ctx,i,lst)` (`items.py:146-152`) returns `ctx.cursed[i]` whenever `_vl_pathdep` is
false. `_vl_pathdep` is true only with EvilMonkey/Bagel/MolluscShell, which are DLC, so it is
always false here.

### Item record fields hooks read (`model.py:358-417`; `item_data.py:14-21`)
- `var(i)` (int, 0 if out of range) and `level(i)` (int, 1 if out of range): up to 2-3 components.
- `colours[0]`, which can be empty, with a per-hook default colour. `slug`, `scatter_idx`.
- `info.cost`, `info.animal`, `rarity`, `len(info.components)`, `levels` non-empty.
- `state.get(key)`. Optional values need a has-flag:

| key | values |
|---|---|
| `count`, `bonus`, `distance`, `used`, `freezes`, `glitch_used`, `red_count`, `blue_used` | int |
| `bonus` (BirthdayCake) | float32-accumulated |
| `target_number`, `dice_number` | int or None |
| `selected_piece` | piece enum or None |
| `chosen_curse` | curse enum or None |
| `mushy`, `broken` | truthy |
| `current_word` | str |
| `letter_counts` | srep → int; compile it to an array over the plan's `srep_id`s, because keys not on the grid are never read |

Path-scattered facts read by Burrito, Chick, SillyPuppy, StampAlbum and Steak come from
`make_item(t.item, t.item_level)`, which is the **raw** export level, not the Cable Car
template (`items.py:155-162`). Compile per tile: `raw_level0`, `n_components`, `cost`,
`animal`, `rarity`, and `slug == hungry_snake / martini`. The last two feed the per-path flags
`wrap` (`items.py:427`, `454`) and `martini` (`items.py:1079`).

---

## 7. Fallback conditions

### Existing: `_score_fast` → `_score_ref` (`calc.py:1755-1756`)
1. `plan.dlc_ref` (`calc.py:777-783`). It is set by any of:
   - a class in `dlc_rules.NEW_ITEM_CLASSES` (`dlc_rules.py:68-105`) among the inventory classes (all items and favourites), the board's scattered item classes, or the nested items of `unpacked`;
   - a Prismatic Crystal pin;
   - any grid tile with a DLC glyph (wire, dice, hyper, domino, zodiac, bracket) or `lowercase`;
   - any tile `extra_types` (Handbag);
   - more than one active challenge.
2. `groups is not None` (multiword or explicit SubmittedWords).
3. `sels_in is not None` (DLC movement).
4. `words is not None and len(words) > 1` (Honeypot or split words).
5. `" " in word.strip()` (a space-separated two-word submit).

Implicit: LiterarySaga resolves to a no-op in fast (`calc.py:1572-1573`), and it is DLC anyway.
DLC also covers Matcha, IceCube, Handbag, EvilMonkey/Bagel/MolluscShell (path-dependent
wobbly), all DLC submission hooks, and dice rolls (`rng`).

### Additional native v1 fallbacks (the Python wrapper returns to `_score_fast`)
Plan-level, decided at compile time:
- **Everything in the existing list above.**
- Any inventory, nested or board-scattered item class that has a Python hook (TILE, WORD or SUBMISSION) but no native port. Classes with no hook at all are no-ops and are fine.
- A registry entry that is not the original function, for example a test monkeypatch. Check `TILE_HOOKS[c] is <expected>` at compile.
- Any state value of an unexpected type, for example a finite Python `float` in an int field (R4), or a non-int variable.
- **Stateful items** (`Bicycle, BirthdayCake, ErrorItem, MichaelsBook, MovieCamera, MushroomUpgrade, MutatingDNA, Neapolitan, NestEgg, Ruler`): portable because state is reset per call. Recommendation for v1: port Ruler, Neapolitan, MovieCamera, Bicycle, ErrorItem, MushroomUpgrade, NestEgg and MichaelsBook. For MichaelsBook, the wrapper passes `current_word ∈ word_list` as a per-call bit. Fall back for BirthdayCake (float32 accumulator) and MutatingDNA (srep dict) until they have dedicated parity tests.
- Containers (RAM, Frankenstein, Snapshot) may be ported as flattened part lists, each part with its own reset state. Otherwise fall back.

Per call, decided at runtime by a status code:
- The okey (pin, sticker and stamp identities) differs from every compiled order (Capybara), when not recompiling.
- The path contains a scattered tile whose class can change `variable_letter`. That means: in `COLOUR_CLASSES` or `CONTAINERS` (`dlc_rules.py:54-55`), or tested at `dlc_rules.py:758-843` (non-DLC ones: RedEnvelope, SpicyPepper, Automobile, Flamingo, SluggishZombie, Jellyfish, CardShark, Queen, TestTube, Microscope, NumbersBunchOfGrapes). For any other path item, wobbly = `recs.vl`. A v2 can precompute a `wob[class_mask][tile]` table instead (see R5).
- `full_moon` plus a chess predecessor: portable (per-tile list of same-srep available tiles). Fall back in v1 if not ported.
- `scale()` gives a value outside int64 (R3).
- Overflow in a raw int computation that Python does unbounded: money arithmetic, `-mod * money`, `var * n` bonus values.

---

## 8. Compiled plan layout (flat, SoA)

```
enum TileType : u8 { NORMAL, RED, BLUE, PURPLE, GOLD, SHINY, VOID, WHITE, PINK, GREEN, CACTUS, GLITCH };
enum Glyph    : u8 { BLANK, LETTER, NUMBER, FRACTION, CHESS, CARD, CURRENCY, ARROW, ITEM, NONE };   // DLC glyphs => fallback
enum Suit     : u8 { S_NONE, CLUBS, DIAMONDS, HEARTS, SPADES, JOKER };
enum Piece    : u8 { P_NONE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING };
enum Method   : u8 { M_NORMAL, M_TAKE, M_EN_PASSANT };
enum Boss     : u8 { REDUCED_LETTER_VALUE, STEALS_MONEY, NEGATIVE_MONEY };
enum Curse    : u16 bitmask { C_CARD, C_CHESS, C_CURRENCY, C_ARROW, C_NUMBER, C_BLANK, C_ITEM, C_WOBBLY };

struct PlanHeader {
  i32 n_tiles, width, height;          // grid.tiles length (storage idx), playable w/h
  i64 money; i32 rack; i32 grid_number, gdn;
  u32 flags;  // HOURGLASS_ODD, BONES, LEXOGRAPHER, PLAYING_FAV, SICILIAN, MARTINI_ALL, KOKESHI,
              // KING_OF_BRIDGE, FULL_MOON, HUNGRY_SNAKE
  i32 cursed_bosses_defeated;
  BossMod bosses[]  {Boss kind; i64 mod;}
  Packet  poison_wbs[]                  // F14, precomputed, additive
  HistWordFacts (for hooks): last_nonskipped {has, first_srep_id, first_letter_idx/-1, first_is_letter},
                             telescope counts per colour, ...
};
// Per grid tile (index = grid idx), SoA:
i64 value[]; u8 tile_type[]; u8 glyph[]; i8 letter[] (0..25 / -1); i32 srep_id[];
i64 number[]; i32 frac_a[], frac_b[]; u8 piece[], white[], suit[];
u8 was_consumable[], was_glitch[], in_void[]; i16 x[], y[];   // engine coords (y top-first)
u8 bits[];          // GLITCH|PINK|ITEM|CHESS|CURRENCY (calc.py:1478)
u8 vl[], cursed[];  // recs (path-independent)
i32 cur_money[];    // F8 increment
i32 scat_entry[];   // -1, or an index into entries (template-resolved scattered item); -2 = no hook
u8  scat_vl_relevant[];  // path-dependent wobbly => fallback (v1)
ScatFacts scat_raw[];    // raw_level0, n_comp, cost, animal, rarity, is_hungry_snake, is_martini
i32 at_xy[width*height]; // (x,y) -> grid idx or -1 (grid.at)
// Grid-wide precomputes for hooks (items spec): avail-by-colour counts / srep histograms,
// adjacency colour sets with and without wrap, etc.

struct ItemRec {           // one per distinct live instance (slot item, nested part, scattered template)
  u16 cls; u16 hook_tile, hook_word, hook_sub;   // 0 = none
  u8 n_comp; i64 var[3]; i32 level[3]; u8 n_col; u8 colours[4];
  u8 is_sticker, stateful, scattered; i32 scatter_idx; u8 slot_flags; // e.g. ARRIVALS_SLOT0, DEPARTURES_SLOT4
  StateInit state;         // typed optional fields (§6), reset per call
  i32 parts_begin, parts_end;   // containers: nested ItemRec range
  i32 snapshot_target;          // Snapshot -> nested[0] index or -1
};
struct OrderEntry { i32 item; i16 reps; u8 kind; /* NORMAL|SCISSORS|CONTAINER */ };
struct CompiledOrder { u64 okey_hash; OrderEntry entries[]; };   // keyed like calc.py:1821
```

Per-call scratch (thread-local, no allocation): `Packet ts[MAXN]; u8 method[MAXN];
i32 move_dist[MAXN]; u8 wobbly[MAXN]; Packet wbs[MAXSTEPS]; bool wb_mult[MAXSTEPS];
i64 money; i32 consumables; bool nondet; StateRT state[n_items]`.

Python wrapper (in `calc.py`, still dispatched through `EnginePlan.score`):
1. Run the `_score_fast` gate (F0), then the native compile cache.
2. `status, kind, v, nd = native.score(cp, path_array, michael_bits, okey)`.
3. If status is FALLBACK, call `_score_fast`.
4. Otherwise return a light result object exposing `.score` (Python int, or `math.inf` / `-math.inf`) and `.nondeterministic`.

Callers that read `.steps` or `.trace()` (app, scorer, replay) must keep the Python path. Add
an explicit `plan.score_fast2(path, word)` used only by the search hot loop instead of
changing what `EnginePlan.score` returns.

---

## 9. Risks / parity traps

- **R1. Hourglass reverses scattered entries too**, but not container parts or reps (`calc.py:1915-1916`, `1918-1925`). Bosses move to the end, after items and before Lexographer and poison.
- **R2. NegativeMoney** gates on `plan.money` but multiplies by the running money (`calc.py:1300-1301`). StealsMoney gates on the running money.
- **R3. `scale` is not clamped** (`packet.py:88-89`). With Stiletto at `gdn/2` > 1, the result can exceed int64 and then flows into a clamped add/mul with unbounded Python ints. Detect and fall back; do not saturate.
- **R4. A finite Python float counts as infinite** in `packet.py` (`is_inf = isinstance float`). It can come from exported state (`_apply_item_state` copies raw JSON, `calc.py:476-499`), for example a `"Bonus": 3.0`. Validate the types at compile and fall back.
- **R5. The path-item wobbly memo is keyed by class set** (`calc.py:1789-1792`), not by instance colours. Python's first-hit colour wins. Any native table must reproduce that, or fall back when two board scattered tiles of the same VL-relevant class have different colours.
- **R6. Poison uses a literal 0.1** in fast (`calc.py:1962`), against `poison_factor` in ref. They are identical only because Matcha forces dlc_ref. Keep the gate.
- **R7. Capybara** mutates `plan.stickers`/`stamps` between calls. `overhand` and `favourite_stamps` stay as built. Arrivals/Departures depend on slot identity (`items.py:475-499`) and must be resolved per compiled order.
- **R8. Single wb slot per step.** The last writer wins. A tile hook that sets wb (PokerFace) is overwritten by the same item's word hook. Scissors pushes one wb per pair.
- **R9. Banker's rounding everywhere** (`scale`, `round_to_int`), the double-precision product in `scale`, and C# truncating division. MSVC builds need `/fp:precise` and `_mul128` (no `__int128`).
- **R10. Plan immutability.** The compiled plan must be invalidated together with `_fastcalc` (`calc.py:982-984`) and excluded from pickling and copying (`calc.py:976-980`). Otherwise a stale native plan silently diverges.

---

## Review corrections

Reviewer pass against the dlc-branch working tree. Every item cites the source it was checked against. Items C1-C4 change behaviour (a native build that follows the text above would diverge). C5-C16 are missing rules or edge cases.

**C1. `int64 -> float32` is double-rounded in Python. `cvtsi2ss` is wrong (§1 build flags, `scale`).**
- `packet.py:88` does `np.float32(a)` on a Python `int`. NumPy converts the int to a double first, then to float32, so values above 2^53 round twice.
- Verified on this machine (numpy 2.5.1): for `x = 2**60 + 2**36 + 1`, `np.float32(x)` gives `2**60`. A direct int64->float32 cast (`np.float32(np.int64(x))`, i.e. `cvtsi2ss`) gives `2**60 + 2**37`.
- Native must compute `float fa = (float)(double)a;`, never `(float)a`.
- The same applies wherever Python calls `np.float32(<python int>)`. In the frame that is `scale`'s operand and the Stiletto factor `np.float32(gdn)` (`items.py:410`, exact for small gdn). The items spec should apply the same rule to `np.float32(t.number or 0)` and similar (`items.py:570`, `617`, `990`).
- Strike the sentence "`int64 -> float` must round to nearest-even, which `cvtsi2ss` does."

**C2. Poker straight ranks: "Negative needs are simply missing" is wrong (§5).**
- `_straight_or_flush` (`poker.py:70-83`) compares `need = top - k` against the actual rank of every card.
- `_rank_value` (`poker.py:41-45`) gives -1 for a letter whose srep is not in `LETTERS`, and `int(t.number or 0)` for numbers. So 0 or a negative number is a real rank, and `None` counts as 0.
- So `need <= 0` can match: 'a' has rank 0, and number tiles can be 0 or negative (Coral tests `number != -1`, `dlc_rules.py:827`).
- Implement this as plain equality on rank, with no special case for negative values.
- Also, `is_number` is taken from `cards[0]` (`poker.py:64`). That is harmless only because each list holds a single glyph kind.

**C3. Word-bonus values and hook addends are unbounded Python ints, not Packets (§0, §1, §7).**
- `WordBonus.value` is whatever the hook computed, and is never clamped. Examples: `-mod * step.money` (`calc.py:1301`), `step.money * inst.var()` (`items.py:723`), `100 + inst.var() * step.money` (`items.py:1176`), `inst.var() * _c_int(total)` (`items.py:532`).
- `_tadd` amounts are raw too (`items.py:102-103`).
- These values only reach a clamp inside `add`/`mul` (`packet.py:37`, `62`), which clamps the *exact* result. So `add(-2**63, 2**63 + 5) == 5`, a finite result.
- The native runtime must carry wb values and addends as checked int64 and return FALLBACK on any overflow. It must not clamp them to ±inf when they are created. §7's "raw int overflow" bullet is right; this makes clear it covers every wb value, the `_tadd`/`_tmul` operands and money.
- `wbs[]` in §0/§8 should be typed "raw int64 (or FALLBACK)", not `Packet`. The only inf wb values are poison values (`P.mul`, `calc.py:1962`); a hook-produced float would already have failed the R4 check.

**C4. The compiled-order key must be compared in full, not by hash (§4, §8 `CompiledOrder.okey_hash`).**
- Python looks up `pc.orders` by `(id(stickers), id(stamps), id(ch))`, then checks every slot item by identity (`calc.py:1624-1631`). `last_order` compares the full `okey` tuple (`calc.py:1821-1823`).
- Python keeps strong references so that ids cannot be reused (`calc.py:1660`, `1827`).
- A `u64 okey_hash` alone can collide and silently pick the wrong order. Keep the compiled orders in a Python dict keyed by the exact `okey` tuple, which holds references to the items, and pass the order handle to native. Or store the full id vector and compare it.

**C5. The `at_xy` table must include void and inactive tiles (§8).**
- `EGrid._by_xy` is built from *all* storage tiles, including `in_void` ones (`model.py:695`). `at()` returns them (`model.py:698-699`).
- `_slide_distance` therefore walks through void tiles; it stops only on `None` or a chess tile (`calc.py:965-971`).
- `_en_passant` can find a pawn on a void tile (`calc.py:943-944`).
- Tiles outside the playable window get coordinates outside `[0,w)x[0,h)` (`model.py:684`). The bounds check in `_slide_distance` (`calc.py:963`) excludes them, and the en-passant `behind` row is always the pawn's own row. So a `w*h` table is enough, provided it includes the void cells.

**C6. Repeat counts can be ≤ 0 (§4).**
- `reps = 1 + human_boy + overhand[slot]` (`calc.py:1642-1646`). `overhand[slot] = st.var() or ...` (`calc.py:763`) can be negative, so `range(reps)` can be empty.
- Store a separate container flag. Do not use `reps == -1` as the container marker, and treat `reps <= 0` on a normal entry as zero applications.

**C7. Order entries can repeat (§4).**
- Under PlayingFavourites, a sticker can be listed twice: once as the left neighbour of a LeftHumanHand, and once as the first LeftHumanHand. This happens when two LeftHumanHands are adjacent (`calc.py:1602-1605`).
- The same instance (or the same per-call clone) is then applied twice, and its state persists between the two applications.
- Also, sticker i must itself be non-None (`calc.py:1603`).

**C8. Containers are not expanded recursively (§3 F11).**
- A container part goes through `_apply_dyn` once (`calc.py:1920-1922`). A nested RAM/Frankenstein is therefore applied as an ordinary item: its own hooks, or none. Its parts are not expanded.
- Scattered containers are routed `_DYN` with reps 1 (`calc.py:1896-1906`) and then expanded the same way.

**C9. The per-call reset covers more than `state` (§3 F3, §8 `StateRT`).**
- `clone()` copies `levels`, `variables` and a *shallow* copy of `state`, plus a fresh `letter_counts` dict (`model.py:394-410`). It also clones nested items.
- Natively, reset `var[]`/`level[]` too, not only the state fields; some hooks may call `upgrade`.
- Hooks that read *other* items through `ctx.stickers`/`ctx.stamps`/`all_items()` see the per-call clones, including state changed earlier in the same call.
- `ctx.unpacked` is `plan.unpacked`: the **original**, uncloned instances (`calc.py:1509-1510`). Hooks that read it must see the compiled initial values.

**C10. Poison should be computed in Python at compile time (§3 F14).**
- It is path-independent, but it uses `P.scale` (C1 applies) on `HistWord.score`. That score is `int(float(raw))` (`calc.py:1401`), so it can exceed int64.
- Every `prev_words` entry counts, **including skipped ones**: there is no `skipped` test at `calc.py:1959-1960`.
- The results are clamped Packets from `P.mul`, so they can be ±inf. Store them as `Packet poison_wbs[]` and fold them with `add`, one at a time. Pre-summing them would change the clamping.
- Recommended generally: compute every plan-constant value (initial `ts`, `vl`/`cursed`, Cable-Car template vars, `overhand`, `favourite_stamps`, boss mods, gdn) in Python at compile and copy it into the native plan. Do not re-derive these in C++.

**C11. Float32 arithmetic must stay float32 per operation (§1, R9).**
- NumPy float32 ops round after every operation: `num * np.float32(-1.1)` (`items.py:647`), `num * np.float32(100.0)` (`items.py:648`, `992`).
- C++ must use `float` temporaries, with SSE and `FLT_EVAL_METHOD == 0`, and must not contract them into FMA (`-ffp-contract=off`; MSVC `/fp:precise` already disables contraction).
- `round_to_int` on a non-finite float32 raises `OverflowError` in Python (`packet.py:94`). Native must return FALLBACK so that Python raises the same way.

**C12. The Selection fast path is exact only when no VL-relevant item is on the path (§3 F2, §7, R5).**
- Confirmed that `dlc_rules.variable_letter` (`dlc_rules.py:733-843`) with `manager=True` adds:
  - the path's scattered instances to `base`;
  - their nested items, for RAM/Snapshot/IceCube (`:739-742`) and for Frankenstein after the colours are collected (`:748-750`);
  - their colours, for `COLOUR_CLASSES` (`:744-747`).
- Without a VL-relevant item, the result equals `recs.vl` (the `manager=False` call), so the v1 rule in §7 is correct.
- The fast memo `(cur.idx, frozenset(path_classes))` (`calc.py:1786-1792`) ignores which instance is on the path, its colours and its nested contents. So `_score_fast` can itself disagree with `_score_ref`. That is a Python bug to record; native parity holds because native falls back to `_score_fast`.
- `dlc_ref` (`calc.py:775-776`) checks only the board item's top-level class, not the nested items of a scattered container's `scattered_item_state`. The native compile check (§7, "no native port") must also walk the nested parts of every scattered template.

**C13. Native must keep the FASTCALC switch (§8 wrapper).**
- With `CWS_NO_FASTCALC=1`, `EnginePlan.score` is `_score_ref` (`calc.py:1978-1989`). The native entry point must not run in that mode, or reference-mode parity runs would silently test native.
- The hot loop calls `plan.score(list(path), "")` (`search.py:1548`) and `plan.score(list(path), word)` for MichaelsBook (`search.py:1564`). Switching to `score_fast2` therefore needs edits at those call sites; `search.py:860` and `1717` stay on Python.

**C14. MichaelsBook's per-call bit (§7).**
- Compute it in Python with the same `word_list` that `_score_fast` builds (`calc.py:1818`): `word.lower().split()`, or a 1-element `words`, which is **not** lowercased.
- The F0 gate tests only `" "` (`calc.py:1755`), so `"a\tb"` reaches the fast path with two words.
- The bit is `bool(current) and current in word_list` (`items.py:974-975`).
- `count` increments once per application, so Overhand and Human Boy repeats compound it.

**C15. Bounds on steps and wbs (§8 scratch).**
- `MAXSTEPS` is not bounded by n. Scissors pushes `max_distinct_pairs` wbs per rep (`items.py:1240-1245`), and reps include `pin.var(1)-1` and Overhand `var()`.
- Use a growable buffer, or return FALLBACK when the buffer is full.

**C16. Minor confirmations and clarifications.**
- `JigsawPiece` uses a clamped `P.add` fold and `== 0` (`items.py:909-912`). So `+inf` plus `-inf` gives the int `0` and triggers the bonus.
- `is_type` treats purple as red and blue (`model.py:204-205`). Any native colour test must use this rule, not `tile_type ==`.
- `CrystalBall.chosen_curse` may name a curse that is not representable (a DLC name). It must compile to "never matches", not to a fallback or a crash (`items.py:728-733`).
- The curse-type lists never contain duplicates (`model.py:308-340`, `items.py:121-122`), so the bitmask plus popcount is exact for Oden and CreakyChair (`items.py:1040-1046`, `713-716`).
- Checked against the source and correct: packet ops (`packet.py:32-94`), chess rules (`calc.py:915-972`), `best_of_a_kind`, `try_flush`, `max_distinct_pairs` (`poker.py:105-267`), slot-order template (`calc.py:1595-1613`), Hourglass reversal scope (`calc.py:1915-1925`), boss quirks (`calc.py:1289-1303`), and the `_c_int` cast (`items.py:535-540`).
