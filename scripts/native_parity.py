"""Native scorer (``cws_native``) parity + coverage over recorded ``EnginePlan.score`` calls.

usage:
  python scripts/native_parity.py [PKL ...] [--live] [--bench] [--make-fixture OUT [--n 3000]]

PKL: recordings in either format the hot-path tools write
  * ``(plans, calls)`` with calls ``(plan_idx, path, word, kwargs, score, nondet, ...)`` (hp2/calls.pkl)
  * ``[(plan, path, word, kwargs, score, nondet), ...]`` (hotpath/work.pkl)
Default: ``$CWS_NATIVE_RECORDINGS`` (``;``-separated) when set.

For every call it reports whether the native scorer covered it, and if not why (the plan's
compile reason, e.g. ``unported:Bicycle``, or a per-call status such as ``scattered_vl``),
and compares the native ``(score, nondeterministic)`` (value, int vs float type, flag) with
the recorded result and, with ``--live``, with ``calc._score_fast`` run now. ``--bench``
times native (one call at a time and batched per plan) against ``_score_fast`` on the
natively covered calls, warm (compiled plans cached) and cold (each plan's caches dropped
first, so native pays its per-plan compile). The parity pass runs with the extension's
state check mode on. Exit status 1 on any mismatch.

``--make-fixture OUT`` writes the committed parity sample (``tests/fixtures/native/``):
``--n`` calls, preferring natively covered ones, spread over a bounded number of plans.
"""

from __future__ import annotations

import argparse
import collections
import lzma
import os
import pickle
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cursed_words_solver.engine import calc  # noqa: E402
from cursed_words_solver.engine import native  # noqa: E402


def load(path: str) -> list[tuple]:
    opener = lzma.open if path.endswith(".xz") else open
    with opener(path, "rb") as f:
        obj = pickle.load(f)
    if isinstance(obj, dict) and "calls" in obj:  # fixture format
        plans = obj["plans"]
        return [(plans[c[0]], tuple(c[1]), c[2], c[3], c[4], c[5]) for c in obj["calls"]]
    if isinstance(obj, tuple):
        plans, calls = obj
        return [(plans[c[0]], tuple(c[1]), c[2], c[3], c[4], c[5]) for c in calls]
    return [(p, tuple(path), w, kw, s, nd) for p, path, w, kw, s, nd in obj]


def key(score, nd) -> tuple:
    return (repr(score), type(score).__name__, bool(nd))


def run(rec: list[tuple], live: bool) -> tuple[collections.Counter, list, list[int]]:
    reasons: collections.Counter = collections.Counter()
    bad: list = []
    covered: list[int] = []
    for k, (plan, path, word, kw, score, nd) in enumerate(rec):
        if set(kw) - {"words"}:
            reasons["kwargs:" + ",".join(sorted(kw))] += 1
            continue
        snap = collections.Counter(native.STATS)
        got = native.score_value(plan, list(path), word, kw.get("words"))
        if got is None:
            h = native.handle(plan)
            if not h:
                reasons[h.reason] += 1
            else:
                diff = native.STATS - snap
                reasons["call:" + (next(iter(diff)) if diff else "?")] += 1
            continue
        covered.append(k)
        reasons["native"] += 1
        want = key(score, nd)
        if live:
            f = calc._score_fast(plan, list(path), word, **kw)
            if key(f.score, f.nondeterministic) != want:
                bad.append(("python_vs_recorded", k, path, word, (f.score, f.nondeterministic), (score, nd)))
                want = key(f.score, f.nondeterministic)
        if key(*got) != want:
            bad.append(("native", k, path, word, got, (score, nd)))
    return reasons, bad, covered


def bench(rec: list[tuple], covered: list[int], rounds: int = 3) -> dict:
    calls = [rec[k] for k in covered]
    by_plan: dict[int, tuple] = {}
    for plan, path, word, kw, *_ in calls:
        e = by_plan.setdefault(id(plan), (plan, [], []))
        e[1].append(path)
        e[2].append(word)
    f = calc._score_fast
    sv = native.score_value
    for plan, path, word, kw, *_ in calls:  # warm both caches
        f(plan, list(path), word)
        sv(plan, path, word)

    def t_fast():
        for plan, path, word, kw, *_ in calls:
            f(plan, list(path), word)

    def t_value():
        for plan, path, word, kw, *_ in calls:
            plan.score_fast_value(path, word)

    def t_native():
        for plan, path, word, kw, *_ in calls:
            sv(plan, path, word)

    def t_batch():
        for plan, paths, words in by_plan.values():
            native.score_paths(plan, paths, words if any(words) else None)

    def cold(fn):
        def run():
            for plan, paths, words in by_plan.values():
                plan.invalidate_score_cache()
                fn(plan, paths, words)
        return run

    def c_fast(plan, paths, words):
        for path, word in zip(paths, words):
            f(plan, list(path), word)

    def c_batch(plan, paths, words):
        native.score_paths(plan, paths, words if any(words) else None)

    out = {}
    for name, fn in (("cold: _score_fast", cold(c_fast)), ("cold: native.score_paths incl. compile", cold(c_batch)),
                     ("_score_fast", t_fast), ("native.score_value", t_native),
                     ("EnginePlan.score_fast_value", t_value), ("native.score_paths (batched per plan)", t_batch)):
        best = float("inf")
        for _ in range(rounds):
            t = time.perf_counter()
            fn()
            best = min(best, time.perf_counter() - t)
        out[name] = best / max(1, len(calls)) * 1e6
    return out


def make_fixture(rec: list[tuple], out: str, n: int, seed: int = 1, max_plans: int = 400) -> None:
    rng = random.Random(seed)
    by_plan: dict[int, list[int]] = collections.defaultdict(list)
    for k, (plan, *_rest) in enumerate(rec):
        if not (set(rec[k][3]) - {"words"}):
            by_plan[id(plan)].append(k)
    plans = list(by_plan)
    nat_plans = [p for p in plans if native.handle(rec[by_plan[p][0]][0])]
    other = [p for p in plans if p not in set(nat_plans)]
    rng.shuffle(nat_plans)
    rng.shuffle(other)
    # Half the plans compile natively today (batch 1), the rest exercise later batches.
    chosen = nat_plans[: max_plans // 2] + other[: max_plans - min(len(nat_plans), max_plans // 2)]
    pools = {p: rng.sample(by_plan[p], len(by_plan[p])) for p in chosen}
    picked: list[int] = []
    while len(picked) < n and any(pools.values()):  # round robin over the chosen plans
        for p in chosen:
            if pools[p] and len(picked) < n:
                picked.append(pools[p].pop())
    picked.sort()
    pidx: dict[int, int] = {}
    plist = []
    calls = []
    for k in picked:
        plan, path, word, kw, score, nd = rec[k]
        if id(plan) not in pidx:
            pidx[id(plan)] = len(plist)
            plist.append(plan)
        calls.append((pidx[id(plan)], list(path), word, dict(kw), score, nd))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with lzma.open(out, "wb", preset=9) as f:
        pickle.dump({"plans": plist, "calls": calls}, f, protocol=5)
    print(f"fixture {out}: {len(calls)} calls over {len(plist)} plans, {os.path.getsize(out) / 1e6:.2f} MB")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pkl", nargs="*")
    ap.add_argument("--live", action="store_true", help="also compare against calc._score_fast run now")
    ap.add_argument("--bench", action="store_true")
    ap.add_argument("--make-fixture", metavar="OUT")
    ap.add_argument("--n", type=int, default=3000)
    a = ap.parse_args()
    paths = a.pkl or [p for p in os.environ.get("CWS_NATIVE_RECORDINGS", "").split(";") if p]
    if not paths:
        ap.error("no recordings given (args or CWS_NATIVE_RECORDINGS)")
    if not native.AVAILABLE:
        print("cws_native unavailable (not installed, CWS_NO_NATIVE=1 or CWS_NO_FASTCALC=1)")
        return 2
    print(f"native hook classes registered: {len(native.NATIVE_IDS)}")
    status = 0
    for path in paths:
        t = time.perf_counter()
        rec = load(path)
        print(f"\n== {path}: {len(rec)} calls, {len({id(r[0]) for r in rec})} plans (load {time.perf_counter() - t:.1f}s)")
        if a.make_fixture:
            make_fixture(rec, a.make_fixture, a.n)
            continue
        native.STATS.clear()
        native.set_state_check(True)
        reasons, bad, covered = run(rec, a.live)
        native.set_state_check(False)
        total = len(rec)
        print(f"native coverage: {reasons['native']}/{total} = {reasons['native'] / max(1, total):.2%}")
        print("fallback reasons (first reason per call):")
        for r, c in reasons.most_common():
            if r != "native":
                print(f"  {c:8d} {c / max(1, total):7.2%}  {r}")
        missing: collections.Counter = collections.Counter()
        seen = set()
        for plan, *_ in rec:
            if id(plan) in seen:
                continue
            seen.add(id(plan))
            for it in [plan.character_item, *plan.stickers, *plan.stamps]:
                if it is not None and native.has_python_hook(it.cls) and it.cls not in native.NATIVE_IDS:
                    missing[it.cls] += 1
        print("unported hooked classes (plans holding them):", ", ".join(f"{c}:{n}" for c, n in missing.most_common(25)))
        print(f"mismatches: {len(bad)}")
        for b in bad[:20]:
            print("  ", b)
        if bad:
            status = 1
        if a.bench and covered:
            for name, us in bench(rec, covered).items():
                print(f"  {name:40s} {us:8.2f} us/call  ({len(covered)} covered calls)")
    return status


if __name__ == "__main__":
    sys.exit(main())
