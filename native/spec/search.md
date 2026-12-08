# Native exact search: port spec

Scope: the **deterministic** (no deadline, no cancel) path of
`ExactSearch.run` (`cursed_words_solver/engine/search.py`), the numba kernels in
`engine/_jit.py`, the CSR trie (`engine/trie.py`), and the glue in
`engine/solver.py:exact_find_best_words`. Training uses that path only. The result
must be bit-identical to Python with numba on: same paths, same words, same order, same
tie-breaks, same shortlist, same `(score, nondeterministic)`.

All `file:line` references are to the working tree on branch `dlc` (2026-11-28).
`S` = `engine/search.py`, `J` = `engine/_jit.py`, `TR` = `engine/trie.py`,
`SO` = `engine/solver.py`, `AG` = `sim/game/agent.py`, `WS` = `cursed_words_solver/search.py`,
`QS` = `rules/quest_scoring.py`, `P` = `engine/packet.py`.

---

## 0. Summary of the design

* **Python keeps building the static tables.** That means movement (chess, arrows, portals,
  Full Moon, Hungry Snake, Sicilian), letter matchers (wildcards, item letter
  substitutions) and inventories, exactly as `J._build_tables` does today (`J:485-552`).
  Those rules are large and only run once per search, so they are not hot. Native code
  receives flat arrays, so **no movement or matcher callback crosses the boundary**.
* **Native code runs everything after that.** That is: letter DFS, subset DFS, tier
  merging, the two passes, the accumulator pass, needs_check validation, shortlist, beam,
  scoring through the compiled plan (scorer spec), rank, stable sort, `_distinct` and the
  `limit`.
* **There is one call per search**, made in `exact_find_best_words` (`SO:357`) before
  `search.run`. It returns the final distinct candidate list, or a FALLBACK status, in
  which case the existing Python code runs unchanged.
* Rank is passed as data (`RankSpec`), not as a Python callable.

---

## 1. Callers: what goes in and what is used

### 1.1 The training call chain
`Candidates(effort=0.05, cheap_floor=True)`:
* `AG:62-72`: `WordSearcher(dictionary, time_budget=0)` is created when effort is set.
  `WordSearcher` defaults are `min_len=3, max_len=15` (`WS:155-170`).
* `AG:89-113` `_search`: this **temporarily sets ExactSearch class attributes** and
  restores them in `finally`:
  * `value = max(floor, int(saved[k] * scale))`, where `scale = effort`, or `2*effort` for
    `beam_fixed_width` (`AG:103`).
  * With `cheap_floor`, the `max_exact_paths` floor is `max(500, int(2000*min(1, effort/0.05)))`
    (`AG:104-105`). With Bullseye, `max_exact_paths *= 4` (`AG:100,107-108`).
  * At effort 0.05 this gives: `exhaustive_node_budget=20000`, `min_start_node_budget=1000`,
    `subset_path_budget=20000`, `max_exact_paths=2000` (8000 under Bullseye),
    `beam_fixed_width=32`. `deadline_subset_path_budget` and `enum_cache_size` stay at
    their defaults (`S:1428-1445,1486-1493`).
  * **Native params must be read with `getattr(search, name)` at call time**, inside that
    window. Do not snapshot them at import.
* `WS:180-251` `find_best_words`: `time_budget=0` gives `deadline=None` and
  `perf_deadline=None` (`WS:213-217`). `cancel=None` (sim). `parallel=None` (one worker).
  `rank=search_rank_function(loadout, quest_target)` (`WS:236`). `quest_target` is the
  Bullseye remaining target (`WS:208-212`). `required_indices` comes from
  `validator.required_consumable_indices` and is empty in the sim (only `app.py` sets it).
* `SO:357-450` `exact_find_best_words`:
  * Builds `plan = EnginePlan.build(board, loadout)` and `ExactSearch(plan, trie_for(dictionary))`
    on **every call**; there is no cache (`SO:380-381`).
  * Then `search.min_len = max(search.min_len, min_len)` and
    `search.max_len = min(search.max_len, max_len)` (`SO:382-383`). `part_max_len` is **not**
    updated.
  * Calls `search.run(top_n=0, rank=lambda s: rank_fn(P.to_int(s)))` (`SO:396-398`), then
    `_distinct(candidates, required_indices)` (`SO:399`, `SO:191-204`).
  * Capybara (`SO:410-431`): re-ranks `candidates[:max(top_n*10, 30)]` by expected value,
    with Python `plan.score` over item orderings. Otherwise it builds
    `WordResult(score=float(P.to_int(c.score)), breakdown.nondeterministic=c.nondeterministic, rank_score=float(rank_fn(s)))`
    for `candidates[:top_n]` (`SO:433-444`).
* Sim consumers (`AG:115-133,150-191,309-377`): they read `r.word`, `r.path` and `r.score`
  (float). `_option` (`AG:423-429`) applies `int(round(raw))` and negates under Two Wrongs.
  `words()` calls `_find(top_n)`. `money_words` then calls `_find(board, loadout, 48)`
  **on the same board**, so the identical search runs a second time; only the final slice
  differs (`AG:167`). `placement_words` searches cloned boards with placed rack tiles
  (`AG:353-372`). `item_name_words` / `_pair_name_words` search with a tiny `_NameDictionary`
  trie (`AG:193-203,228,269`).

### 1.2 Outputs that must match
Per search, the sim uses the ordered list `[(path, word, score, nondeterministic)]` after
`_distinct`, sliced to `top_n`. `search.stats` / `info` are only diagnostics
(`WS:239-250`, `debug_path.py:164`), so native code may return them approximately.
`search.last_found` (`S:1658`) is not read by the sim.

---

## 2. Data layouts

### 2.1 CsrTrie (`TR:18-102`)
* `starts: array('i')[N]`, `counts: array('i')[N]`: node `n` owns edge slots
  `starts[n] .. starts[n]+counts[n]` (`TR:1-5`).
* `chars: bytes[E]`: the letter of each edge, `'a'..'z'` (97-122) only; `from_words` drops
  non-ASCII and non-alpha words and lowercases the rest (`TR:61-64`).
* `childs: array('i')[E]` and `is_word: bytes[N]`.
* **Node ids are BFS order**, root = 0 (`TR:72-84`). The children of each node are sorted
  by letter (`TR:77`). Two consequences:
  * Every node at depth d has a smaller id than every node at depth d+1.
  * Within one depth, node id order is lexicographic order of the spelled prefix.
* Derived arrays (`S:162-186` `_numpy_trie`): `edge_keys = parent*32 + (char-97)`, which is
  globally ascending; `parent[node]` and `letter[node]` are used for spelling.
  * `_np_spell(node)` (`S:242-249`) follows parents up to the root.
  * Native code should build `parent[]` and `letter[]` once per trie.
* Child lookup (`J:68-78`) scans a node's edges in order and breaks once the edge letter
  is greater than the target. Any equivalent lookup is fine.
* `word_depths` (`TR:44-55`) is not used by this search.
* **Handle caching:** `CsrTrie` has `__slots__` (`TR:21`), so the native handle cannot be
  attached ad hoc. Add a `_native` slot (and add it to `_CACHES`, `TR:22`), or keep an
  id-keyed dict with an identity check like `J._SPELL` (`J:560-573`).
  * Zero-copy: `array('i')` and `bytes` expose the buffer protocol, so pass
    `memoryview(trie.starts)` etc. to nanobind as `int32` / `uint8` ndarrays.
* `acc_trie = CsrTrie.from_words(plan.accumulator_words)` is rebuilt on every search
  (`S:384`). It is tiny, so a native handle per search is fine.

### 2.2 Score value (`P:1-105`)
* A score is an int64, or `+inf` / `-inf` (Python `float`).
* `to_int` (`P:101-105`) maps `inf` to `INT64_MAX` and `-inf` to `INT64_MIN`.
* Native type: `struct ScoreVal { int64_t v; int8_t inf; }`, where `inf` is 0, +1 or -1.
* Candidate output: return a Python `int` when `inf == 0`, else `math.inf` / `-math.inf`.
  The sim checks int vs float through `P.is_inf` (`P:28-29`).

### 2.3 Tile index sets
* `T = len(grid.tiles)`, and `T <= 64` is required (`J:488`). Paths are bitmasks in
  `uint64` (`visited`, `1 << idx`) and tile ids fit in `uint8`.
* Paths: `std::array<uint8_t, 64>` plus a length, or a small vector, with a hash.
* `max_len <= len(available)` (`S:381`). In the sim, `max_len <= 15`.

---

## 3. Static tables built by Python (per ExactSearch)

Build these with a new `native_inputs(search)` that reuses `J._build_tables` (`J:485-552`)
and caches the result in `search.__dict__`, as `J.tables` does (`J:473-482`).

Current per-inventory key: `J.tables` caches by `(id(inv), max_len, honeypot)` (`J:476`).
Native code needs **several inventories**, listed below. All are `_Inventory` objects from
`S:114-136`.

| name | inventory | used by |
|---|---|---|
| `M_base` | `search.base_inv` | pass A matchers (`S:1388`) |
| `M_super` | `search.super_inv` | pass B (`S:1395`), accumulator pass (`S:1407`), beam (`S:1520,1575,1597`) |
| `M_tix[k]`, k < NT | `invs[k]` from `J:502-509` (class subset k) | `valid_word` (`S:788`, `inventory_for` `S:415-425`) |

`M_tix[0]` is `base_inv` (`S:372`, `J:505`).

### 3.1 Movement tables (`J:490-512,531-545`; semantics `S:439-482`)
* `classes`: the sorted move/letter item classes found on **any** tile (in-void tiles too:
  `J:494-496`). `NT = 1 << len(classes)`. If `len(classes) > 5`, FALLBACK (`J:497-498`).
  If `super_inv.classes - base_inv.classes` is empty, then NT = 1 and
  `inv_bit` is all zeros (`J:491,510-511`).
* `inv_bit[T]` (int64): the class bit for an item tile, else 0 (`J:499-501`).
* Per table k: `portal[k][T]` (bool), `moon CSR (off[k][T+1], dat)` and
  `prim CSR (off[k][T+1], dat)`. Each list is already filtered to clickable and
  allowed tiles, deduplicated, without self, and **stably sorted by descending
  `tile.value`** (`S:477-479`).
* `all_allowed[]` = `search._available_allowed`: the allowed available tiles, stably sorted
  by descending `value` over `grid.available` order, which is idx order (`S:411`, `M:696`).
* The table for a path is `tix = OR of inv_bit[i] over the path`.
  * This is `_tables_for(visited)` (`S:427-435`). That function masks by
    `_item_mask`, which covers all item tiles (`S:374`), but `inventory_for` keeps only move
    and letter classes (`S:415-420`), so the OR of class bits is equivalent.
  * Pass A uses path-dependent movement too: `dynamic_inv` is a property of the search,
    not of the pass (`S:935-943`).

**moves(idx, visited, tix) -> ordered list** (`S:939-953` is the reference; `J:22-65`):
```
out = []
if portal[tix][idx]: out = [j in all_allowed (order) if !visited(j)]
for j in moon[tix][idx]: if !visited(j) && j not in out: out.push(j)
if out nonempty:
    for j in prim[tix][idx]: if !visited(j) && j not in out: out.push(j)
    return out
return [j in prim[tix][idx] if !visited(j)]
```
`j not in out` is a linear scan, or a local bitmask. Beam and finale use the same function
(`_path_moves`, `S:1181-1193`).

### 3.2 Matcher tables (`J:513-530`)
* `D = max(1, search.max_len)`.
* `m_wild[T*D*2]` (bool) and `m_mask[T*D*2]` (26-bit letter mask; bit c is letter `'a'+c`).
* Index `(i*D + d)*2 + a`, where `d` = position of tile `i` in the (part) word and `a` =
  ascending slot.
  * If `inv.number_go_up`: `a=1` means "numbers so far strictly ascending", `a=0` means not.
  * If not NGU: both slots are equal and the code always reads `a=1` (`J:206`, `J:528`).
* Depth sensitivity: `_matcher` is re-evaluated per depth only for NUMBER / FRACTION tiles,
  or when Flamingo or Microscope is active (`J:517-527`). Otherwise depth 0 is copied.
* **FALLBACK if any matcher has multi-letter tokens** (Queenie `"qu"`, `S:729-730`;
  `J:525-526`). The token semantics in §10 are for phase 2.
* For `M_tix`, build the same loop with `inv = invs[k]`. **Build these only if needs_check
  can happen**: `two_pass`, `super_inv.number_go_up` or `acc_trie` (§5.6). They cost
  roughly `NT * T * (1..D) * (1..2)` `_matcher` calls.

### 3.3 Other per-tile arrays
* `is_num[T]` = `t.is_number()` (NUMBER or FRACTION, `model.py:248-249`), and
  `num_val[T]` (double) = `t.number_float()` (`model.py:299-306`). These are the same as
  `J:550-551`.
* `value[T]` (int64) = `tile.value`, an int (`model.py:183,517,625`), possibly negative
  (void).
* `path_bad_mask` (uint64): bit i is set when `path_allowed` would reject tile i
  (`S:863-878`). This is **not** the same as `allowed_tile`:
  * `allowed_tile` uses an `if/elif` chain (`S:396-403`), so with Chromaphobia **and**
    Cursophobia, cursed NORMAL tiles stay movable but are rejected at `path_allowed`.
  * The mask: Chromaphobia sets bits for tiles with `tile_type != NORMAL`; Chromaphilia for
    `== NORMAL`; Cursophobia for `plan.is_cursed(t)`. Uses `search.challenges`.
* `up_center`: `search.up_and_up_center` if `"UpAndUp" in challenges` and not None, else -1
  (`S:869-870`).
* `pickup_mask` (uint64): available G_ITEM tiles whose `ITEMS[item].cls` is a move or letter
  class (`S:1391-1394`, also the beam's `pickup` at `S:1523-1526`).
* Flags:
  * `two_pass = super_inv.classes != base_inv.classes` (`S:1383`)
  * `ngu_super = super_inv.number_go_up` (`S:1415,1527`)
  * `ngu_base`, `ngu_super_tab`: the `ngu` flag of each matcher table (`J:514`)
  * `word_scored = "MichaelsBook" in plan.item_classes` (`S:1530`)
  * `two_wrongs = "TwoWrongs" in challenges` (`S:1466`)
* `min_len` / `max_len`: `search.min_len` / `search.max_len` **at call time** (`S:377-381`,
  `SO:382-383`).

---

## 4. Native API (nanobind)

```python
# engine/native_search.py (new glue)
tr  = native.Trie(starts:int32[N], counts:int32[N], chars:uint8[E], childs:int32[E], is_word:uint8[N])
tab = native.SearchTables(T, D, min_len, max_len, all_allowed:int32[], NT,
        portal:bool[NT,T], moon_off:int64[NT,T+1], moon_dat:int32[], prim_off:int64[NT,T+1], prim_dat:int32[],
        inv_bit:int64[T], m_base:(bool[],int32[],ngu), m_super:(...), m_tix:list|None,
        is_num:bool[T], num_val:float64[T], value:int64[T], pickup_mask:uint64, path_bad_mask:uint64,
        up_center:int, two_pass:bool, ngu_super:bool, word_scored:bool, two_wrongs:bool)
status, reason, cands, stats = native.search(
        tr, acc_tr_or_None, tab, compiled_plan,          # compiled_plan: scorer spec handle
        exhaustive_node_budget, min_start_node_budget, subset_path_budget,
        max_exact_paths, beam_fixed_width,
        rank_kind, rank_target,                           # §8
        required_mask, limit)                             # _distinct + slice (limit 0 = all)
# cands: list[(tuple[int,...] path, str word, int|float score, bool nondet)], already sorted + distinct
```

`compiled_plan.score(path_ptr, n, word_or_null) -> (ScoreVal, nondet)` is called
in-process. Release the GIL for the whole call. The word is needed only when
`word_scored` is set: `items.py:972-978` (Michael's Book) is the only scorer hook that reads
`ctx.words`, and `ctx.words = word.lower().split()` (`calc.py`, in `_score_fast`).

**Gate (FALLBACK to `search.run`)**, all checked in Python before the call:
* `deadline` or `cancel_check` is set (`S:898,1073,1355`).
* `parallel` (`SO:387`).
* `search.dlc_mode` (`S:409,1638`).
* `search.finale` (`S:388,1376`).
* `search.honeypot` (`S:382`; `J:488`).
* `T > 64`, more than 5 classes, or tokens (`J:488,497,525`). In other words,
  `_build_tables` returns None.
* `compiled_plan` is None (scorer not ported).
* `rank` is not one of the three known kinds (§8).
* Capybara: the native search may still run with `limit=max(top_n*10,30)`, and the EV
  stays in Python (`SO:410-431`).
* `USE_JIT` is off or numba is missing. In that case Python results are still identical,
  so native may run anyway.

---

## 5. `run()` deterministic algorithm, in order

Reference: `S:1621-1728`, `S:1351-1426`, `S:1288-1336`.

### 5.1 Ordered found-map
* `found` is an **insertion-ordered map** Path -> WordRef, plus a `needs` flag (the
  Python `needs_check` set).
* WordRef is either (trie, node) or an empty string (the accumulator pass) or a validated
  string.
* Python dict semantics apply:
  * Assigning to an existing key keeps its position.
  * `pop` removes the key; the remaining keys keep their order (`S:1672`).
* Use `vector<Entry>` + `unordered_map<Path, idx>`, with tombstones for erased entries.

### 5.2 Tiers per pass: `_enumerate_tiers(inv, pickup)` (`S:1288-1336`)
```
order = all_allowed                                    # S:1295 (starts=None)
n = len(order)
per_start_nodes = max(min_start_node_budget, exhaustive_node_budget // max(1,n))   # S:1298
fixed_paths     = max(min_start_node_budget, subset_path_budget // max(1,n))       # S:1305
exhaustive = true
for start in order:
    part = letter_dfs(trie, M, starts=[start], pickup, budget=per_start_nodes)     # S:1313-1316
    if part.budget < 0:                                 # stats.extra["exhaustive"] False, S:1317
        sub, complete = subset_dfs(trie, M, [start], pickup, budget=fixed_paths)   # S:1323-1326
        for (p,w) in sub (emit order): if p not in part (or part[p] empty): part[p] = w   # S:1328-1330
        exhaustive &= complete                          # S:1332
    for (p,w) in part (order): if p not in found (or found[p] empty): found[p] = w       # S:1333-1335
return found, exhaustive
```
**The letter DFS budget overflowing does not by itself make the tier non-exhaustive**;
only an incomplete subset tier does (`S:1332`). Paths from different starts are disjoint
(`path[0]`), so the outer merge is a plain append.

### 5.3 Passes: `_enumerate_uncached` (`S:1371-1426`)
```
found, ex = tiers(M_base, pickup=0)                    # S:1388
if two_pass:                                           # S:1390-1400
    extra, exB = tiers(M_super, pickup=pickup_mask)
    for p in extra (order): if p not in found: found.append(p, w); needs[p]=1
    ex &= exB
if acc_trie:                                           # S:1401-1412
    acc = letter_dfs(acc_trie, M_super(honeypot off), starts=all_allowed, pickup=0,
                     budget=exhaustive_node_budget)    # single call, whole budget (S:1407, J:610)
    for p in acc (order): found[p] = EMPTY; needs[p]=1  # overwrite in place or append
    # acc exhaustiveness is ignored: S:1423 overwrites stats.extra["exhaustive"]
if ngu_super:                                          # S:1415-1422
    for p in found: nums = [num_val[i] for i in p if is_num[i]]
                    if any(nums[k] <= nums[k-1]): needs[p]=1
exhaustive = ex
```

### 5.4 Beam (only if `!exhaustive`) (`S:1647-1657`; §7)
`beam_found = beam(width=beam_fixed_width)`. This runs before needs_check validation and
does not read `found`.

### 5.5 Validation of needs_check (`S:1667-1674`)
For every path with `needs`: `w = valid_word(p)` (§6). If none, erase it; else
`found[p] = w`, keeping its position. Iteration order does not matter.

### 5.6 Shortlist (`S:1677-1691`, `S:1447-1480`)
`items = found` in order. Apply `_shortlist` only if `len(items) > max_exact_paths`
(strictly greater).
```
proxy(p) = (sum(value[i] for i in p) as int64, len(p))
ranked   = stable_sort(items, by proxy DESC)           # Python sorted(..., reverse=True) is stable
best_per_word = ordered map word -> first p in ranked order
per_word = [(p,w) for w,p in best_per_word]            # insertion order
if !two_wrongs:
    groups = [ranked[: max_exact_paths//2], per_word]
else:
    q = max_exact_paths//4
    low_per_word = ordered map word -> first p iterating ranked REVERSED
    groups = [ranked[:q], reverse(ranked)[:q], per_word, low_per_word as (p,w)]
keep = ordered map path -> word
for i in 0 .. max(len(g))-1:
    for g in groups:
        if i < len(g) and len(keep) < max_exact_paths: keep.setdefault(g[i].p, g[i].w)
items = keep (order)
```
* Word equality is **string** equality. Words from the accumulator trie and the dictionary
  trie can be equal strings, so intern strings, not (trie, node) pairs.
* `reverse(ranked)` is the reversed list, not a re-sort.

### 5.7 Score loop (`S:1692-1718`)
```
scored = []
for (p,w) in items:
    if w empty: w = valid_word(p); if none: continue      # S:1708-1711 (cannot happen after 5.5; keep)
    if path_bits(p) & path_bad_mask or (up_center>=0 and !(path_bits & bit(up_center))): continue   # S:1712
    r = plan.score(p, word_scored ? w : "")               # S:1717 (" " in w impossible: honeypot is gated)
    scored.push({p, w, r.score, r.nondet})
for (p,c) in beam_found (order): if p not in {c.path for c in scored}: scored.push(c)   # S:1721-1723
stable_sort(scored, by rank(c.score) DESC)                # S:1725-1726
```

### 5.8 `_distinct` + limit (`SO:191-204`, `SO:399`, `SO:433`)
Walk `scored` in order. Skip a candidate whose word was already seen, or for which
`required_mask` is set and `(required_mask & path_bits) != required_mask`. Stop at `limit`.
`FINALE_WORD` keying (`SO:197`) cannot occur because the finale is gated.

---

## 6. `valid_word(path)` (no finale, dlc or honeypot) (`S:776-826`)
```
tix = OR inv_bit[i] over path            # inventory_for (S:415-425) == invs[tix] (J:503-509)
M   = M_tix[tix]
if acc_trie: w = part_word(acc_trie, M, path); if w: return w      # S:789-793
return part_word(trie, M, path)                                    # S:794-796

part_word(tr, M, path):                  # S:806-826
    n = len(path); if n < min_len or n > max_len: return none
    asc = all(nums[k] > nums[k-1]) over num_val of is_num tiles in path order   # whole path, S:816-817
    a = asc ? 1 : 0                     # non-NGU tables have equal slots
    S = {0}
    for i, t in enumerate(path):
        S = advance(tr, S, M.wild[(t*D+i)*2+a], M.mask[...])         # S:820-823
        if S empty: return none
    w = min{ n in S : is_word[n] }      # NodeSets.make (S:314-315)
    return w < 0 ? none : spell(tr, w)
advance(S, wild, mask):                 # _np_advance / J._adv_kernel (S:189-239, J:426-454)
    wild: all children of every node in S
    else: for each letter c in mask: child(s, c) for s in S (if present)
    # Without tokens no duplicates occur (children of distinct nodes are distinct).
    # Order is irrelevant to every consumer: only emptiness and min word node are read.
```
`NodeSets` interning and memoisation (`S:252-350`) is a performance device only; its reset
(`S:332-337`) never changes results. Native code may memoise `(set_id, wild, mask) -> set`
per trie, or not.

---

## 7. Beam (deterministic: one pass) (`S:1495-1619`)
```
inv tables: M_super, always slot a=1 (S:1575,1597 pass True)
loose  = ngu_super                                  # S:1527
widths = [beam_fixed_width]                          # S:1531 (width arg None)
found_b = ordered map path -> Candidate
score_cache = {}                                     # S:1543-1550: plan.score(path, "") -> (score, nondet)
record(p, S, res):                                   # S:1555-1566
    if p in found_b or len(p) < min_len or minword(S) < 0: return
    w = (loose or (path_bits(p) & pickup_mask)) ? valid_word(p) : spell(minword(S))
    if w and path_allowed(p):
        if word_scored: res = plan.score(p, w)      # Michael's Book reads the word
        found_b[p] = (p, w, res.score, res.nondet)
beam = []
for s in all_allowed:                                # S:1574-1580
    S0 = advance({0}, M_super[(s*D+0)*2+1]); if empty: continue
    res = score((s,)); beam.push((rank(res.score), (s,), S0)); record((s,), S0, res)
for depth in 1 .. max_len-1:                         # S:1583
    nxt = []
    for (_, p, S) in beam:
        vis = path_bits(p)
        for j in moves(p[-1], vis, tix=OR inv_bit over p):           # _path_moves S:1592
            q = p+(j)                                 # `seen` (S:1594-1596) never hits: q's prefix is unique
            S2 = advance(S, M_super[(j*D+depth)*2+1]); if empty: continue
            res = score(q); nxt.push((rank(res.score), q, S2)); record(q, S2, res)
    if nxt empty: break
    stable_sort(nxt, by key DESC); beam = nxt[:width]                 # S:1605-1606
return found_b
```
* Every extension is scored with `""`: about `width * branching * depth` scorer calls,
  which dominates training searches that are not exhaustive.
* `score_cache` cannot hit within one pass.
* **Python quirk to replicate**: a path with no pickup tile, and with NGU off, takes its word
  from the `super_inv` node set (`S:1558-1561`). If the board has a scattered letter item,
  that word can rely on the item's letter rules without the path containing the item.
  This is a superset (inexact) word. Do not fix it in native code; parity requires the
  same behaviour. Report it upstream.

---

## 8. Rank (`QS:90-123`, `SO:384,397`, `S:1514,1553,1579,1601,1725`)
Every rank use is `rank_fn(float(to_int(score)))`: `run` receives
`lambda s: rank_fn(P.to_int(s))`, and the beam applies `to_int` again, which is idempotent.
`search_rank_function` (`QS:114-123`) returns one of:

| kind | when | `key(x)`, with `x = (double) to_int(score)` |
|---|---|---|
| 0 IDENT | default | `x` (`float`) |
| 1 NEG | `two_wrongs_active` (`QS:121-122`) | `-x` |
| 2 BULLSEYE(t) | `bullseye_active` and target > 0 (`QS:118-120`, `_resolve_quest_target` `QS:75-87`) | `x == trunc(t) ? 1e15 + x : -fabs(x - t)` (`QS:90-96`) |

* `int(round(x)) == int(t)`: x and t are integral doubles, so an exact double compare is
  equivalent.
* The target can come from the module global `_quest_search_target` (`QS:81`). Resolve it
  in Python at call time.
* Detect the kind by adding `search_rank_spec(loadout, quest_target) -> (kind, target)`
  next to `search_rank_function`, and use both from `WS:236`. Do not introspect lambdas.
* `int64 -> double` must round to nearest-even (C++ default, SSE2). Do not compile with
  `-ffast-math` or `/fp:fast`.
* Sorts are **stable** and descending: `std::stable_sort(v, [](a,b){return key(a) > key(b);})`
  matches Python `sort(reverse=True)`, which keeps equal keys in input order. NaN cannot
  occur.
* `1e15 + x` is computed in double. C++ gives the identical IEEE result.

---

## 9. Kernels in detail (deterministic, no tokens or honeypot)

### 9.1 Letter DFS (`S:882-1053`; kernel `J:93-255`, entry `J:603-621`)
Recursive form; the kernel is an explicit stack with identical order.
```
budget = budget0; emits = []
dfs(idx, node, depth, vis, tix, last, hasl, asc):          # S:961-986
    budget -= 1; if budget < 0: return                       # S:968-970 (nodes++ for stats)
    len = depth+1
    if is_word[node] and len >= min_len and (pickup==0 or vis & pickup):   # S:973-978
        emit(path[0:len], node)                              # first emit of a path wins (J:576-590)
    if len >= max_len: return                                # S:979 (max_len := max(1,max_len), J:613)
    for nxt in moves(idx, vis, tix):                         # S:990
        if is_num[nxt]: n_asc = asc and (!hasl or num_val[nxt] > last); last=num_val[nxt]; hasl=1   # S:991-995
        a = (n_asc or !ngu(M)) ? 1 : 0                       # J:206
        wild, mask = M[(nxt*D+len)*2+a]                      # pos = len (S:989,996)
        path[len] = nxt
        children of node: wild -> CSR order (S:1007-1011); else ascending letters in mask (S:1013-1018)
            dfs(nxt, child, len, vis|bit(nxt), tix|inv_bit[nxt], n_last, n_hasl, n_asc)
        if budget < 0: return                                # S:1020 (checked after each move, not each child)
for start in starts:                                         # S:1023-1048
    a=1; wild,mask = M[(start*D+0)*2+1]
    for child of root: dfs(start, child, 0, bit(start), inv_bit[start], num_val[start], is_num[start], true)
    if budget < 0: break                                     # between starts only (J:253)
exhaustive = budget >= 0                                      # S:1049, J:617
```
* The emitted word for a path is `spell(node)` of its **first** emission.
* DFS explores letters in ascending order at each position, so this is also the
  lexicographically smallest matching word. It equals the subset tier's min-node word.
* After the budget goes negative, nothing more is emitted. Stopping early is
  result-identical; only `stats.nodes` changes.

### 9.2 Subset DFS (`S:1055-1173`; kernel `J:258-423`, entry `J:624-640`)
```
sdfs(idx, S, depth, vis, tix, last, hasl, asc):              # S:1133-1160
    budget -= 1; if budget < 0: return
    len = depth+1
    if len >= min_len and (pickup==0 or vis&pickup):
        w = minword(S); if w >= 0: emit(path[0:len], w)       # setdefault; a tile path is visited once
    if len >= max_len: return
    for nxt in moves(idx, vis, tix):
        update asc as 9.1; a; wild,mask = M[(nxt*D+len)*2+a]
        S2 = advance(S, wild, mask); if empty: continue       # no budget charged (S:1153-1155)
        path[len]=nxt; sdfs(nxt, S2, len, ...)
        if budget < 0: return
for start in starts:                                         # S:1162-1170
    S0 = advance({0}, M[(start*D+0)*2+1]); if empty: continue
    path[0]=start; sdfs(start, S0, 0, bit(start), inv_bit[start], num_val[start], is_num[start], true)
    if budget < 0: break
complete = budget >= 0                                       # S:1173, J:640
```
* Node sets can reach tens of thousands of nodes on wildcard chains. The kernel keeps one
  stack buffer (`J:271,369-402`). Native code should do the same, or intern the sets.

### 9.3 Things that do not matter for results (safe to drop)
* `stats.*`, `subset_paths_visited`, `tier`, `beam_width`, `beam_found`.
* The `_enum_cache` LRU (`S:1351-1369`): a hit returns the same data.
  * **Caveat**: the key holds `self.challenge` (the primary challenge only) and not
    `self.challenges` (`S:1346-1349`), while `allowed_tile` and Sicilian read `challenges`
    (`S:393-403,466`). Two searches on an identical board that differ only in a secondary
    challenge can therefore receive a stale cached enumeration in Python.
  * Native code without a cache would be "more right" and differ. Parity tests should set
    `ExactSearch.enum_cache_size = 0`, or native code should copy the cache key exactly.
* `NodeSets` memo and lock.

---

## 10. Phase 2 (currently FALLBACK): exact semantics to port later

* **Tokens (Queenie `"qu"`)**: `_matcher` adds the token `"qu"` when the tile string is
  `"q"` and the inventory has Queen (`S:729-730`). Queenie is the character `'queenie' -> Queen`
  (`item_data.py:387`), so **every board with a q goes to Python for that character**.
  * Letter DFS: tokens are tried **before** letters, through `trie.walk(node, "qu")`. Each
    token recurses once and appends the whole token (`S:999-1004`, root `S:1028-1033`).
  * Node-set advance: the token results are appended after the letter results, then
    `np.unique` is applied (sorted and deduplicated) (`S:223-238`). Since only
    `min` and emptiness are read, any dedup works.
* **Honeypot**: the letter DFS with a second word restarting at the root. This means
  `" "` in the spelling, `part_start`, `total_max = len(available)`, `part_max_len`, and the
  rule "a later non-split spelling replaces a split one" (`S:955-986`). The split paths
  then need `needs_check` (`S:1413-1414`), the splits in `valid_word` (`S:797-803`) and
  `_score_split` through `WordRules.concatenated` (`S:851-861`). That last step scores with
  `words` and `groups`, so it goes through `_score_ref` (`calc.py:1755`). The scorer must
  support groups first.
* **Michael's finale**: `enumerate_finale` (`S:1206-1286`) and `finale_valid` (`S:1195-1204`).
* **DLC boards**: `needs_dlc_search` (`dlc_search.py:62-76`) routes to `DlcSearch.run`.
* **Matcher / move tables in C++** (to drop the Python table build): the rules are
  `_word_string` `S:146-159`, `_matcher` `S:720-753`, `_is_wildcard` `S:755-772`,
  `move_tables` `S:439-482`, chess `S:534-694`, arrows `S:696-716`,
  `EGrid.adjacent` `model.py:701-725`, and `_Inventory` `S:114-136`. Validate them against
  the Python table builder, array for array.

---

## 11. Boundary crossings, and how each is removed

| Python callback today | Where | Native replacement |
|---|---|---|
| `rank` lambda (per candidate and per beam entry) | `S:1514,1579,1601,1726` | `RankSpec` enum (§8) |
| `plan.score` (each scored path and beam extension) | `S:1548,1564,1717` | compiled plan (scorer spec), in-process; FALLBACK the whole search if the plan does not compile |
| `valid_word` (needs_check, beam pickup/loose, acc) | `S:1670,1559,1705-1709` | native `part_word` with `M_tix` tables (§6) |
| `path_allowed` | `S:1562,1712` | `path_bad_mask` + `up_center` |
| `_matcher` / `_is_wildcard` | `S:923,1099,1575,1597,821` | prebuilt `M_*` tables |
| `move_tables` / `_tables_for` / chess | `S:941,1119,1183` | prebuilt per-tix CSR |
| `NodeSets.step` / `_np_advance` | `S:321-341,189-239` | native set advance |
| `_score_split` / `WordRules` | `S:851-861` | FALLBACK (honeypot) |
| `dlc().run` | `S:1639` | FALLBACK |
| `cancel_check` / `time.perf_counter` | many | FALLBACK when set |
| Capybara EV (`plan.score` per ordering, mutating `plan.stickers`) | `SO:410-431` | stays in Python after native returns `limit=max(top_n*10,30)` |

The only Python work left per search is `EnginePlan.build`, `ExactSearch.__init__`, the
table build and the compiled-plan build. These are once-per-search costs; measure them.
If they dominate, cache by board and loadout fingerprint, or port §10's table rules.

---

## 12. Parity test plan
1. Shadow-compare, following `tests/engine/test_jit_parity.py`. Run `search.run(top_n=0, rank=...)`
   followed by `_distinct`, then the native search, with `ExactSearch.enum_cache_size = 0`.
   Compare the full ordered lists of `(path, word, score incl. int vs inf, nondet)`.
2. Cover these cases:
   * Effort budgets 0.02, 0.05 and 1.0, with `cheap_floor`.
   * Bullseye (×4 paths, BULLSEYE rank) and Two Wrongs (shortlist 4-group branch, NEG rank).
   * Boards with more than `max_exact_paths` paths (shortlist).
   * Boards where the subset tier overflows (beam).
   * Scattered move/letter items (two_pass, `M_tix`, the beam quirk).
   * Number Go Up (ngu needs_check), Microphone / Bar Chart (acc trie) and Michael's Book
     (word_scored).
   * Chromaphobia + Cursophobia together (`path_bad_mask` vs `allowed_tile`) and UpAndUp.
   * Hungry Snake, Full Moon, chess and Sicilian boards (these exercise the tables only).
3. Replay real sim steps: run `CWEnv` with both engines and assert identical `WordOption`
   lists every step.

## 13. Biggest risks
1. **Ordering**: found-map insertion order, merge rules (`if not part.get(p)`), stable
   descending sorts and shortlist interleaving. Any deviation changes tie-breaks, which are
   frequent.
2. **The beam is the score-call hotspot.** Its words for non-pickup paths come from
   `super_inv` (a Python quirk that must be kept), and its scores use `""` except under
   Michael's Book.
3. **Fallback coverage**: Honeypot, Queenie with a q tile, DLC boards and more than 5 item
   classes all go to Python. If training characters hit these often, the speedup is lost;
   measure the fallback rate first.
4. **Stale `_enum_cache` key** in Python (§9.3) can make Python itself non-reproducible
   across loadouts. Disable it in parity runs.
5. **Mutable class-attribute budgets** (`AG:97-113`): read them at call time.
6. **Per-search Python setup** (plan build, tables) may become the new bottleneck once
   enumeration and scoring are native. The repeated `_find(48)` in `money_words` doubles
   it (`AG:167`).

---

## Review corrections

Checked against the working tree on `dlc` (2026-11-28). Everything not listed here was
verified as correct: the tier and pass merge rules, the shortlist, beam ordering, rank kinds,
the effort budgets (20000 / 1000 / 20000 / 2000 / 32), kernel visit order and budget points,
and `_distinct`.

### C1. `valid_word` inventory is not `M_tix[inv_bit-OR]` when NT == 1 (wrong semantics)
`inventory_for(path)` (`S:415-425`) keys on the **class set of the path's item tiles**, and
`_Inventory.__init__` **appends the scattered item's default colours** for Flamingo,
RedEnvelope, SpicyPepper and Automobile even when that class is already owned (`S:121-125`).
If the board holds a scattered item whose class the player already owns, then
`super_inv.classes == base_inv.classes`. In that case `two_pass` is False and `_build_tables`
takes the non-dynamic branch, so `inv_bit` is all zeros and `invs == [base_inv]`
(`J:491,510-511`). However, `inventory_for(path)` for a path through that tile returns
`_Inventory(plan, {cls})`, which has **extra colours**, so its matcher differs from
`base_inv`. The same applies to `super_inv` itself (`S:371`).
* Fix: give `valid_word` its own class bits. Set `vw_bit[i]` = the bit of the move or letter
  class of item tile i, computed **always** and not only when dynamic. Index `M_vw[k]` by the
  inventory `search.inventory_for(classes of k)`, the same `_inv_cache` objects. Movement keeps
  using `inv_bit` and `tix`; movement never reads colours (`S:534-716` reads only
  `hungry_snake`, `king_of_bridge` and `television`).
* Alternative: FALLBACK when `not two_pass` and `pickup_mask != 0` and the item class is
  one of the four colour classes.

### C2. When the `M_tix` / `M_vw` tables are needed (missing case)
§3.2 says to build them only when `two_pass`, `ngu_super` or `acc_trie` holds. The **beam**
also calls `valid_word` for every recorded path that contains a pickup tile (`S:1558-1559`),
and that can happen with `two_pass == False` (see C1). Build the tables whenever
`two_pass or ngu_super or acc_words or pickup_mask != 0`, or build them lazily.

### C3. The gate must cover every matcher table, not one `_build_tables` call
Python runs a separate `tables(search, inv)` call for `base_inv` (pass A), for `super_inv`
(pass B, the accumulator pass and the beam), and implicitly for each `inventory_for` subset
(`valid_word`). A scattered Queen item adds the `"qu"` token **only** to `super_inv` and to
the subsets that hold it (`S:729-730`). In that case Python runs pass A in numba and pass B
in pure Python, with identical results. Native code must FALLBACK if **any** of
`M_base`, `M_super` or `M_vw[k]` has tokens.
* `_build_tables` loops over `grid.tiles` (`J:518`), so a `q` on an **in-void** tile also
  causes FALLBACK under Queenie. Count this when measuring the fallback rate.

### C4. Up And Up sentinel (edge case)
`up_and_up_center` comes from `_extra_int` (`calc.py:138-145`) and can be **any int,
including -1 or a value >= T**. Python rejects every path when the center is not None and not
in the path (`S:869-870`). Using `-1` to mean "no check" in §3.3 is therefore wrong when the
export holds -1. Pass `up_active: bool` and `up_center: int` separately.
* If the center is outside `[0, T)`, every path fails `path_allowed`.
* Never compute `1ull << up_center` for values outside 0..63; that is undefined behaviour.
* Apply the same care to `required_indices`: an index >= 64 cannot go in a mask, and an
  index >= T makes `_distinct` return `[]` (`SO:198`).

### C5. Always pass the word to the scorer in the main score loop
`S:1717` calls `plan.score(list(p), word)` for **every** enumerated path; the beam is the
only place that passes `""` (`S:1548`), and it re-scores with the word only under Michael's
Book (`S:1563-1565`). §5.7's `word_scored ? w : ""` is correct for the current non-DLC
hooks: only `items.py:972-978` reads `ctx.words`, while Weightlifter and Twinsies
(`dlc_items.py:789-797,1160-1164`) force `dlc_ref`. Still, it ties search parity to a
scorer detail. Pass `w` unconditionally in §5.7, and keep `""` plus the Michael's Book
re-score in the beam, exactly as Python does.

### C6. Scorer routing that must also cause FALLBACK (missing gate)
`_score_fast` sends the call to `_score_ref` when `self.dlc_ref` is set (`calc.py:1755`).
`dlc_ref` is set when any DLC item class is present, under Prismatic Crystal, for DLC glyphs,
lowercase tiles or `extra_types`, **or when `len(challenges) > 1`** (`calc.py:777-783`). None
of these is necessarily a DLC **search** (`dlc_search.py:62-76` is a narrower test).
* The gate must FALLBACK on `plan.dlc_ref`, unless the scorer spec explicitly compiles it.
* It must also FALLBACK when `plan.rng is not None` (`calc.py:579-580,1038`): an RNG-sampled
  score depends on the number and order of score calls.
* Side effect: the stale `_enum_cache` case in §9.3 needs `len(challenges) > 1`, and that
  case always lands on this FALLBACK. The "Python itself is non-reproducible" risk (§13.4)
  therefore does not affect native parity on ported plans. Parity tests should still set
  `enum_cache_size = 0`.

### C7. GIL and the scorer fallback contract
§4 says to release the GIL for the whole call. That holds only if `compiled_plan.score` is
**total** over every path of the plan. If the scorer spec allows a per-path or per-branch
fallback to Python (for example for path items or chess-predecessor selections,
`calc.py:1775-1813`), native code must take the GIL back for each such call, or decide the
FALLBACK for the whole search before it starts. State this contract in both specs.

### C8. Smaller precision fixes
* **Empty accumulator trie.** The accumulator flag is `plan.accumulator_words` being
  non-empty (`S:384`), **not** a trie having edges. `from_words` drops non-alpha and
  non-ASCII words (`TR:61-63`), so Bar Chart number strings can give a root-only trie
  (N=1, E=0). Native code must accept it: the DFS finds nothing, and `part_word` returns
  none because `_np_advance` returns None on an empty edge list (`S:194-195`). Mark nothing
  in `needs` for it.
* **Initial beam.** The level-0 beam holds **every** start in `all_allowed` order, unsorted
  and not cut to `width` (`S:1574-1580`). Sorting and cutting happen only on `nxt`
  (`S:1605-1606`). If `beam_fixed_width` is 0, the beam empties after depth 1.
* **Beam record order.** Check `minword(S) < 0` on the `super_inv` set **before** calling
  `valid_word`. A loose or pickup path whose only match is an accumulator word, with no
  dictionary word in S, is therefore never recorded by the beam (`S:1556-1559`).
* **`max_len == 0`.** This happens when there are no available tiles. The kernels clamp to
  `max(1, max_len)` (`J:613,635`), while `_part_word` uses the raw value (`S:813`).
  `all_allowed` is then empty, so nothing is emitted. Return `[]` early.
* **Score output type.** `exact_find_best_words` turns every score into
  `float(P.to_int(score))` (`SO:435`), so `+inf` and a finite `INT64_MAX` give the same
  output float. Keep int vs inf exact in `ScoreVal` anyway, because the Capybara EV path and
  the tests read `Candidate.score` directly.
* **Two Wrongs uses two different predicates.** The NEG rank comes from the quest:
  `active_quest_game_class == "TwoWrongs"` (`QS:29-30,121`). The 4-group shortlist comes from
  `"TwoWrongs" in plan.challenges` (`S:1466`). Pass them as two independent flags, as §3.3
  and §8 already do, and never derive one from the other.
  * The Bullseye ×4 in `AG:100` reads `extras["challenge_game_class"]`, while the BULLSEYE
    rank reads `active_quest_game_class`. Native code just reads the resulting
    `max_exact_paths`.
