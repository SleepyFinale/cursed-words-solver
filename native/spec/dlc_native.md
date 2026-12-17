# DLC native port: scoring frame, DLC hooks, word rules and DLC search

Scope: the C++ (`cws_native`) port of everything the DLC added to scoring and search:
* the per-word-group scoring of `EnginePlan._score_ref`;
* every hook in `dlc_items.py` and the DLC-era changes to `items.py`;
* dice expected value versus `plan.rng` sampling;
* `dlc_rules.WordRules` validity;
* `dlc_search.DlcSearch` (movement, enumerate, beam, `_FrontMemo`, run).

This spec builds on `native/spec/scoring_frame.md`, `item_hooks.md` (its §7 is the first DLC hook
catalogue, superseded here where they differ, see §5.0) and `search.md`. As in those specs, each
**Review corrections** section overrides the main text.

Citation prefixes. Python paths are relative to `cursed_words_solver/engine/`:
`C` = `calc.py`, `I` = `items.py`, `DI` = `dlc_items.py`, `DR` = `dlc_rules.py`,
`DS` = `dlc_search.py`, `M` = `model.py`, `ST` = `state.py`, `P` = `packet.py`, `N` = `native.py`,
`NI` = `native_items.py`, `S` = `search.py`.
`D/` = `docs/game-research/_decompiled/dlc/` (game v5.17; the v5.15 copy is `_decompiled/dlc_v5_15`).
`src/` = `native/src/`.

---

## 0. TL;DR

* **Today no DLC plan is ever native.**
  * `N:456` rejects `plan.dlc_ref`.
  * `GLYPHS` (`N:90`) has no DLC glyph, and `_CURSE_BITS` (`N:96`) has no DLC curse type, so any
    board with a DLC tile raises `Unsupported`.
  * `score_value_unchecked` returns None for multi-word calls (`N:868-871`).
  * The native search gate returns `"dlc"` (`native_search.py:285`).
* **Every DLC plan scores with `_score_ref`** (`C:1780-1781`), not `_score_fast`. Parity for
  DLC plans therefore means parity with `_score_ref` (`C:1008-1193`).
  * The native frame mirrors `_score_fast` (`src/frame.cpp:217-326`), which has no groups,
    multi-word, submission-after-groups, LiterarySaga, Matcha poison or Prismatic boss.
  * §1 lists every `_score_ref`-only behaviour the frame must gain. §2 specifies the frame
    changes.
* **Measured workload.** All captures since 2026-11-25 were rebuilt (480 plans:
  `~/.cursed_words_solver/round_logs` plus `tests/fixtures/{round_logs,captures}`):
  * 370 of the 480 plans (77%) are `dlc_ref`, and 336 of them route to `DlcSearch`
    (`S:409`).
  * Glyph presence: dice 87, wire 81, bracket 65, zodiac 52, domino 50, lowercase 37,
    hyper 23.
  * 39 submits are multi-word. 34 plans have path-dependent variable letters (EvilMonkey,
    Bagel, MolluscShell). No plan holds a container.
  * 60 distinct hooked DLC classes occur. The most common are LightBulb 51, Popcorn 49, Saw 48,
    BadmintonRacket 41, Tangerine 40, NutAndBolt 40, NestingDolls 38, BettingSlip 37,
    MagnifyingGlass 37 and Conifer 35.
* **Cumulative share of DLC plans that compile** (a plan needs all of its hooked classes ported,
  no path-dependent VL and no container):

  | after | plans | share |
  |---|---:|---:|
  | F (frame only: DLC tiles, groups, hookless DLC classes) | 48 | 13.0% |
  | + D1 (dice, hyper, lowercase, numbers) | 94 | 25.4% |
  | + D2 (wires, dominoes, submission hooks) | 163 | 44.1% |
  | + D3 (brackets, zodiac) | 236 | 63.8% |
  | + D4 (context, state, VL, Boons, LiterarySaga) | 336 | 90.8% |
  | + v2 path-dependent VL (§4.3) | 370 | 100% |

  All four hook batches are needed, so run them in parallel after F (§8).
* **Search.** `DlcSearch` is pure Python plus numpy, with two `plan.score` call sites: the beam
  proxy at `DS:618` and the final scoring at `DS:794`. Order of work:
  1. Phase S1: route both call sites through native scoring. This is cheap and changes no
     results.
  2. Phase S2: port movement, the frontier memo, enumerate and beam.
  3. Phase S3: port `WordRules` validation.

  Each phase falls back per search.
* **Fallback policy.** Python stays the reference, as in the existing native code.
  * A plan compiles only if every DLC feature it uses is ported (§4.1).
  * Per call, any unmodelled case returns a status, and Python's `_score_ref` runs instead
    (§4.2).
  * Dice with `plan.rng` set always run in Python (§1.6).

---

## 1. Reference semantics native must reproduce (`_score_ref` on DLC plans)

### 1.1 Routing and entry

* `_score_fast` hands a call to `_score_ref` when any of these holds (`C:1780`):
  `dlc_ref`, `groups`, `sels_in`, `len(words) > 1`, or a space in `word`.
* `dlc_ref` is computed at `C:777-783`. It is set by:
  * a `NEW_ITEM_CLASSES` class (`DR:68-105`);
  * a Prismatic pin;
  * a DLC glyph or a lowercase tile;
  * Handbag `extra_types`;
  * more than one challenge.
* `sels_in` has no caller (grep: none). Keep it as a Python-only argument.
* Game order (`D/ScoreCalculation.cs:35-156`, `CalculateOverallScore`):
  1. the groups (`:41-48`);
  2. glitch settle (`:50-53`);
  3. the initial step;
  4. the bosses, unless the Hourglass count is odd;
  5. the Bones Round;
  6. currency;
  7. colour cash for a Prismatic pin (`:68-71`; money in the wallet only, with no score
     effect, and not modelled in Python);
  8. pink;
  9. the items (`:80-140`);
  10. the bosses again when the Hourglass count is odd;
  11. Lexographer;
  12. poison (`:156`, `:405-428`).

  Python mirrors this at `C:1062-1182`. The steps the native frame lacks are listed below.

### 1.2 Word groups and views (the core frame change)

* Groups (`C:1048-1057`):
  * Take the caller's `groups`, or else `_default_groups` (`C:1282-1299`).
  * Map grid indices to path positions with `pos_of`, **dropping** grid indices that are not
    on the path.
  * **Sort** each group's positions.
  * With no groups, use a single group `[0..n)`.
* Source in the game: `SubmittedWords.WordTiles` then `LowercaseWordTiles`
  (`D/SubmittedWords.cs:9,13`). Each group's TileSelections keep path order
  (`D/ScoreCalculation.cs:41-48`).
* `_apply` (`C:1221-1280`, game `D/Item.cs:521-590`) has two layouts:
  * **Fast form** (`C:1241-1252`): exactly one group, equal to `[0..n)`, and no submission hook.
    One step: the tile hook for `i in 0..n`, then the word hook, with `ctx.all_tiles == ctx.tiles`.
  * **Group form** (`C:1253-1280`) otherwise:
    1. **Tile step.** The view is `cat = concat(groups)` (game `list4`, `Item.cs:530-541`).
       `tile_hook(i)` runs for `i in 0..len(cat)`. It **reads** `ctx.tiles[i] = tiles[cat[i]]`
       (and sels, cursed and vl at `cat[i]`) but **writes** `step.ts[i]`, which is path
       position `i`, not `cat[i]` (`P`'s `ts` is never part of the view, `ST:113-121`).
       `all_tiles = cat`. The step is always emitted, even with no tile hook; an empty step
       is harmless.
    2. **Word steps.** For each non-empty group `g` in order, one new step
       (`Item.cs:555-575`): the view is `g`, `all_tiles = cat`.
    3. **Submission step** (always, `Item.cs:577-590`): the view is the whole path `[0..n)`,
       `all_tiles = cat`.
  * What a view swaps is in `ST:107-121`: `tiles`, `sels`, `cursed`, `variable_letter`,
    `_all_tiles`, and nothing else. `ctx.words`, `ctx.groups`, `ctx.path_tiles`
    (`ST:91-94`, the saved full path) and `step.ts` are unchanged.
* **Consequences for base (`items.py`) hooks** under a view:
  * `len(ctx.tiles)` is the view length.
  * Wrap is recomputed from the **view** (`I:427`, `I:454`, `DI:121-126`), and so is the
    path-martini test (`I:1079`).
  * JigsawPiece still sums **all** `step.ts` (`I:908-913`), not the view.

### 1.3 Step layout invariants (exact score)

* The final fold is unchanged (`C:1347-1361`, game `ScoreCalculation.cs:431`):
  * sum the last step's `ts`;
  * fold each step's wb **in order**: mult is `div(mul(total, v), 100)`, add is
    `add(total, v)`.
* Group form gives one wb per word step. With one group of the whole path but a submission
  hook, tile and word sit on **separate** steps.
  * This only differs from one shared step if a tile hook writes a wb. None does today: Duck
    became a word hook in v5.17 (`DI:838-852`).
  * Even so, mirror the Python layout exactly (§2.5).
* Empty groups are skipped for word steps (`C:1268`).
* LiterarySaga (`DI:1225-1233`, `D/LiterarySaga.cs:24`) replaces the whole apply:
  * one step `mult(100·num)`, where `num` is the number of non-empty groups;
  * no step when `num <= 1`;
  * it is repeated per repetition like any item (`C:1155-1164`).

### 1.4 Other `_score_ref`-only behaviour on DLC plans

| # | Behaviour | Python | `_score_fast` / native today | Native change |
|---|---|---|---|---|
| R1 | Poison factor with Matcha: f32 `0.1 + Σ (var(0)//2)·0.05` | `C:1177`, `C:1300-1309`; `D/ScoreCalculation.cs:418-422` | hard-coded `0.1` (`C:1981`, `N:704-711`) | encoder uses `plan.poison_factor`. It equals `0.1` without Matcha after `P.scale`'s f32 cast. |
| R2 | Prismatic pin boss steps: NegativeMoney adds `wb = -mod·len(colour_cash)` (only when the wallet is non-empty); StealsMoney does nothing; ReducedLetterValue unchanged | `C:1315-1319` | absent | new `BossKind` `B_NEG_COLOUR_CASH` (precomputed value) and `B_NOOP` |
| R3 | `ctx.variable_letter[i] = variable_letter(t, (), tiles)`; `ctx.cursed[i] = is_cursed_in(t)`; `sels[i].wobbly = variable_letter(t, tiles, tiles, True)` with **no memo** | `C:1046-1047`, `C:895-913` | `rec.vl` / `rec.cursed` plus the `_vl_keys` tables | identical when **not** path-dependent (proof in `N:500-554`); path-dependent plans fall back in v1 (§4.3) |
| R4 | `ctx.rng` drives dice sampling | `C:1060`, `DI:131-139` | n/a | wrapper fallback when the plan has a dice class and `plan.rng is not None` (§1.6) |
| R5 | Handbag: `is_type` also matches `extra_types` | `M:202-208`, `C:766-771` | `is_type` ignores it (`src/hooks_common.h:28-31`) | per-tile `type_mask` (§2.1) |
| R6 | IceCube (Overhand first, then the item, then Human Boy repeats) | `C:1144-1155` | container: not compiled (`N:463`) | keep the fallback |
| R7 | Glitch tiles set `nondeterministic` | `C:1063-1064` | same (`TB_GLITCH`) | none |
| R8 | Scattered-item construction (metadata state, `_scatter_level`, Cable Car) | `C:1100-1108` | `calc._scattered` (`C:1689`) mirrors it | none |
| R9 | DLC submission hooks run after the word steps | `C:1274-1279` | `apply_item` sub step (`src/frame.cpp:150-154`) | group form (§2.5) |
| R10 | GlobeTrotter corner currency `-10` | `C:725-733` (build time) | build time | none |

### 1.5 Words and default groups

* `word_list = words if words is not None else word.lower().split()` (`C:1017`).
  Caller-supplied `words` are **not** lowercased.
* `_default_groups` (`C:1282-1299`) runs only when `len(word_list) >= 2`:
  * Lowercase letters (`ETile.is_lowercase_letter`, `M:210-212`) present and no Honeypot:
    the groups are `[upper, lower]`, each non-empty one in path order.
  * Otherwise (the Honeypot split): walk the tiles, adding
    `max(len(word_srep(t)), 0 if bracket else 1)` per tile, and split where
    `len(word_list[0])` is reached. With no split point, return None, which means one group.
* The callers that pass explicit groups are `DS:794` and `S:861` (both
  `Submitted.all_groups()`, `DR:589-604`).
* **Native rule.** The Python wrapper resolves the groups (calling `_default_groups` itself) and
  passes path positions. C++ never sees words, only:
  * `word_bits` (the existing query bits, `N:833-839`, computed against the full `word_list`);
  * `wlen0 = len(word_list[0])` (0 if there is none);
  * a Twinsies flag `dup_len = len(lens) != len(set(lens))` (`DI:1162-1166`);
  * `n_words`.

### 1.6 Dice: expected value versus `plan.rng`

* The game rolls `Random.Range` during scoring:
  * `D/Dice.cs:141-146` (`MakeDiceCheck`) and `:148-158`;
  * per-tile rolls, e.g. `D/BadmintonRacket.cs:33`.
* Python, with `rng=None`: `_chance(ctx, k, sides)` (`DI:131-139`) computes
  `p = min(max(floor(k), 0), sides) / sides` (a double; `k` is always an int here).
  * It sets `nondeterministic` iff `0 < p < 1`.
  * It returns `p`. With `rng` set it returns the sample `rng.randint(1, sides) <= k` instead.
* The expected-value ops, all in double precision, Python's float semantics:

| helper | p ≤ 0 | p ≥ 1 | 0 < p < 1 (C++) |
|---|---|---|---|
| `_mult_p(pct, p)` `DI:147-153` | nothing (no wb) | `wb_mult(pct)` | `wb_mult(llround_even(100.0 + (double)(pct-100) * p))` |
| `_tmul_p(i, f, p)` `DI:156-163` | nothing | `tmul(i, f)` | `tscale(i, (float)(1.0 + (double)(f-1) * p))` |
| `_tadd_p(i, a, p)` `DI:166-169` | nothing | `tadd(i, a)` | `tadd(i, llround_even((double)a * p))` |
| `_money_p(a, p)` `DI:172-174` | nothing | `money += a` | `money += llround_even((double)a * p)` |

* `llround_even(x)` is `(int64)std::nearbyint(x)` in the default rounding mode, matching
  Python's `round`.
  * Evaluation order matches Python: `(pct-100)*p` is computed first, then `100.0 +`.
  * Return `S_HOOK` when `|pct-100|`, `|f-1|` or `|a|` is ≥ 2^53, or the result is non-finite or
    outside int64.
* `_dice_total(tiles)` (`DI:142-144`, game `Dice.cs:160-178`) is `Σ dice_number()` over the
  dice glyphs. `dice_number()` is 0 for an unknown face (`M:215-219`).
* **rng policy.**
  * The compile flag `uses_rng` is set when any applied or board-scattered class is in
    `{BettingSlip, Casino, HoleInOne, BadmintonRacket, CricketBat}`. These are the only
    `_chance` callers: `DI:236-251` and `:818-829`.
  * If `uses_rng` and `plan.rng is not None`, the wrapper returns None (Python), because
    `random.Random` order and state can't be reproduced. Counted as STATS `"rng"`.
  * WheelOfFortune (`DI:254-258`) only sets `nondeterministic`, and does so regardless of
    `rng`.

### 1.7 Variable letters (VL) with lists

* DLC hooks evaluate VL against a **list**:
  * `_vl(ctx, t, lst) = plan.variable_letter(t, lst, (), False)` (`DI:102-107`) in Mermaid
    (`DI:318-321`, over `all_tiles`), Butterfly (`:832-835`, over `ctx.tiles` = cat) and
    MagicBeans (`:883-888`, over cat);
  * Owl uses `plan.is_cursed_in(t, all_tiles, ())` (`DI:344-355`, `C:880-886`).
* `_curse_types(ctx, t)` (`DI:110-114`) and `wire_viable` (`DI:180-192`) use the
  **listless** `variable_letter(t)`, which is the tile's base `vl`.
* **Not path-dependent** (no EvilMonkey, Bagel or MolluscShell in the inventory or on the
  board, `C:861-866`):
  * `vl(t, lst) = base_vl[t] | OR_{scattered x in lst with vlk(x) >= 0} vl_tab[vlk(x)][t]`.
  * This is exact for the same reason the `_vl_keys` rows are exact (`N:500-554`): each row is
    `variable_letter(t, [x], [x], True)`, which counts the same item set {inventory, x}, and the
    clauses OR together.
  * Tiles in the `bad` set (`SC_VL`) already make the call fall back.
* **Path-dependent:** v1 falls back for the whole plan; §4.3 has the v2 port.

---

## 2. Frame changes (owned by F)

### 2.1 Tile encoding: new fields (`src/plan.h` `CWS_TILE_FIELDS`, `N:_build`)

Python computes every field with the model's own methods, so the C++ side only compares
integers.

| field | type | value (Python) | used by |
|---|---|---|---|
| `type_mask` | u16 | bit k = `t.is_type(TileType k)` for k < 12 (purple rule plus Handbag `extra_types`) | `is_type` everywhere (R5) |
| `lower` | u8 | `t.is_lowercase_letter()` | Baby, `_default_groups` (Python only), search |
| `forever`, `custom_bag` | u8 | flags (`M:194-195`) | Bride, Conifer, LucrativeInvestment, InfiniteLoop |
| `dice` | i8 | `t.dice_number()` (-1 if not a die, 0 if the face is unknown) | dice hooks, LuckyDice |
| `dom_lo`, `dom_hi` | i8 | `t.domino()` (-1, -1 if not a domino) | domino hooks |
| `zpos` | i8 | `zodiac_position(t.symbol)` (0 unknown) | Sunrise |
| `zelem` | u8 | `t.element()` as an enum: 0 `""`, 1 fire, 2 water, 3 air, 4 earth (`M:105-110`, `M:224-226`) | zodiac hooks |
| `zanimal` | u8 | `t.symbol in ZODIAC_ANIMALS` (`M:94`) | Zoologist |
| `sym_id` | i32 | interned `t.symbol` (for any glyph) | GoldStar, Horoscope, Stopwatch, Hyacinth (symbol equality) |
| `wire_sym` | u8 | 1 `╚` (L), 2 `║` (I), 3 `╦` (T), 0 otherwise (`DI:62`) | Flashlight `_lit` |
| `br_n` | u8 | `len(t.symbol)` for a bracket glyph (code points), else 0; `> 8` is `Unsupported("bracket_len")` | brackets, HotDog |
| `br_code` | u16 | 2 bits per char k < `br_n`: 0 `'('`, 1 `')'`, 2 other | brackets (`DR:137-265`), LifeBelt uses char 0 |
| `required` | u8 | `t.required` | search only |

Changes to existing fields:
* `glyph` gains `GL_WIRE=10, GL_DICE, GL_HYPER, GL_DOMINO, GL_ZODIAC, GL_BRACKET`.
  Extend `GLYPHS` in `N:90`.
* `curse_base` gains bits `CU_WIRE=256, CU_DICE=512, CU_HYPER=1024, CU_DOMINO=2048,
  CU_BRACKET=4096, CU_ZODIAC=8192` (`M:69-74`, `M:317-348`). Extend `_CURSE_BITS` (`N:96`).
  CrystalBall's `chosen_curse` encoder (`NI:138-145`) uses the same table, so DLC curse names
  become valid.
* `srep` already covers DLC tokens (`M:258-298`): `<wire:…>`, `<dice:n>`, `<lower:l>` and so
  on. No change.

### 2.2 Plan header additions

* `uses_rng` (flags bit `PF_USES_RNG`), used only by the Python wrapper.
* `n_hyper_avail` = `#grid.available` hyper tiles, for SkullAndCrossbones (`DI:434-437`) and
  Gloves (`DI:575-582`).
* `avail_curse_union` = OR over `grid.available` of `curse_base | (vl ? CU_WOBBLY : 0)`, for
  Tornado (`DI:460-468`).
* `has_pof`, `has_pol`: `"PowerOfFriendship"` / `"PowerOfLove"` in `plan.unpacked`
  (`ctx.has_unpacked`, `ST:150-151`), used by `wire_viable` (`DI:184-188`).
* `poison` precomputed with `plan.poison_factor` (R1). Boss kinds as in R2.
* Bump `ABI_VERSION` (`N:68`) from 3 to 4.

### 2.3 Call state (`src/hooks.h` `struct Call`)

Add the following:

```
int np;                       // path length (never swapped); c.n becomes the VIEW length
int32_t vpos[MAXN];           // view position -> path position (identity outside a view)
// saved path arrays (filled once in prepare_call): pt[], ppath[], pmethod[], pmove[], pwob[]
const Tile* at[MAXN]; int an; // all_tiles view (cat, or the path in the fast form)
int ng; int8_t grp_len[MAXN]; uint8_t grp_pos[MAXN];   // groups as sorted path positions
int64_t wlen0; bool dup_len; int n_words;               // §1.5
uint64_t vlk_path;            // OR of 1<<vlk of the path's scattered tiles (for vl_in)
```

* `set_view(positions, len, all_positions, all_len)` does the work of Python's `ST:113-121`:
  * it copies `t`, `path`, `method`, `move_dist` and `wobbly` from the saved path arrays at
    `positions`, and sets `c.n = len`;
  * it fills `at[]` and `an`;
  * it recomputes `c.wrap` (`PF_HUNGRY_SNAKE`, or a view tile with `raw_slug & 1`) and
    `c.path_martini` (a view tile with `raw_slug & 2`).
* `clear_view()` restores the saved path arrays.
* The path arrays must exist as copies, because hooks read them through `c.t[i]`, `c.path[i]`
  and the rest (183 reads in `hooks_b*.cpp`). Copying at most 64 entries per group step is
  cheap.
* **`ts` is never swapped.** Hooks write `c.ts[i]` with the view index `i`, which is Python's
  `step.ts[i]` (§1.2).

### 2.4 Required fixes to existing native hooks (owned by F)

1. **JigsawPiece** (`src/hooks_b5.cpp:289`): loop `i < c.np` (all of `ts`, `I:908-913`), not
   `c.n`.
2. **LuckyDice** (`src/hooks_b5.cpp:293-303`): add the dice branch from `I:957-961`. After the
   number loop finds nothing, the first tile with `glyph == GL_DICE && dice == target` gives
   `wb_add(var)`.
3. **`is_type`** (`src/hooks_common.h:28-31`): `return tt < 12 && ((t.type_mask >> tt) & 1);`.
   The encoder raises `Unsupported("handbag_colour")` if a Handbag colour or an item colour
   is not in `TILE_TYPES`, because Python's string match could hit an unknown colour on
   both sides.
4. **`curse_mask`, `cursed`**: unchanged. Under a view they read `c.t[i]` and `c.wobbly[i]`,
   which are view copies.
5. **Wrap readers** (`src/hooks_b2.cpp:125,143`, Sushi and Tombstone) and Martini
   (`src/hooks_b6.cpp:23`) read `c.wrap` / `c.path_martini`, which `set_view` keeps per view.

### 2.5 `apply_item` (replaces `src/frame.cpp:135-158`)

```
fast = (c.ng == 1 && grp_len[0] == np && grp_pos is 0..np-1 && !h.sub)
for rep in 0..reps:
  if h.apply: h.apply(r, s, c)                 // Scissors, LiterarySaga (reads c.ng / grp_len)
  elif fast:                                    // existing path, c.at = path, c.an = np
     if h.tile || h.word: open; tile(i < np); word; close
  else:
     set_view(cat, ncat, cat, ncat); open; if h.tile: for i < ncat: tile(i); close
     if h.word: for each group g with len > 0: set_view(g, len, cat, ncat); open; word; close
     if h.sub:  set_view(0..np-1, np, cat, ncat); open; sub; close
     clear_view()
  if c.status: return
```

* The frame computes `cat` once per call: the concatenated `grp_pos`.
* No group set is the fast form.
* A step that a hook leaves without a wb pushes nothing, exactly as `close_step` does today
  (`src/hooks_common.h:126-129`).

### 2.6 `dlc_common.h` (new, owned by F; every D batch includes it)

These helpers must match the Python cited next to each one exactly. Each takes the current
view.

* **Dice.**
  * `double chance(Call&, int64 k, int sides)` (`DI:131-139`) sets `c.nondet` when `0<p<1`.
  * `mult_p`, `tmul_p`, `tadd_p`, `money_p` (§1.6).
  * `dice_total(view)` (`DI:142-144`).
* **Brackets** (`DR:137-265`, game `D/Brackets.cs:36,123,160,253`). Each tile's chars are
  decoded from `br_code`; `_is_close(b)` is `code == 1`; `"("` for `in_bracket` is
  `code == 0`.
  * `brackets_satisfied` (needs a stack of codes);
  * `in_bracket`;
  * `bracket_depth(view, i)`;
  * `max_bracket_depth`;
  * `non_bracket_tiles_contained(view, i)`. Identity is by view position: `sc[0] is target`
    compares the scope opener's view index with `i`. A tile appears once per view, so this
    is exact.
* **Wires** (game `D/Wires.cs:88,122`).
  * `wire_viable(a, b)` (`DI:180-192`):
    1. `false` if either tile is a wire;
    2. PowerOfFriendship (`has_pof`): `tile_type != NORMAL` and the raw tile_types are equal;
    3. PowerOfLove (`has_pol`): both listless curse masks (`curse_base | vl·WOBBLY`) are
       non-empty and equal;
    4. otherwise `false` if the glyphs differ;
    5. otherwise `srep_id` equality.
  * `wire_connected(view)` (`DI:195-201`): n ≥ 3, a wire strictly inside, and
    `wire_viable(first, last)`.
  * `n_wires(view)`.
  * `lit(view)`: L, I and T wire symbols are all present (`DI:208-210`).
* **Zodiac** (`DI:94-99`, `:678-687`, `:736-738`):
  * `is_symbol_element(tile, el)` is `el != 0 && zelem == el && glyph == ZODIAC`;
  * `same_element(view)`;
  * `elements_present(view)`.
* **Domino:** `dom_lo + dom_hi`; doubles means `lo == hi && lo >= 0`.
* **VL:** `vl_in(c, tile_idx, list_vlk_mask)` (§1.7), and
  `is_cursed_in(c, t, list_mask) = glyph != LETTER || suit != NONE || vl_in(...)`
  (`C:880-886`). `list_vlk_mask` is the OR of `vlk` over the scattered tiles in the list. The
  frame keeps it for the current view (`c.view_vlk`) and the all-tiles view (`c.all_vlk`).
* **Adjacency with view wrap:** reuse `adjacent()` with `c.wrap` (`DI:121-126`, `M:710-735`).
* **Float32 and pow:** see §3.4. No `std::pow` at runtime.

### 2.7 API and Python glue (owned by F)

* C++ (`src/module.cpp`):
  * `Plan.score(plan, path, word_bits=0, groups=None, wmeta=None)` and `score_paths(...,
    groups_list=None, wmeta_list=None)`;
  * `groups` is a flat `[ng, len0, pos..., len1, pos...]`;
  * `wmeta` is `(wlen0, dup_len, n_words)`.
  * New statuses: `S_GROUPS` (malformed: a position ≥ np, an unsorted group, total > 64) and
    `S_RNG` (reserved).
* `engine/native.py`:
  * Replace the `dlc_ref` gate (`N:456-457`) with `_dlc_unsupported(plan)` (§4.1).
  * Map DLC glyphs and curse bits.
  * Encode the §2.1 and §2.2 facts.
  * `_scat_code` (`N:556-572`) must accept LiterarySaga as an apply hook.
  * `python_kinds` (`N:203-211`) returns `"A"` for LiterarySaga.
  * `score_value_unchecked` and `score_paths` accept `words` and `groups`:
    * resolve them exactly as `C:1017` and `C:1048-1057` do (calling `plan._default_groups`
      when `len(word_list) >= 2` and no groups are given);
    * drop the `S_WORDS` early return for multi-word calls;
    * return None when `plan.rng is not None and flags & PF_USES_RNG`.
* `engine/calc.py`:
  * `EnginePlan.score_fast_value(path, word="", *, words=None, groups=None)` and
    `score_fast_values(paths, words=None, *, words_list=None, groups_list=None)` (`C:982-1002`).
    They stay value-identical to `self.score(...)`.
  * The native branch is taken only when `EnginePlan.score is _score_fast`. For DLC plans
    that already means "compare with `_score_ref`", because `_score_fast` delegates
    (`C:1780`).
* `engine/native_items.py` (`NI:317`): also run `encode(reg)` from
  `native_items_dlc_{a,b,c,d}.py`, one module per batch (disjoint files).
* `src/registry.cpp`: call `register_dlc_a()` through `register_dlc_d()`. F creates
  `src/hooks_dlc_{a,b,c,d}.cpp` with empty register functions and adds them to
  `native/CMakeLists.txt`, so batches never edit shared files.

---

## 3. Item encoding for DLC hooks (rules every D batch follows)

### 3.1 Fields and state

* `_fld(inst, name, default)` (`DI:68-73`) reads `state["f:"+name]` if present, then
  `_fields[name]` (`DR:395-400`), then the default.
* `_int(v, default)` (`DI:80-84`) is Python `int(v)`, or the default on a
  `TypeError`/`ValueError`.
* The encoder evaluates `_int(_fld(...))` **in Python** and stores the int64 result. A
  non-int64 result is `Unsupported("dlc_field:<cls>.<name>")`.
* `_fields` and `_foil` stay in `IGNORED_STATE_KEYS` (`N:131`). The encoder must call
  `rec.handled("f:<Name>")` for any `f:` key it maps; an unmapped `f:` key fails the plan
  through the existing check at `N:410-415`.
* **Stateful DLC classes** (`C:1329-1336`): Owl, Gloves, MagicBeans, Basket, FrostBite,
  InfiniteLoop, Stopwatch, LifeBelt, LucrativeInvestment, Horoscope, DeadBattery.
  * The per-call state lives in generic slots. Each class gets its own map, documented at the
    top of its `.cpp`, as `src/hooks_b5.cpp:10-20` does:

    | class | slot mapping |
    |---|---|
    | Owl | `count` = WordsSubmitted |
    | Gloves | `count` = Count |
    | MagicBeans | `count` = WobblyCount (default **1**, `DI:886`) |
    | FrostBite | `count` = Reduction |
    | InfiniteLoop | `count` = ForeverTilesUsed |
    | Stopwatch | `count` = Count, `spare0` = RequiredSigns as a 12-bit mask over `ZODIAC_ORDER` |
    | LifeBelt | `count` = EmptyPairsSubmitted |
    | LucrativeInvestment | `count` = Count |
    | Horoscope | `count` = AccumulatedValue, `spare0` = `sym_id` of `_chosenHoroscope` |

  * Stopwatch: the encoder fails if the list has a duplicate or a non-zodiac symbol.
    `req.remove` removes the first occurrence, so a mask is exact only without duplicates.
  * Horoscope: a missing or empty value means `ZODIAC_ORDER[0]`. An unknown string gets an id
    no tile has.
  * **Basket** and **DeadBattery** write only their own state, and no one reads it within a
    call (`DI:1043-1046`, `:1181-1184`). Register both as no-op hooks.
  * State accumulates across groups and repeats within one call: Owl counts once per word
    group. Python gets this from the per-call clone (`C:1338-1344`).
* **Element fields** (`DI:87-91`):
  * an int `v` maps to `("", fire, water, air, earth)[v]`;
  * otherwise `str(v).strip().lower().replace("none", "")`.
  * Encode the result with the `zelem` enum. A string that is no element gets code 5, which
    no tile has.
  * The defaults differ by hook: MoonRock and Tsukimi `""`, DesertIsland `air`/`water`,
    Medallion `_chosenElement` `fire`.
  * Medallion compares the **element of the symbol** with `el`, so `el == ""` matches zodiac
    tiles of unknown symbol (`zelem 0`). Keep this as plain enum equality, with no `el != 0`
    guard (unlike `is_symbol_element`).

### 3.2 Plan-constant hooks (precompute in the encoder)

* **Raven** (`DI:426-431`): `n` = stickers with `state["_foil"]`. The stickers are clones, but
  `_foil` is never written, and Capybara orderings permute the same items, so `n` is
  order-invariant.
* **Meditator** (`DI:308-315`): a boolean over the levels of stickers other than LeftHumanHand.
  It is order-invariant for the same reason. `ctx.stickers` are the slot clones; `level(0)`
  is never written by a hook.
* **NaughtyList** (`DI:715-727`): **do not precompute**. `ctx.all_items()` depends on the order
  under PlayingFavourites (`ST:123-148`). Read `O.all_items` (`src/plan.h` `Order`) plus a
  per-record `people` count (`PEOPLE_COUNT`, `DI:46-59`, an encoder extra on every record),
  plus each view tile's raw class count. v5.17 counts its own tile too (`DI:722`).
* **Tornado:** `avail_curse_union` (§2.2). Per call, clear each view tile's listless mask from
  it, then `k = popcount`. `mult(100k)` when `k != 1` (k == 0 gives `mult(0)`).

### 3.3 Groups and words in hooks

* Weightlifter (`DI:790-796`): `wlen0 == 0` returns. Otherwise
  `f = (float)c.n / (float)wlen0` in float32 arithmetic. If `f != 1.0f`, apply
  `wb_mult((int64)(float)(f * 100.0f))`, truncating toward zero.
* Twinsies (`DI:1162-1166`): `dup_len` gives `wb_add(var)`.
* MichaelsBook (`I:972-978`) keeps its word-query bit. The wrapper computes the bits against
  the full `word_list`.

### 3.4 Float32 and pow

* HotDog (`DI:300-305`) and Raven compute
  `int(np.float32(np.float32(math.pow(float(np.float32(var)/100f), n)) * 100f))`.
  * `math.pow` is the CRT `pow`. Don't call it from C++: the result could differ between
    compilers.
  * Raven: the encoder stores the final int (n is plan-constant).
  * HotDog: `n = Σ br_n // 2` over the view, at most `64·8/2 = 256`. The encoder stores the
    table `pow_tab[n]` for `n` in 1..256 as item extras, computed with Python's exact
    expression.
* Sloth (`DI:440-451`) and Duck (`DI:838-852`): f32 accumulation in tile order.
  * Fractions use `(float)fraction_double`; numbers use `(float)number`. Sloth only reads
    fraction and number tiles; any other tile is skipped.
  * Duck tests `!(fabs((double)total - target) > 0.001)`.
  * Duck's target is `_int(_fld("_targetNumber", 0))`.
* Weightlifter: §3.3.

---

## 4. Fallback policy

### 4.1 Compile-time (`_dlc_unsupported(plan)`, the reason recorded in `COMPILE_STATS`)

In order:
1. `container`: unchanged (`N:461-464`). This covers IceCube.
2. `dlc_vl_pathdep`: `plan.variable_letter` would take the `_vl_pathdep` branch (`C:861-866`),
   meaning EvilMonkey, Bagel or MolluscShell is in `inventory_insts` or a board scattered
   class. Removed by v2 (§4.3).
3. `unported:<cls>`: a hooked class (TILE, WORD, SUBMISSION or LiterarySaga) with no native
   registration. This is the existing rule (`N:466-471`), now applied to DLC classes too.
4. `handbag_colour`: §2.4 item 3.
5. `dlc_field:<cls>.<name>`, `bracket_len`, `stopwatch_signs`: encoder failures (§2.1, §3.1).
6. `glyph` / `curse_type`: kept for any future glyph.
* Hookless DLC classes need no port. That covers the movement and validity items (StrongSignal,
  Goose, Astronaut, Helicopter, Comet's movement part, Chameleon, ...) and the shop and quest
  items.
* Classes that change the frame without a hook are covered: Matcha (R1), Handbag (R5),
  PrismaticCrystal (R2), PowerOfFriendship/PowerOfLove (`has_pof`/`has_pol`), HungrySnake
  (existing), and the VL classes (`vl_tab`, existing).
* `len(challenges) > 1` is **no** longer a reason: only Bones, Lexographer, PlayingFavourites
  and Sicilian change scoring, and all four are flags already (`N:713-716`).

### 4.2 Per call

* Wrapper:
  * `rng` (§1.6);
  * `sels_in is not None`;
  * `EnginePlan.score is not _score_fast` (existing `enabled()`).
* Native status codes, existing: `S_SCAT_VL`, `S_SCAT_UNSUPPORTED`, `S_DUP_SCATTERED`,
  `S_OVERFLOW`, `S_SCALE_RANGE`, `S_FLOAT`, `S_PATH`, `S_HOOK`, `S_ORDER_MISS`.
* New: `S_GROUPS`.
* Dice EV out of range gives `S_HOOK` (§1.6).
* Every status is counted in `native.STATS`, and Python reruns the call.

### 4.3 v2: path-dependent VL (after D4; owner D4)

* Port the three positional clauses of `DR:772-794` into `dlc_common.h`:
  * **EvilMonkey** (`lvl = var(1)` of the first EvilMonkey in item order):
    * `t` not in `lst` and `6-lvl <= len(lst) < 6`;
    * or `t`'s index in `lst` is in `[6-lvl, 6)`.
  * **Bagel:** unless `t` is a letter `a`: `in_bracket(lst)`, or `bracket_depth(lst, idx) > 0`.
  * **MolluscShell:** `len(sel) == 6` and `t` is not in `sel`, or `sel[6] is t`.
* Python's `sel is not None` is always true here.
* Then every VL consumer must pass its exact `(lst, sel, manager)`:
  * `ctx.variable_letter` uses `((), tiles, False)` (`C:1046`);
  * `sels.wobbly` uses `(tiles, tiles, True)` (`C:897`);
  * `_cursed(ctx, i, lst)` uses `(lst, (), False)` (`I:146-152`), now path-dependent for
    MapleLeaf, DNA, JackOLantern, MischievousImp and Postbox, which read lists `I:333,356,903,997,1115`;
  * `_vl` and `is_cursed_in` take their lists (§1.7).
* The non-positional clauses keep the `vl_tab` rows.
* Gate this on a dedicated parity run over the 34 path-dependent capture plans.

---

## 5. DLC hook catalogue by batch

### 5.0 Corrections to `item_hooks.md` §7

* Line numbers have shifted by +1 to +2. The tables below use the current lines: `def` line =
  decorator + 1.
* **Duck is a word hook** (v5.17, `DI:838`, game `D/Duck.cs:40`), not a tile hook. The
  current counts are 72 word, 36 tile and 7 submission hooks, plus the LiterarySaga apply.
* ChickenFoot needs `len >= 2`, not 3 (`DI:268-273`).
* NaughtyList counts its own tile (`DI:722`).
* §7 says tile hooks "see the concatenated groups". Precisely: they read `cat[i]` and write path
  position `i` (§1.2).
* SafetyGoggles applies `tmul(n)` with `n = 1` when no neighbour is a wire. `P.mul(x, 1)`
  clamps (item_hooks review correction 1), so it is **not** a no-op.

In the tables, "view" says which list the hook reads:
* G is the word group (`ctx.tiles` in a word step);
* A is all_tiles (`cat`);
* T is the tile-step view (`cat`, read at `i`, written at `ts[i]`);
* P is the whole path (submission);
* — means no tile list.

The decompile column gives each class's override in `D/<Class>.cs` (Word = `ApplyWordBonus`,
Tile = `ApplyTileBonus`, Sub = `ApplySubmissionBonus`). Diff: t = trivial, m = medium, h = hard.

### 5.1 D1: dice, hyper, lowercase, letters, numbers (`src/hooks_dlc_a.cpp`, 32 classes)

| class | kind | DI line | D/ line | view | notes |
|---|---|---|---|---|---|
| BettingSlip | W | 237 | Word:27 | G | `mult_p(var, chance(dice_total,20))` when n>0 · m |
| Casino | W | 243 | Word:25 | G | some die: `money_p(2, chance(total,20))` · m |
| HoleInOne | W | 249 | Word:24 | G | some die: `mult_p(1000, chance(total,100))` · m |
| WheelOfFortune | W | 255 | Word:33 | G | `!_int(Broken)` and some die: nondet only · t |
| Eyes | W | 289 | Word:28 | G | ≥2 dice showing 1 · t |
| Frisbee | W | 295 | Word:24 | G | 6 distinct `dice` values (0 counts as a value) · t |
| MexicanTrain | W | 325 | Word:36 | G | Σ(dom_lo+dom_hi) + Σdice ≥ 20 · t |
| BadmintonRacket | T | 819 | Tile:29 | T | die: `tmul_p(var, chance(dice,10))` · m |
| CricketBat | T | 826 | Tile:29 | T | die: `tadd_p(var, chance(dice,6))` · m |
| Tangerine | T | 1008 | Tile:32 | T | domino sum≥4 or die≥4: ×var · t |
| WatermelonSlice | T | 1033 | Tile:36 | T | domino `+sum·var` (sum>0); die `+dice·var` (always, even 0) · t |
| Alien | W | 217 | Word:32 | G | all hyper: `mult(100n)` · t |
| Chains | W | 262 | Word:36 | G | hyper at both ends · t |
| Garlic | T | 872 | Tile:37 | T | hyper: `+var` · t |
| Skunk / SpiderWeb / Snowboarder | T | 971 / 978 / 986 | Tile:29/28/35 | T | `adjacent(t, c.wrap)`; hyper → ×var / `+n·var`; `value<=0` → `−n·var` · m |
| SkullAndCrossbones | W | 435 | Word:28 | — | `n_hyper_avail ≥ 5` · t |
| Gloves (S) | W | 576 | Word:24 | G | n>0: `count += n_hyper_avail`; `mult(100+count)` if >0 · t |
| Baby | W | 231 | Word:29 | G | all `lower` · t |
| AudioMixerItem | W | 224 | Word:28 | G | letter glyph with `letter ∈ {d,o,m,i,n}`: `cons_add(k)` (needs a letter-id field: add `letter_find` of `t.letter`, or encode a 5-bit flag) · t |
| MagnifyingGlass | T | 892 | Tile:58 | T | letter: `+var(1)` · t |
| MoneyAutomobile | W | 704 | Word:22 | G | distinct vowel `srep` among letter tiles (`SF_VOWEL`, `srep_id` set) · t |
| SmoothJazz | W | 763 | Word:27 | G | all letter glyphs with a single-char `letter` in a..g (`SF_ATOG` is on `srep`, **not** `letter`; add a flag) · t |
| Plunger | W | 373 | Word:23 | G | first `is_number && has_number && number<0`: `mult(100·number)` · t |
| Sloth | W | 441 | Word:37 | G | f32 Σ ≤ −7 (§3.4) · t |
| Shrugger | W | 754 | Word:36 | G | some number<0, and (number>0 or some fraction) · t |
| Duck | W | 839 | Word:40 | G | §3.4 · m |
| Cigarette | W | 549 | Word:35 | G | ≥3 `value<0` · t |
| Koala | W | 634 | Word:35 | G | `value<0` at both ends · t |
| WinterCoat | W | 800 | Word:31 | G | all `value<=0` (an empty view counts as true) · t |
| IceSkate | T | 1065 | Tile:33 | T | `−var` on every tile · t |

New tile flags D1 needs, which F encodes: `letter_dmin` (letter ∈ "domin") and `letter_atog1`
(`len(letter)==1 and letter in "abcdefg"`).

### 5.2 D2: wires, dominoes, submission hooks (`src/hooks_dlc_b.cpp`, 22 classes)

| class | kind | DI line | D/ line | view | notes |
|---|---|---|---|---|---|
| LightBulb | T | 878 | Tile:91 | T | wire and `wire_connected(T)`: `+var(1)` · m |
| Saw | T | 965 | Tile:27 | T | wire and connected: ×var · m |
| FuelPump | T | 863 | Tile:23 | T | `i` is an end of the view, connected, `n_wires>0`: ×n · m |
| Megaphone | T | 898 | Tile:27 | T | wire: `+var·#wires before i` (n>0) · t |
| NutAndBolt | T | 914 | Tile:27 | T | wire: `+var` per view-neighbour wire (n>0) · t |
| SafetyGoggles | T | 951 | Tile:27 | T | wire: `n = 1 · var per wire neighbour`; `n>0` → ×n (×1 clamps) · t |
| Electrician | S | 1145 | Sub:29 | P | connected: `money += 2` · m |
| Flashlight | S | 1151 | Sub:27 | P | connected and `lit`: `mult(100·var)` · m |
| Rocket | S | 1157 | Sub:28 | P | connected: `mult(50·#wires)` · m |
| Zap | S | 1170 | Sub:27 | P | connected and ≥3 wires: `mult(var)` · m |
| Selfie | S | 1176 | Sub:26 | P | n>0 and connected: `cons_add(2)` · m |
| DeadBattery (S) | S | 1182 | Sub:52 | P | no-op (§3.1) · t |
| Twinsies | S | 1163 | Sub:28 | — | `dup_len`: `add(var)` · t |
| ChickenFoot | W | 269 | Word:29 | G | n≥2, ends not both domino, some domino · t |
| CrossedFlags | W | 277 | Word:47 | G | doubles count → `money += n` · t |
| Platform6 | W | 359 | Word:24 | G | lowest pip (start 6) over the dominoes; `!=1` → `mult(100·low)` · t |
| RailwayTrack | W | 413 | Word:23 | G | longest domino run; `!=1` → `mult(100·best)` (no dominoes gives 0, so `mult(0)`) · t |
| Taxi | W | 455 | Word:28 | G | ≥3 dominoes · t |
| Tractor | W | 472 | Word:23 | G | n≥3, ends not domino, a domino inside · t |
| FigureEightKnot | T | 856 | Tile:27 | T | domino sum≥8: ×var · t |
| PostOffice | T | 943 | Tile:24 | T | domino and letter count `!=1`: ×count (count 0 gives ×0) · t |
| Tram | T | 1024 | Tile:58 | T | domino with a domino at view i±1: `+var(1)` · t |

### 5.3 D3: brackets and zodiac (`src/hooks_dlc_c.cpp`, 27 classes)

| class | kind | DI line | D/ line | view | notes |
|---|---|---|---|---|---|
| Popcorn | T | 936 | Tile:28 | T | `d = bracket_depth(T,i)`; d≠0 → `+d·var` · m |
| NestingDolls | T | 908 | Tile:59 | T | depth≠0: `+var(1)` · m |
| Taco | T | 1002 | Tile:28 | T | depth>0: ×var · m |
| Orangutan | T | 928 | Tile:24 | T | bracket: ×`non_bracket_tiles_contained` when ≠0 · m |
| Basket (S) | T | 1044 | Tile:55 | T | no-op (§3.1) · t |
| Pretzel | W | 381 | Word:41 | G | scopes holding ≥4 (the scope increment excludes the opener itself, `DI:398-400`): `money += n` · m |
| Ladder | W | 641 | Word:22 | G | `max_bracket_depth != 1` → `mult(100·depth)` · t |
| LifeBelt (S) | W | 648 | Word:24 | G | `()` adjacency count on char 0 (`DI:650-659`); `count += n`; `mult(100+5·count)` **always** · m |
| HotDog | W | 301 | Word:30 | G | `n = Σbr_n // 2`; `pow_tab[n]` (§3.4) · m |
| TreeRings | W | 776 | Word:26 | G | bracket glyph at both ends · t |
| Sunrise | T | 1076 | Tile:36 | T | zodiac: `+var·zpos` · t |
| Sunset | T | 994 | Tile:23 | T | distinct non-zero `zelem` over the view (every tile); zodiac and `k != 1` → ×k · t |
| Witch | T | 1083 | Tile:27 | T | zodiac and `same_element(T)`: `+var` · t |
| Hyacinth | W | 606 | Word:26 | G | an element with all 3 symbols present (by `sym_id`; the encoder supplies the 12 symbol ids) · t |
| Trident / Quatrefoil | W | 748 / 742 | Word:26/22 | G | `elements_present ≥ 3` / `≥ 4` · t |
| PrayerBeads | W | 731 | Word:27 | G | ≥2 distinct non-empty elements among zodiac tiles · t |
| Comet | W | 555 | Word:31 | G | ≥2 zodiac · t |
| Mage | W | 691 | Word:28 | G | some zodiac and `same_element` · t |
| Medallion | W | 697 | Word:63 | G | n>0 and some zodiac with `zelem == el` (§3.1): `money += 2` · t |
| MoonRock | W | 337 | Word:51 | G | `money += #zodiac of el` · t |
| DesertIsland | W | 561 | Word:40 | G | zodiac ends of `el1`/`el2` · t |
| GoldStar | W | 586 | Word:26 | G | zodiac ends with the same `sym_id` · t |
| Tsukimi | W | 783 | Word:26 | G | `el` and every tile a zodiac of `el`: `mult(100n)` · t |
| Zoologist | W | 806 | Word:128 | G | ≥3 `zanimal` zodiac tiles · t |
| Horoscope (S) | W | 593 | Word:108 | G | n>0; chosen `sym_id` present → `acc += var`; `acc>0` → `add(acc)` · t |
| Stopwatch (S) | T+W | 1120 / 1135 | Tile:27, Word:40 | T, — | T: strike the sign's bit; when empty, `count++` and reset the mask to all 12. W: `count>0` → `mult((1+count)·100)` · m |

### 5.4 D4: context, state, VL, Boons, specials (`src/hooks_dlc_d.cpp`, 32 classes, plus v2 §4.3)

| class | kind | DI line | D/ line | view | notes |
|---|---|---|---|---|---|
| Owl (S) | W | 345 | Word:24 | G, A | n>0; no tile `is_cursed_in(all_vlk)`; `count++`; `mult(100+5·count)` · m |
| Mermaid | W | 319 | Word:28 | G, A | ≥3 view tiles with `vl_in(all_vlk)` · m |
| Butterfly | T | 833 | Tile:27 | T | `vl_in(view_vlk)` ×var · m |
| MagicBeans (S) | T | 884 | Tile:25 | T | vl: `+count`, then `count++` (default 1) · m |
| Tornado | W | 461 | Word:22 | G | §3.2 · t |
| Meditator | W | 309 | Word:22 | — | plan-constant boolean (§3.2) · t |
| Raven | W | 427 | Word:27 | — | plan-constant int (§3.2, §3.4) · t |
| NaughtyList | W | 716 | Word:20 | G | §3.2 · m |
| Racehorse / TollingBell | W | 406 / 769 | Word:33/27 | G | n>0 and field≠0: `add(field)` · t |
| Karategi / YinYang | W | 624 / 629 | Word:23/63 | — | `mult(_int(Multiplier,100))` · t |
| BoonOfTheCapybara | W | 511 | Word:24 | G | n>0: `mult(var)` · t |
| BoonOfTheCobra | W | 517 | Word:30 | G | `n ≥ var`: `add((var−6)·77)` · t |
| BoonOfTheFox / Hyena / YetiCrab / MorayEel | W | 523 / 528 / 538 / 533 | Word:46/23/52/54 | — | field formulas (`DI:522-540`); no `ctx.tiles` guard · t |
| BoonOfTheBat | T | 1050 | Tile:26 | T | engine `x ∈ {0,w-1}` and `y ∈ {0,h-1}`: ×5 · t |
| Bride | W | 543 | Word:28 | G | some `forever` and some `custom_bag` · t |
| Conifer | T | 1058 | Tile:67 | T | forever or custom_bag: `+var(1)` · t |
| InfiniteLoop (S) | T+W | 1106 / 1113 | Tile:23, Word:31 | T, — | T: forever or custom_bag → `count++`. W: `count>0` → `mult(100+2·count)` · t |
| FrostBite (S) | T+W | 1092 / 1099 | Tile:39, Word:30 | T, — | T: a number<0 → `count -= number`. W: `r ≥ 100` → `mult((r//100+1)·100)` · t |
| LucrativeInvestment (S) | W | 666 | Word:29 | G | per forever tile, `count++`; every 5th: `money += count//5` · t |
| PieceOfString | T | 1070 | Tile:26 | T | `var≥1`, `ncol>0`, `is_type(col0)` (no default) · t |
| Thermometer | T | 1018 | Tile:59 | T | `var≥1` and `i == 0`: ×var(1) · t |
| EmptyPlate | W | 571 | Word:28 | — | `mult(100·var)` · t |
| Bat | W | 481 | Word:31 | — | `mult(-100)` · t |
| Bingo | W | 505 | Word:26 | G | `_bingo_line` (`DI:485-501`): distinct engine coords equal a full row or column or, on a square grid, a diagonal · m |
| Joystick | W | 618 | Word:25 | G | tetromino (`DI:1193-1222`): 4 distinct coords, normalized, in the 19 one-sided shapes. The encoder sends the shape set as 16-bit masks of a 4×4 box · m |
| Weightlifter | W | 791 | Word:23 | — | §3.3 · m |
| LiterarySaga | A | 1225 | Item:24 | — | §1.3 · t |

FrostBite T: `I`-style `number` only, `glyph == NUMBER` with `number < 0` (`DI:1091-1096`).
Confirm against `D/FrostBite.cs:39` while porting.

### 5.5 Base hooks the DLC changed (already native; behaviour under groups)

The DLC commit diff (`git diff 78f3f79^ HEAD -- items.py`) changed these hooks. All of them are
already ported in batches 1–6 with the new behaviour:
* Ambulance and Dartboard became word hooks (`I:184`, `I:232`);
* Maple and DNA use `_cursed(..., ctx.tiles)`;
* JackOLantern and MischievousImp use `_cursed(..., ctx.all_tiles)`;
* Postbox uses `ctx.tiles`;
* BirthdayCake's sentinel is `-1000f`;
* PiggyBank's mult became `·3`;
* GoldenRecord became a submission hook (`I:830`);
* LuckyDice gained a dice branch (`I:957-961`; **not ported**, §2.4);
* Tile Ninja changed to `100 + used·5` (`I:1188`).

Under group views, the following must hold (no code change beyond §2.3–2.4):
* the `_cursed` list argument only matters for path-dependent VL (§4.3);
* `all_tiles` is `c.at`;
* the scattered-identity hooks (`scatter_idx` vs `c.path[i]`) compare grid indices, which
  views copy.

---

## 6. DLC search (`DlcSearch`, D5)

### 6.1 Python structure (the reference)

* `ExactSearch` sets `dlc_mode = not finale and needs_dlc_search(plan)` (`S:405-409`,
  `DS:62-76`). `run` delegates to `DlcSearch.run` (`S:1639-1640`), and so do `valid_word`
  (`S:785-787`) and `dlc_moves_ok` (`S:837-848`, the solver's move check `solver.py:54-55`).
* `DlcSearch.__init__` (`DS:204-223`):
  * a superset `Inventory` over every available scattered item (`DR:267-302`);
  * `WordRules(plan, es.trie, accumulator_words, min_len, part_max_len)` with
    `rules.max_len = es.max_len`;
  * `required` tiles under `DLCHumanBoyUnlock`.
* **Superset matcher** `_matcher(t, i)` (`DS:226-265`) returns `(wild, texts, codes)` per
  (tile, position), memoized:
  * Brackets without Queen are `(False, [""], ∅)`. A bracket is otherwise wild.
  * Index-dependent wild: EvilMonkey window, NumberGoUp numbers, and
    `numeric_wildcard(t, i, n)` for **any** `n` in `i+1..max_len`.
  * `texts` are `[word_srep]`, plus `"qu"` for q under Queen.
  * `codes` are `letter_codes`, with Shoshinsha column letters always added for cursed tiles.
* **Frontier** (`DS:97-118`): a map `ldiff → sorted unique trie-node array`. For each text, a
  tile:
  1. walks the text (an empty text keeps the nodes; a non a–z char gives empty, `DR:435-448`);
  2. separately takes one trie edge standing for the tile (wild: all children; otherwise the
     letter edges in `codes`), at `ldiff + len(text) - 1`.

  `_has_word`: `ldiff 0` contains a word node (`DS:195-198`).
* **`_FrontMemo`** (`DS:127-182`): transitions are memoized by
  `(front token, wild, texts, sorted codes)`, and fronts are interned by content. It resets
  above `max_units`. **The memo never changes results**; it only shares work.
* **Movement** `moves(path, sels)` (`DS:301-395`, game `D/GridUtilitySingleton.cs:856`,
  `:1047`, `:1082`).
  * Classes come from `inventory_insts_for(path tiles)`: `inventory_top`, plus the path's
    scattered items, plus nested parts.
  * **Output order matters** (DFS LIFO, then `found` insertion order, then sort ties):
    1. a White current tile: every available tile;
    2. FullMoon: `moon_key` matches;
    3. StrongSignal: the first tile is not a wire, `len ≥ 2`, a wire on the path, and
       `_viable(first, t)`;
    4. Goose, in item order: `is_type(colours[0])`.
  * Then one branch, in this order:
    * Sicilian, chess or arrow: the legacy `es.next_tiles(path, set, es.inventory_for(path))`
      (`S:484`, `S:415`), filtered.
    * Zodiac: first Astronaut's same-element tiles, then the element direction offsets
      (`M:96-101`, game y), trimmed to `offs[1:2]` under Comet (`plan.unpacked`), using the
      plan-level `hungry_snake` wrap, and excluding a non-cardinal wire.
    * Wire: the rotations that contain the reverse of the incoming direction (`DS:803-814`,
      `M:80-84`); with no incoming direction, all four cardinals. Passed through `_filter`
      (`DS:362`).
    * Domino: `adjacent` (no wrap) plus Helicopter's domino tiles. A wire counts only if it
      is cardinally connected (v5.17). Then `_domino_exits` (`DS:415-509`), which carries
      `d1`/`d2`/`prior_flip`, and is **not** passed through `_filter`.
    * Default: `adjacent(cur, wrap)`. A wire needs a cardinal `_wire_dir`.
  * `_filter` (`DS:397-412`, FilterInvalidDominoEntries) applies to every branch except the
    domino exits, and never from White.
  * `_at` (`DS:271-280`) uses game y (`h-1-y`), optional x wrap, and `clickable`.
* **enumerate** (`DS:512-566`):
  * Start tiles are the available, allowed and clickable tiles in `grid.available` order,
    optionally restricted by `starts`. The stack is popped LIFO.
  * Each tile steps the lower frontier (a lowercase letter) or the upper one.
  * A path is recorded when the lengths are OK and each non-empty frontier has a word.
  * Expansion stops at `len ≥ 2·max_len` or when both counts reach `max_len`.
  * The node budget is `es.exhaustive_node_budget` (`S:1442`).
  * Deadline and cancel checks run every 256 / 1024 nodes.
  * `run` also enumerates the accumulator trie (`DS:755-758`).
* **validate** (`DS:568-575`): required tiles, then `WordRules.concatenated` (Honeypot,
  `DR:691-722`) or `upper_lower` (`DR:668-689`). Each part is `valid_word` (`DR:655-666`):
  1. length check;
  2. `brackets_satisfied`;
  3. accumulator first (`_accumulator`, `DR:645-653`);
  4. then `_contained` (`DR:626-643`), using the path's **exact** `Inventory`
     (`inventory_insts_for(path)`), `is_wildcard(t, pos-in-all_tiles, all_tiles)`
     (`DR:340-353`), `letter_codes(t, s, i, bracket_depth(word,i)>0, is_cursed_in(t,[]))`
     (`DR:355-392`), and `match_tiles` (`DR:541-586`).

  The spelled word is the **smallest matching trie node id** (`DR:584-586`, `DR:529-538`;
  `length_matrices` rows are in BFS-id order, `DR:462-500`).
* **beam** (`DS:585-710`):
  * The proxy is `plan.score(path, "")`, word-independent and therefore always the fast form,
    passed through `key = rank`.
  * Widths: `[width or 256]` without a deadline; with one, a doubling schedule with patience.
  * `seen` deduplicates extensions.
  * `_diverse` (`DS:712-738`): sort by score, descending, **stable**. Half the width is split
    across buckets of non-bracket tile count (in first-appearance order), then the rest is
    filled in score order, then sorted again.
* **run** (`DS:740-800`):
  1. enumerate (35% of the budget) and the accumulator enumerate;
  2. if not exhaustive, beam (to 75%);
  3. `rest` = DFS finds not found by the beam, sorted by `(Σ value, len)` descending, stable,
     truncated to `max_exact_paths`;
  4. interleave the beam order (proxy, descending) with `rest`;
  5. validate each and `path_allowed` it, then score with
     `plan.score(p, text, words, groups)`;
  6. stable sort by `rank(score)`, then take `top_n`.

### 6.2 Phase S1 (D5, Python only, no results change)

* `DS:618`: `proxy` uses `plan.score_fast_value(path, "")[0]`.
* `DS:678-695`: batch each depth's new extensions through `plan.score_fast_values` before
  ranking. This is order-preserving: compute the scores, then run the same loop.
* `DS:794`: use `plan.score_fast_value(p, text, words=..., groups=...)` (§2.7) and build
  `Candidate(p, text, score, nondet)` from it.
* `S:861` (`_score_split`, Honeypot) gets the same treatment.
* Gate: none. `score_fast_value` falls back by itself.
* Test: `tests/engine/test_dlc_search.py` stays green.
* Shadow mode: `CWS_NATIVE_CHECK=1` compares every native value with `_score_ref`.

### 6.3 Phase S2: native movement, frontier, enumerate and beam (`src/search_dlc.cpp`)

**Static tables, built in Python** (`engine/native_dlc_search.py`), once per `DlcSearch`:
* **Per tile:** `clickable`, `allowed`, `lower`, `glyph`, game `(gx, gy)`, `wire_sym` and its
  rotations (as direction lists), `dom_lo`/`dom_hi`, `value`, the `domino_link_values` bitset
  over 0..63 (`M:232-246`; any value outside that range is `Unsupported`), `zelem`, `moon_key`
  id, `srep_id` and the listless curse mask for `_viable`, `in_void`, and `tile_type`.
* **Matchers:** for every (tile, i < 2·max_len), the result of `_matcher` interned to an id.
  Each id has `wild`, up to 2 texts (a text is an a–z code sequence of ≤ 2 letters, `""`, or
  `FAIL`), and a 26-bit code mask.
* **Inventory class bits:** a base mask from `inventory_insts_for([])`, plus a per-scattered-tile
  mask over the movement classes {HungrySnake, FullMoon, StrongSignal, Goose, Astronaut,
  Helicopter, PowerOfFriendship, PowerOfLove}.
  * `moves` uses base | OR(path tiles).
  * Goose: an ordered list of colour type ids per item, in `items` order. Path Gooses are
    appended in path order after the inventory ones, exactly like `inventory_insts_for`:
    inventory, then path scattered, then nested.
  * Comet and `plan.hungry_snake` are plan constants.
* **Legacy branch:** chess/arrow/Sicilian movement. Reuse `search.cpp`'s per-tix movement
  tables (`search.md` §3.1, built by `_jit`). `es.inventory_for(path)` depends on path items,
  so pass the same tables native search already builds. If the board needs a table that
  native search doesn't support, gate the DLC search off (`"dlc_legacy_moves"`).

**Kernel.**
* `Sel {idx, dir(dx,dy), d1, d2, prior_flip}`. `d1`/`d2` are `(int8 which, bool flipped)` or
  none.
* `moves()` reproduces §6.1 exactly, including `seen` dedup order and `_filter`.
* The frontier is a small vector of `(ldiff, set_id)`, sorted by ldiff. Sets go in the existing
  `SetPool` (`src/search.cpp:233-308`), extended with:
  * `walk(set, text)` (fails on `FAIL`);
  * `children(set)` (wild);
  * `edges(set, mask)`;
  * a transition memo keyed `(front_id, matcher_id)`.

  The sets are sorted and unique. Only emptiness, word membership and the minimum word node
  are read, so any canonical order gives equal results.
* `enumerate`: the same LIFO stack, budget and termination. The `found` map keeps insertion
  order (reuse `FoundMap`, `src/search.cpp:196`).
* `beam`, deterministic mode only (no deadline, no cancel; **gate otherwise**):
  * the fixed width (`width or 256`);
  * proxy through the compiled plan (`score_path` with no groups);
  * `rank` through `RankSpec` (`search.md` §8);
  * `_diverse` exact, with stable sorts (`std::stable_sort` with the same keys and reversal
    semantics: Python `sort(reverse=True)` keeps equal items in their original order).
* A proxy call that the native frame does not finish takes the GIL and calls `plan.score` (the
  existing `C7` contract, `search.md` review correction C7). A Python exception gives `-inf`,
  as at `DS:617-620`.

**Run assembly:** `rest` sort, interleave, then validation (S3, or a per-path Python callback
in S2), then scoring with groups, then a stable rank sort.

**Gates** (`native_search.gate`, `native_search.py:270-290`): replace `"dlc"` with:
* `deadline`/`cancel` set, unless the caller accepts the deterministic schedule;
* `honeypot` (until S3 ports `concatenated`);
* the plan does not compile natively (as today, through the scorer);
* `plan.rng` set;
* `starts` with unexpected types.

### 6.4 Phase S3: native `WordRules` (`src/wordrules_dlc.cpp`)

* `Inventory(path)`. Bits per class, plus:
  * the colour lists for RedEnvelope, CreepyCrawly, SpicyPepper, Automobile and Flamingo (first
    colour);
  * the EvilMonkey level (first in order);
  * the union of CremeCaramel letters;
  * the Shoshinsha strings, computed per path with `is_cursed_in(t, path)`, which uses VL with
    the list (§1.7);
  * `money` for MoonCake.

  All of these are encoder-prepared per scattered tile and combined per path, in item order
  where "first" matters.
* `numeric_wildcard`, `is_wildcard` and `letter_codes` follow `DR:313-392` line for line. The
  `NumberGoUp` monotonicity test uses `number_float`, in double, from `M:312-315`.
* `match_tiles`: the generic frontier walk, then the minimum word node id among the final
  `ldiff 0` word nodes. The `_match_by_length` shortcut (`DR:503-538`) gives the same node by
  construction, so a single implementation suffices. Spell the word with the trie parent
  chain.
* `upper_lower` and `concatenated`, with `accumulator_pairs` and `part_max_len`.
* The accumulator tries are built from `plan.accumulator_words`.
* `concatenated` calls `_accumulator(tiles, part, [word])` with a **one-word trie per call**.
  Precompute one tiny trie per pair word.

---

## 7. Parity strategy

1. **Recording** (owner F): a new `scripts/native_dlc_record.py`. For every capture
   `_load`-able by `scripts/engine_replay.py:39-46` with a name `≥ 20261125` (currently 480 plans,
   370 `dlc_ref`):
   * build the plan (`sim.replay.prepare_replay`);
   * record:
     1. the submitted path, with the capture's words and the `upper_lower`/`concatenated`
        groups;
     2. every `plan.score` call of `DlcSearch.run(deadline=None)` on the full dictionary trie
        (the beam proxies and the final group scores);
     3. 200 random legal walks per plan via `DlcSearch.moves`, each scored with `word=""` and
        with random synthetic two-group splits (lowercase vs not; a Honeypot cut);
     4. plans re-scored with Human Boy, Overhand and Hourglass toggled through
        `extras` (repeat and reverse coverage).
   * Format: `(plans, calls)` with `kwargs = {"words", "groups"}`. This is already the
     `native_parity.py` format (`scripts/native_parity.py:6-8`).
   * Extend `native_parity.py --live` to compare against `_score_ref` when `plan.dlc_ref` holds.
     This already happens implicitly through `_score_fast`; make it explicit and report it.
2. **Committed fixture:** `tests/fixtures/native/dlc_score_calls.pkl.xz`, about 3000 calls over
   at most 300 plans (`--make-fixture`), preferring covered calls and keeping 10% multi-group.
   `tests/engine/test_native_dlc_parity.py` runs it with `CWS_REQUIRE_NATIVE=1` and the state
   check on (`native.set_state_check(True)`). Coverage counts by `compile_reason` and status are
   asserted to stay below the thresholds recorded at landing.
3. **Per-batch synthetic tests:** `tests/engine/test_native_dlc_{a,b,c,d}.py`.
   * Boards come from `tests/engine/test_dlc_items._put` and `test_engine_units._board`.
   * For each class, cover: single word; lowercase plus uppercase; Honeypot split;
     repeats (Human Boy, Overhand); `hourglass_odd`; and the edges (an empty group, ×0,
     zero-probability dice, a full-probability die, an unknown dice face, an unknown zodiac
     symbol, odd bracket strings `")("`, `"(("`, a non-paren char).
   * Plus a seeded fuzz over random DLC boards, in the style of `tests/engine/native_fuzz_b5.py`.
   * Every assertion compares `(score value, int vs inf type, nondet)` with `_score_ref`.
4. **Game truth:** `scripts/engine_replay.py`, run with native on and off, must give
   identical score and validity buckets. The known 40 dice and random mismatches (memory
   `dlc-port`) stay the same set.
5. **Search** (D5): shadow-compare `native DlcSearch.run(deadline=None)` against Python on all
   336 DLC-search capture boards, for each rank spec the solver uses. Compare the full
   candidate lists (path, text, score value and type, nondet, order) and
   `es.stats.extra["exhaustive"]`. S1 needs only the existing `test_dlc_search.py` plus a
   check-mode run.
6. **rng:** with `plan.rng = random.Random(seed)`, every call on a dice plan must return None
   from native (counted under `"rng"`), and Python's sampled result is unchanged. Without dice
   classes, rng plans stay native.

---

## 8. Work batches (disjoint files) and order

Each batch gets a private build (`native\build.ps1 -Name <batch>`, `native/CONTRIBUTING_HOOKS.md`).

| batch | owner files (exclusive) | depends on | content |
|---|---|---|---|
| **F** frame (lands first, about 1 week) | `src/plan.h`, `src/hooks.h`, `src/hooks_common.h`, `src/frame.{h,cpp}`, `src/module.cpp`, `src/registry.cpp`, new `src/dlc_common.h`, stubs `src/hooks_dlc_{a,b,c,d}.cpp` and `src/search_dlc.cpp`, `native/CMakeLists.txt`, `src/hooks_b5.cpp` (JigsawPiece and LuckyDice only), `engine/native.py`, `engine/calc.py` (`score_fast_value(s)` signature only), `engine/native_items.py` (loader loop only), `scripts/native_dlc_record.py`, `scripts/native_parity.py`, `tests/engine/test_native_dlc_frame.py`, `tests/engine/test_native_dlc_parity.py`, `tests/fixtures/native/dlc_score_calls.pkl.xz` | — | §1–§4, §2.4 fixes, groups and views, dice EV helpers, the LiterarySaga apply (it needs `c.ng`), R1/R2/R5, the fallback gates, the recording. Exit criterion: all 48 hookless DLC capture plans are native with 0 mismatches. |
| **D1** dice / hyper / lowercase / numbers | `src/hooks_dlc_a.cpp`, `engine/native_items_dlc_a.py`, `tests/engine/test_native_dlc_a.py` | F | §5.1 (32 classes) |
| **D2** wires / dominoes / submission | `src/hooks_dlc_b.cpp`, `engine/native_items_dlc_b.py`, `tests/engine/test_native_dlc_b.py` | F | §5.2 (22 classes) |
| **D3** brackets / zodiac | `src/hooks_dlc_c.cpp`, `engine/native_items_dlc_c.py`, `tests/engine/test_native_dlc_c.py` | F | §5.3 (27 classes) |
| **D4** context / state / VL / specials, then v2 path-dependent VL | `src/hooks_dlc_d.cpp`, `engine/native_items_dlc_d.py`, `tests/engine/test_native_dlc_d.py`; for v2, a `vl_pathdep` section appended to `src/dlc_common.h` **after** F hands the file over | F | §5.4 (32 classes) and §4.3 |
| **D5** DLC search | `src/search_dlc.{h,cpp}`, `src/wordrules_dlc.cpp`, `engine/native_dlc_search.py`, `engine/dlc_search.py`, `engine/search.py` (the `_score_split` line and the gate call only), `engine/native_search.py` (`gate` only), `tests/engine/test_native_dlc_search.py` | F (API only). S1 can start immediately; it needs §2.7's `score_fast_value` kwargs, so stub them until F lands | §6.2 → §6.3 → §6.4 |

* F's stub registration functions and loader loop mean D1–D4 never touch shared files.
* A batch's classes become native when its plan's last missing class lands, so measure
  coverage after each merge with `scripts/native_parity.py`.
* While D batches are open, the `NATIVE_IDS` / `KIND_MISMATCH` checks (`N:199-229`) keep any
  plan with an unported class on Python automatically.

---

## 9. Risks and parity traps

1. **Read index vs write index in tile steps** (§1.2). Every tile hook in group form reads
   `cat[i]` and writes `ts[i]`. A hook that "helpfully" writes `ts[vpos[i]]` is wrong. Test it
   with a lowercase letter in the middle of the path.
2. **`c.n` changes meaning.** It is the view length. Any whole-path reader of `ts` uses `c.np`.
   JigsawPiece is the only such reader today (§2.4); audit new hooks for it.
3. **Wrap and martini follow the view** (`I:427,454,1079`, `DI:121-126`). A HungrySnake
   scattered tile in the upper group does not wrap the lowercase group's word hooks.
4. **Python sort stability and order of insertion**, in search: the `found` dict order, the
   `moves` `seen` order, `rest.sort(..., reverse=True)` and `_diverse`. One reordering changes
   which equal-score path wins.
5. **Dice EV is an engine model, not the game.** Parity is with Python's EV. The game's
   score differs per roll (the known replay mismatches). Don't "fix" the native EV against
   captures.
6. **`_int` coercions of `_fields`** (strings, floats, bools) must happen in Python. Never
   reimplement them in C++.
7. **Duplicate stateful scattered items** keep the existing `S_DUP_SCATTERED` rule. The DLC
   stateful classes add more such cases (a MagicBeans scattered tile, for example).
8. **Unknown symbols:** an unknown dice face is 0 and still a die; an unknown zodiac symbol has
   `zpos 0` and element `""`. These are exact as encoded. Don't map them to −1.
9. **`numeric_wildcard` over any word length** in the superset matcher (`DS:248`). This is
   superset-only; S3 validation must use the exact `len(all_tiles)`.
10. **Memory caps** (`_FrontMemo.max_units`, the `SetPool` reset) must never change results.
    Test with a tiny cap.
