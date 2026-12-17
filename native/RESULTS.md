# cws_native: integration results (2026-12-08)

`cws_native` is the C++ port of `calc._score_fast` (all 128 hooked item classes of batches
1-6) plus the deterministic exact search (`engine/native_search.py`, `native/src/search.cpp`).
Python stays the reference and the fallback. Everything below was measured on the main
checkout (branch `dlc`, HEAD 2781e25 plus the uncommitted native work) on a Ryzen 7 9700X
(8 cores, Windows 11, Python 3.12, MSVC 2022), with the module built from the current sources.

**Summary.** Results are bit-identical everywhere, with 0 mismatches:

* 1.34M native score results and 604 native searches checked live in 11 real PPO episodes;
* 189k recorded calls replayed through `native_parity.py`;
* the 3000 calls of the committed fixture.

All 11 episodes also play identical trajectories with native on and off. Real training
episodes run **2.5x** faster in one process and **1.6x** faster in the 6-worker pool (2.1x in
summed episode time). The biggest remaining gap was Nat-H4's Random Access Memory pin, a
container item, now ported (section 8). Phase 2 (section 9, on HEAD 3395cff) adds cheaper
simulator state copies: **2.38x** single-process steps/s over 3395cff on 25 episodes (3.8x on
Nat-H4 crown runs) and 1.49x summed pool episode time, with identical trajectories.

## 1. Build and install

| step | result |
|---|---|
| `native\build.ps1 -Name final -Clean -Install` | clean CMake + Ninja build (MSVC, /O2 /fp:precise), copied into the venv |
| `pip install --no-build-isolation .\native` | builds and installs wheel `cws-native 0.1.0` (scikit-build-core) |
| load check | `LOAD_ERROR None`, `STALE False`, ABI 3, 128 hook classes registered |

## 2. Parity

### Committed fixture (`tests/fixtures/native/score_calls_sample.pkl.xz`)

3000 calls over 400 plans. Coverage is 3000/3000 (100%), with **0 mismatches** against the
recorded results and against `_score_fast` run now (`--live`). Because the fixture still matches
the live Python results, it is not stale, so it was not regenerated. Its source recording
(`hp2/calls.pkl`) no longer exists.

| (us per call, 3000 calls) | warm | cold (per-plan caches dropped) |
|---|---|---|
| `calc._score_fast` | 7.29 | 21.35 |
| `native.score_value` | 0.62 | |
| `EnginePlan.score_fast_value` | 0.50 | |
| `native.score_paths` (batched per plan) | 0.32 | 30.70 incl. compile |

### Fresh real workload: 11 PPO episodes

`hp2/calls.pkl` was gone, so a new workload was recorded with `scripts/native_e2e.py check`. It plays
11 episodes with policy `ppo3g2/weights.pt`, using `arrange=True`, `keyed=True`, `shaping=0.15`.
The episodes cover all 11 characters, crowns 0-7 and one Masochist quest (`JOBS` in the script).
The run used `CWS_NATIVE_CHECK=1`. Each call was compared live:

* **Searches:** 638 in total. 604 ran natively, and each result was compared with a fresh Python
  `ExactSearch` on a pickled copy of the plan, scored in pure Python (`_NATIVE_ON=False`). The
  lists matched in full: 76,386 candidates, with identical paths, words, order, score value and
  type, and nondeterministic flag. The other 34 fell back (`scorer:container`, Nat-H4).
* **Score calls in the production paths:**

  | caller | calls | native | fallback |
  |---|---|---|---|
  | `score_fast_value` from Capybara EV (`solver._expected_score`) | 180,360 | 180,360 | 0 |
  | `score_fast_value` / `score_fast_values` inside Python searches | 102,142 | 0 | 102,142 (container) |
  | direct `plan.score`: `rules._objective` 5,576, `encounter.score_preview` 3,274, `money_words` 173 | 9,023 | 8,819 coverable* | 204 (container) |

  \* These callers read `EngineResult` through `plan.score`, which always runs Python. Native
  results were computed alongside only to check them.
* **Reference searches:** 1,147,148 paths were scored natively and compared with Python.
* **Mismatches: 0.**

`scripts/native_parity.py <calls.pkl> --live --bench` over the 291,525 recorded calls (4050
plans) gives:

```
native coverage: 189179/291525 = 64.89%
    102346  35.11%  container          (all RandomAccessMemory = Nat-H4's pin, one episode)
mismatches: 0
  cold: _score_fast                           15.84 us/call
  cold: native.score_paths incl. compile       5.78 us/call
  _score_fast                                 13.92 us/call
  native.score_value                           0.63 us/call
  EnginePlan.score_fast_value                  0.63 us/call
  native.score_paths (batched per plan)        0.36 us/call
```

### End-to-end trajectories (the real requirement)

`scripts/native_e2e.py traj`, run once with native on and once with `CWS_NO_NATIVE=1`, then
`compare`. Each episode is compared on its actions, log-probs, rewards, outcome, stage, steps and
a SHA-256 of every observation tensor.

| run | identical |
|---|---|
| native scorer + native search vs `CWS_NO_NATIVE=1` | **11/11** |
| native scorer only (`CWS_NO_NATIVE_SEARCH=1`) vs `CWS_NO_NATIVE=1` | **11/11** |
| after the Capybara change (section 6) vs `CWS_NO_NATIVE=1` | **11/11** |
| 6-worker pool, 60 sampled training jobs (section 4b) | same 5,856 steps in both arms |

## 3. Tests

| run | result |
|---|---|
| baseline before native (`CWS_NO_NATIVE=1`, earlier) | 3020 passed, 9 skipped, 49 xfailed, 1 xpassed |
| `pytest tests -n 6`, `CWS_REQUIRE_NATIVE=1` | **5074 passed**, 9 skipped, 49 xfailed, 1 xpassed (6:00) |
| `pytest tests -n 6`, `CWS_NO_NATIVE=1` | **3020 passed**, 2050 skipped, 49 xfailed, 1 xpassed (8:05) |
| `pytest tests/engine -n 6`, `CWS_REQUIRE_NATIVE=1 CWS_NATIVE_CHECK=1` (the CI native job) | **3157 passed**, 7 xfailed (1:37) |

The difference from the baseline is the native suites (`test_native_*`), which skip without the
module. With it disabled they now skip with the reason `disabled (CWS_NO_NATIVE=1 ...)` instead of
`None`. No failures.

## 4. Speed (interleaved A/B, native vs `CWS_NO_NATIVE=1`)

The arms alternated (nat, py, nat, py) on an otherwise idle machine. One stray single-threaded
process used one core throughout and affected both arms equally.

### (a) Real PPO episodes in one process (`native_e2e.py wall`, 11 episodes, 1139 steps)

| | run 1 | run 2 | steps/s |
|---|---|---|---|
| native | 33.6 s | 33.9 s | **33.8** (38.0 without Nat-H4) |
| Python | 85.2 s | 85.0 s | 13.4 (13.2 without Nat-H4) |
| speedup | | | **2.52x** (2.87x without Nat-H4) |

Per episode (best of 2):

| character | crown | steps | native | Python | x |
|---|---|---|---|---|---|
| Sam Gambit | 0 | 94 | 2.29 s | 5.33 s | 2.33 |
| Nat-H4 (RAM pin, not ported) | 2 | 89 | 5.92 s | 5.58 s | 0.94 |
| Wet Dennis | 4 | 36 | 0.40 s | 0.46 s | 1.15 |
| Prismatic Bean (Capybara) | 7 | 80 | 2.03 s | 5.62 s | 2.77 |
| Nina Nix | 1 | 123 | 2.61 s | 5.99 s | 2.29 |
| Sandy Saguaro | 5 | 94 | 3.72 s | 9.78 s | 2.63 |
| Spike (Masochist) | 0 | 122 | 2.27 s | 5.41 s | 2.38 |
| Bones the Dog (Capybara) | 3 | 140 | 2.97 s | 9.29 s | 3.13 |
| Octacles | 6 | 117 | 3.52 s | 22.15 s | 6.30 |
| Hayley Bayles | 2 | 148 | 4.19 s | 9.15 s | 2.18 |
| Sock Head | 4 | 96 | 3.46 s | 5.97 s | 1.72 |

Nat-H4 runs 3-6% slower with native on, because the failed compile and gate checks cost a little
per plan. Before the Capybara change in section 6, the single-process speedup was 2.33x.

### (b) Training-style rollout: the rl.ppo pool with 6 workers and 60 jobs

`train_time.py` was no longer available (its scratchpad was emptied), so this test uses the
same worker setup instead. It runs `spawn_pool(6, init_worker)` with `play`, on 60 jobs from
`ppo.sample_job` using the ppo3g2 settings: crown weights, quest share 0.25, targets mix
0.8/0.1/0.1, shaping 0.15, arrange, keyed and `record=True`.

| | run 1 | run 2 | summed episode secs |
|---|---|---|---|
| native | 77.5 steps/s | 77.6 steps/s | 278.9 s |
| Python | 49.3 steps/s | 49.2 steps/s | 585.1 s |
| speedup | **1.57x** (wall) | | **2.10x** (2.50x without Nat-H4) |

The wall-clock speedup is lower than the summed-time speedup because of the tail. The longest
native episode takes 41.9 s of the 75.5 s wall, and Nat-H4 episodes, which run all in Python,
take 29% of native episode time.

### (c) F8-style searches (`scripts/search_benchmark.py`, default 20 s budget)

F8 searches have a deadline, so they run the **Python** search with native **scoring** only. The
native search runs only for deadline-free searches: simulator, training and tests.

| board set | workers | native | Python |
|---|---|---|---|
| `--latest 20`: 19/20 are DLC boards (`dlc_ref`, no native), 1 is native | 1 | 318.2 s | 318.0 s |
| | auto | 296.3 s | 296.1 s |
| 20 newest pre-DLC captures (mostly Nat-H4, container) | 1 | 56.5 s | 56.0 s |
| 20 dense native-covered pre-DLC boards (25 tiles) | 1 | 141.2 s total; 18.8 s on the 14 boards under budget in both | 158.0 s; 35.2 s (**1.87x**) |
| | auto | 83.9 s total | 136.1 s (**1.62x**) |

The searches are deadline-bound, so the best scores stay the same or improve. On the dense boards
with one worker, 2 boards found a higher best score natively. With auto workers, 4 boards that hit
the 20 s budget in Python finished natively in 9-13 s, with 20/20 the same best score. On the
`--latest 20` DLC boards, one board differed by timing alone (both arms run Python there).

Native coverage of all pre-DLC captures: 2706 of 2992 boards compile natively (90.4%). 283 fall
back on `container` (Nat-H4's RAM), and 3 fail to replay.

## 5. Where an episode's time goes now

Measured over the same 11 episodes with unprofiled `perf_counter` timers around the entry points
(scratch `split.py`):

| | native: 33.6 s | Python: 84.4 s |
|---|---|---|
| search in total (`exact_find_best_words`) | 13.9 s (41%) | 64.1 s (76%) |
| - native search (`native_search.find`: C++ enumeration, beam, shortlist, native scoring) | 8.9 s (27%) | - |
| - Python search fallback (Nat-H4), Capybara EV, plan build | 5.0 s (15%) | |
| - of which Python scoring inside searches | 2.5 s (7.5%), 102k calls, all Nat-H4 | 23.4 s (28%), 1.43M calls |
| simulator state clones (`agent._pickle_clone`) | 11.3 s (34%) | 12.0 s (14%) |
| torch (`Actor.choose`) | 1.3 s (4.0%) | 1.4 s (1.6%) |
| direct `plan.score` (sim previews, arrange `_objective`) | 1.1 s (3.3%) | 1.0 s (1.2%) |
| `EnginePlan.build` | 0.8 s (2.4%) | 0.7 s (0.9%) |
| rest (simulator, action building, RL glue) | 5.2 s (15%) | 5.2 s (6%) |

Native scoring itself is small. The 1.15M natively scored reference paths cost about
0.4-0.6 us each, so about 0.5 s over the 11 episodes, roughly 1.5%. Most native search time is
enumeration. In a cProfile run of Sandy Saguaro, `native_search.find` takes 1.86 s of a 5.35 s
episode. Of that, 0.09 s is the Python table build (`build_tables`) and the rest is the C++ call.
The simulator's state clones are now the largest single cost.

## 6. Changes made during integration

* `engine/solver.py` `_expected_score` (Capybara EV over slot orderings) now scores through
  `plan.score_fast_value`. That call runs natively: up to 512 orders are compiled per plan,
  then it falls back to Python, and the result is the same either way. This covers 180k calls in
  11 episodes, and it made Capybara episodes 1.4-1.6x faster. Tested by
  `test_native_parity.py::test_capybara_expected_score_native_orders`, which runs 14,400
  orderings, past the cap, and checks that EV/min/max match Python.
* `engine/native.py`: when the module is disabled, `LOAD_ERROR` now gives the reason instead of
  None.
* `thunderstore/CursedWordsSolver.spec` bundles `cws_native` when the build Python has it, and
  prints which way it went. PyInstaller 6.22.3 put `_internal/cws_native.cp312-win_amd64.pyd` in
  the bundle. The frozen `CursedWordsSolver.exe explain` loads it (not stale: the bundle has no
  `native/src`). With the `.pyd` deleted, the same command falls back to Python with identical
  output. The bundle is 4.5 GB because the venv's torch gets collected. That was already the case
  and is not caused by native.
* `.github/workflows/test.yml`: the Linux `native` job (gcc) now installs `.[dev,fast,native]`.
  numba is needed because the native search builds its tables with `engine/_jit.py`; without it
  every search falls back and `test_native_search.py` skips. The job also runs
  `native_parity.py` on the committed fixture. It has not run on Linux yet, because this machine
  has no Linux toolchain. In the sources, compiler-specific code is behind `_MSC_VER` with
  `__builtin_*` fallbacks, and the only libm call is `nearbyint`.
* `README.md`: native build and test instructions, plus an updated performance note.
* `scripts/native_e2e.py` (new): the check, traj, compare, wall and prof harness used above.

## 7. Remaining gaps, by impact

1. ~~**Containers**~~: ported 2026-12-11 (section 8). IceCube is a DLC class, so its plans are
   `dlc_ref` and stay on Python.
2. **DLC plans** (`dlc_ref`) and DLC searches stay on Python. 19 of the 20 newest F8 captures are
   DLC boards. The simulator is not DLC-ported yet either.
3. `rl/rules.py:_objective` (arrange) and `sim/game/encounter.py:score_preview` call `plan.score`
   but read only `.score`. Switching them to `plan.score_fast_value` would save about 1 s per 11
   episodes (about 3%). Those files are outside the engine.
4. The native search needs numba only for its table builder (`engine/_jit.py`). Moving those
   pure-numpy builders out of `_jit` would remove that dependency.

## 8. Containers (2026-12-11, ABI 4)

RandomAccessMemory (Nat-H4's pin), Frankenstein and Snapshot now compile, in slots and as
scattered board items. Measured in a worktree at fb5dabc on the same machine. Other sessions
were running on it at times, so the pool numbers are noisy (see below).

**Design.** The containers are compiled in Python (`native._container`). Each item record has
a `kind` (`plan.h` `ItemKind`):

* `IK_CONTAINER` (RAM, Frankenstein): `parts_off`/`parts_len` point into a plan-level `parts`
  list. The frame applies each part once, in order, whatever the entry's repeats. Hourglass
  reverses the entries but never the parts.
* `IK_REDIRECT` (Snapshot): `target` is the record of `nested[0]`. It is applied `reps` times,
  or never if the target has no TILE/WORD/SUBMISSION hook (for example Scissors).

These follow `calc._score_fast` F11 and `_apply_dyn`. Every part and target gets a record of
its own, because Python clones it with its container. Identity tests therefore hold: a part is
never a slot record, a stateful part has its own per-call state, and a nested container is
not expanded again (C8). One branch needed a Python-computed table: the Arrivals/Departures
`inst in ctx.stickers[k].nested`, which uses dataclass `==`. It goes into the hook's extras
(`_frankenstein_extras`). `plan.unpacked` no longer rejects containers, because no non-DLC
hook reads it.

`engine/dlc_search.py`'s beam proxy now scores through `plan.score_fast_value`, which gives
the same value and type. Crown-7 Nat-H4 boards run the DLC search (`dlc_mode`), and its 65k
proxy calls per episode were Python-only.

**Coverage.** The recording comes from 14 real Nat-H4 PPO episodes: crowns 0-7 plus 6 quests
(PlayingFavourites, TheBonesRound, Lexographer, SicilianDefense, Masochist, Chromaphilia), with
policy ppo3g2, arrange, keyed and shaping 0.15. It holds 518,038 calls on 5,352 plans.

| | before | after |
|---|---|---|
| native coverage | 270,677 (52.3%) | **445,927 (86.1%)** |
| `container` | 175,250 (33.8%) | 0 |
| `kwargs:groups,words` (DLC search, multi-word groups: `_score_ref` by design) | 72,111 (13.9%) | 72,111 (13.9%) |
| native vs live `_score_fast` mismatches | 0 | **0** |
| round-log captures that compile (all 3,433) | 2,815 (283 `container`) | 3,098 (0 `container`; the rest are 332 `dlc_ref`, 3 fail to replay) |

Calls whose recorded value differs from the pickled plan are not mismatches. `arrange`
permutes `plan.stickers` in place, and the plan is pickled at episode end. Re-permuting the
stickers reproduces the recorded values.

Per call, warm, on the 445,927 covered calls: `_score_fast` takes 22.1 us. `native.score_value`
takes 0.71 us, and the batched form takes 0.41 us. Cold, including compile: 23.8 us vs 4.0 us.

**Parity.**
* Check mode (`CWS_NATIVE_CHECK=1`, every call compared live) on the 14 episodes:
  * 1,047 native searches matched a fresh Python `ExactSearch` (96,359 candidates).
  * 445,927 production score calls (`score_fast_value`, `plan.score`) and 1,756,202 score
    calls inside the reference searches matched.
  * The only search fallbacks were 10 `dlc` searches (crown-7 lowercase boards).
* Trajectories (actions, log-probs, rewards, outcome, observation hashes) were **25/25
  identical** in two comparisons, new native vs `CWS_NO_NATIVE=1` and new native vs the
  fb5dabc native build. The 25 episodes were the 14 Nat-H4 runs plus the 11 original `JOBS`.
* On the 283 container capture boards: 84,900 random-path score calls, and 60 native searches
  with training budgets (82,565 candidates). All were identical.
* `tests/engine/test_native_containers.py` (25 tests) covers:
  * every container class, nesting, Scissors, GoldenRecord, hookless and stateful parts;
  * Hourglass 0/1/2, Overhand and Human Boy over Snapshot and container stamps, Playing
    Favourites, and the Arrivals/Departures Frankenstein branch;
  * Capybara-style in-place swaps, a duplicate container (fallback), scattered containers,
    3x70-plan fuzz, native search on a RAM board, and the committed
    `nat_h4_calls_sample.pkl.xz` (2,000 recorded calls, 100% native).
* Mutants were caught by 10 tests: parts reversed, and the Frankenstein branch removed.

**Tests.**

| run | before (fb5dabc) | after |
|---|---|---|
| `pytest tests -n 6`, `CWS_REQUIRE_NATIVE=1` | 5074 passed, 9 skipped, 49 xfailed, 1 xpassed | **5099 passed**, 9 skipped, 49 xfailed, 1 xpassed |
| `pytest tests -n 6`, `CWS_NO_NATIVE=1` | | 3020 passed, 2075 skipped, 49 xfailed, 1 xpassed |
| `pytest tests/engine -n 6`, `CWS_REQUIRE_NATIVE=1 CWS_NATIVE_CHECK=1` | | 3182 passed, 7 xfailed |

**Speed.** Single process, `native_e2e.py wall`. The arms were interleaved (new, base, new,
base), plus one `CWS_NO_NATIVE=1` run. Steps/s is from the best run.

| episodes | steps | fb5dabc native | new native | Python |
|---|---|---|---|---|
| Nat-H4 crown runs with the RAM pin (9) | 1,040 | 9.1 | **20.4** (2.2x) | 9.9 |
| the same without job 7 (crown 7, DLC search) | 948 | 10.8 | **32.6** (3.0x) | 11.7 |
| Nat-H4 quest runs (6; quests replace the pin) | 567 | 42.7 | 44.2 | 15.4 |
| other 10 characters | 1,050 | 35.3 | 37.8 | 12.2 |
| all 25 | 2,657 | 16.9 | **29.0** (1.7x) | 11.6 |

Per Nat-H4 crown episode (fb5dabc -> new, best of 2):

| crown | time |
|---|---|
| 0 | 6.6 -> 3.0 s |
| 1 | 13.1 -> 4.6 s |
| 2 | 19.3 -> 4.9 s |
| 3 | 11.3 -> 3.7 s |
| 4 | 21.7 -> 6.0 s |
| 5 | 5.6 -> 2.4 s |
| 6 | 4.0 -> 2.1 s |
| 7 | 25.7 -> 21.9 s (the DLC search dominates) |

**Training-style pool.** Same setup as section 4b: 6 workers, 60 `sample_job` jobs, 5,677
steps, of which 8 are Nat-H4 jobs.

| pair | fb5dabc | new |
|---|---|---|
| 1 | 95.4 steps/s | 172.2 steps/s |
| 2 | 97.3 steps/s | 131.4 steps/s |
| 3 (quietest machine) | 151.9 steps/s | 186.1 steps/s (1.23x) |

Nat-H4 summed episode time fell from 74-87 s to 23-29 s (49.9 -> 23.0 s in pair 3). Its share
of episode time fell from 22-25% to 12-13%.

**Remaining on Nat-H4 episodes.** These are the DLC search (`dlc_mode`, crown 7) and its
multi-word `groups` validation calls, which go to `_score_ref` by design. Nothing else falls
back.

## 9. Phase 2 integrated: containers + cheaper simulator state copies (2026-12-14)

Section 8 (containers, ABI 4) and the simulator clone work were developed separately on
fb5dabc. Both are now applied together on HEAD 3395cff, which adds the v5.17 engine mechanics
(Full Moon `moon_key`, domino/wire exits, Duck, Chicken Foot, Naughty List) and the CMake venv
detection. The applies merged cleanly, with no conflicts. The module was built with
`native\build.ps1 -Name final -Clean -Install` and loads with `LOAD_ERROR None`, `STALE False`,
ABI 4. The reference arm is a temporary worktree at 3395cff with its own native build (ABI 3).

**Simulator state copies** (`sim/game/agent.py` `snapshot`/`restore`, `rl/actions.py`
`CandidateBuilder`, `sim/game/encounter.py`, `rl/rules.py`). The design is described in
docs/game-research/sim-game.md, "State copies":

* one pickle per decision, restored for each afterstate;
* one engine plan per decision for straight submits;
* move afterstates copy only the player's item rows, and a reorder-only move pickles nothing;
* the game RNG is rebuilt with `setstate` rather than pickled;
* the cyclic GC is paused during `build()`.

`CWS_CHECK_SNAPSHOT=1` re-verifies every snapshot and memoised submit.

**Tests** (`pytest tests -n 6`, both trees measured on this machine):

| run | HEAD 3395cff | integrated |
|---|---|---|
| `CWS_REQUIRE_NATIVE=1` | 5081 passed, 9 skipped, 49 xfailed, 1 xpassed | **5115 passed**, 9 skipped, 49 xfailed, 1 xpassed (6:11) |
| `CWS_NO_NATIVE=1` | 3027 passed, 2050 skipped, 49 xfailed, 1 xpassed | **3036 passed**, 2075 skipped, 49 xfailed, 1 xpassed (7:54) |
| `tests/engine`, `CWS_REQUIRE_NATIVE=1 CWS_NATIVE_CHECK=1` | | **3188 passed**, 7 xfailed |

The +34 tests are `test_native_containers.py` (25, which skip without the module) and
`tests/sim/test_snapshot.py` (9). There are no failures.

**Trajectories** (actions, log-probs, rewards, outcome, observation hashes). All runs use policy
ppo3g2 with arrange, keyed RNG and shaping 0.15. The 25 single-process episodes are:

* 14 Nat-H4 runs: crowns 0-7, plus the quests PlayingFavourites, TheBonesRound, Lexographer,
  SicilianDefense, Masochist and Chromaphilia;
* the 11 `native_e2e.py` `JOBS`, one per character, including Spike's Masochist run.

| comparison | result |
|---|---|
| integrated native vs HEAD native, 25 episodes | **25/25 identical** |
| integrated native vs integrated `CWS_NO_NATIVE=1`, 25 episodes | **25/25 identical** |
| integrated native with `CWS_CHECK_SNAPSHOT=1` vs HEAD, 25 episodes | **25/25 identical**, no assertion |
| 6-worker pool, integrated vs HEAD: 11 `JOBS` + 60 `sample_job` jobs | **71/71 identical** (7,006 steps; all 11 characters; crowns 0-7; 20 quest runs over 13 quests; targets Blue, Cash, Cards, Void, Chess, Rainbow) |

**Speed, single process** (`native_e2e.py wall` over the same 25 episodes, 2,537 steps). The
arms were interleaved (new, HEAD, new, HEAD) on an idle machine; times are best of 2.

| episodes | steps | HEAD | integrated | x |
|---|---|---|---|---|
| Nat-H4 crown runs, RAM pin (8) | 827 | 18.3 steps/s | **70.2** | 3.84x |
| Nat-H4 quest runs (6) | 568 | 45.4 | **76.6** | 1.69x |
| the 11 `JOBS` | 1,142 | 36.6 | **63.0** | 1.72x |
| all 25 | 2,537 | 28.5 (89.0 s) | **67.9** (37.4 s) | **2.38x** |

The two runs per arm agreed within 0.5%. Per Nat-H4 crown (HEAD -> integrated): 0: 6.27 ->
1.88 s, 1: 10.18 -> 2.57 s, 2: 6.37 -> 1.34 s, 3: 9.32 -> 2.16 s, 4: 4.19 -> 1.15 s,
5: 4.54 -> 1.33 s, 6: 3.65 -> 1.01 s, 7: 0.74 -> 0.34 s. The other characters gained
1.36-1.79x, from the cheaper state copies alone.

**Speed, 6-worker pool** (same setup as 4b: `spawn_pool(6, init_worker)`, 60 `sample_job` jobs,
5,637 steps, 8 Nat-H4 jobs). Three interleaved pairs:

| | HEAD | integrated |
|---|---|---|
| wall, runs 1/2/3 | 152.5 / 152.2 / 151.9 s (37.0 steps/s) | 118.2 / 118.1 / 117.9 s (**47.7 steps/s**, 1.29x) |
| summed episode time | 328.8 s | 220.4 s (**1.49x**) |
| summed, without the tail episode | 190.1 s | 109.9 s (**1.73x**) |

The wall time is set by one episode: job 33, Nat-H4 crown 0 with target Chess. It takes 138 s
on HEAD and 110 s integrated, so the other 59 episodes finish long before it does. That episode
runs 48 DLC searches (`dlc_search`, Python by design). In its cProfile, nearly all of the time
is `DlcSearch.run`:

* 478k multi-word `_score_ref` calls (`kwargs:groups,words`), 104 s profiled;
* `upper_lower` validation, 53 s;
* 126.7M `ETile.moon_key` property calls, 30 s. `moon_key` is new in 3395cff and is
  recomputed on every call; caching it per tile is an exact speedup for this tail.

Both arms have this tail, and it is not caused by the integrated changes. The section 4b and
section 8 pool numbers (77-186 steps/s) used fb5dabc, whose sampled jobs did not produce this
tail, so they are not comparable with this table.

**Time split** (`split.py` perf_counter timers, the 11 `JOBS`, 1,142 steps):

| | HEAD: 31.6 s (36.2 steps/s) | integrated: 18.3 s (62.6 steps/s) |
|---|---|---|
| `CandidateBuilder.build` in total | 28.6 s (90%) | 15.0 s (82%) |
| search (`exact_find_best_words`) | 13.3 s (42%) | 10.2 s (56%) |
| afterstates (`_after`) | 8.2 s (26%), 11,796 | 4.0 s (22%), 11,796 |
| move afterstates | 6.7 s (21%), 22,686 | 0.65 s (3.5%), 22,686 |
| `pickle.loads` / `pickle.dumps` | 6.3 s / 4.0 s, 35,294 each | 1.8 s / 0.38 s, 16,992 / 2,956 |
| cyclic GC | 2.4 s (7.4%) | 0.49 s (2.7%) |
| `Encounter.score_preview` | 2.1 s (6.7%) | 0.56 s (3.1%) |
| torch (`Actor.choose`) | 1.2 s | 1.2 s |
| arrange (`best_arrangement`) | 0.94 s | 0.79 s |

Search is again the largest cost (56%). State copies (pickle plus GC) fell from 40% to 15%
of episode time.
