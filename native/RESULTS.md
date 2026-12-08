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
summed episode time). The biggest remaining gap is Nat-H4's Random Access Memory pin, a
container item that is not ported.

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

1. **Containers** (`RandomAccessMemory`, which is Nat-H4's pin, plus Snapshot, Frankenstein and
   IceCube) fall back entirely. They account for 35% of recorded real score calls, 29% of native
   pool episode time, and 9.5% of pre-DLC capture boards. Porting them as flattened part lists
   (scoring_frame.md, section 7) is the largest remaining win.
2. **DLC plans** (`dlc_ref`) and DLC searches stay on Python. 19 of the 20 newest F8 captures are
   DLC boards. The simulator is not DLC-ported yet either.
3. `rl/rules.py:_objective` (arrange) and `sim/game/encounter.py:score_preview` call `plan.score`
   but read only `.score`. Switching them to `plan.score_fast_value` would save about 1 s per 11
   episodes (about 3%). Those files are outside the engine.
4. The native search needs numba only for its table builder (`engine/_jit.py`). Moving those
   pure-numpy builders out of `_jit` would remove that dependency.
