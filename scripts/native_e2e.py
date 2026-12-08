"""End-to-end check of the native scorer and search (``cws_native``) on real PPO episodes.

Plays ``rl.play.play`` with a trained policy (default ``~/.cursed_words_solver/rl/ppo3g2/weights.pt``,
or ``$CWS_E2E_POLICY``), arrange, keyed RNG and shaping 0.15, the training setup.  Results and
how they were measured: native/RESULTS.md.

  python scripts/native_e2e.py check OUT.json --jobs 0-10   # parity on every call, records OUT.calls.pkl
  python scripts/native_e2e.py traj NAT.json --jobs 0-10    # then the same with CWS_NO_NATIVE=1 (PY.json)
  python scripts/native_e2e.py compare NAT.json PY.json     # exit 1 unless every trajectory is identical
  python scripts/native_e2e.py wall OUT.json --jobs 0-10    # per-episode wall time (A/B speed)
  python scripts/native_e2e.py prof OUT.prof --jobs 5       # cProfile one episode

check: every ``EnginePlan.score`` / ``score_fast_value(s)`` call is compared with ``calc._score_fast``
(value, int vs inf type, nondeterministic flag), and every native search with a fresh Python
``ExactSearch`` on a pickled copy of the plan scored in pure Python (identical candidate lists).
The calls are written as ``(plans, calls)`` for ``scripts/native_parity.py``; exit 1 on a mismatch.
traj: per-episode digest (actions, log-probs, rewards, outcome, hash of every observation).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import pickle
import sys
import time

os.environ.setdefault("PYTHONHASHSEED", "0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
POLICY = os.environ.get("CWS_E2E_POLICY") or os.path.join(
    os.path.expanduser("~"), ".cursed_words_solver", "rl", "ppo3g2", "weights.pt")

JOBS = [
    dict(character="SamGambit", crown=0, seed=91000001),
    dict(character="NathaServo", crown=2, seed=91000002),
    dict(character="WetDennis", crown=4, seed=91000003),
    dict(character="PrismaticBean", crown=7, seed=91000004),
    dict(character="NinaNix", crown=1, seed=91000005),
    dict(character="SandySaguaro", crown=5, seed=91000006),
    dict(character="Spike", crown=0, seed=91000007, quest="Masochist"),
    dict(character="BonesTheDog", crown=3, seed=91000008),
    dict(character="Octacles", crown=6, seed=91000009),
    dict(character="HayleyBayles", crown=2, seed=91000010),
    dict(character="SockHead", crown=4, seed=91000011),
]


def job(i: int, record: bool = False) -> dict:
    j = dict(JOBS[i % len(JOBS)])
    if i >= len(JOBS):
        j["seed"] += 1000 * (i // len(JOBS))
    j.update(policy=POLICY, arrange=True, keyed=True, shaping=0.15, record=record)
    return j


def digest(res: dict) -> dict:
    tr = res.get("traj") or {}
    h = hashlib.sha256()
    for pk in tr.get("steps", []):
        for k in sorted(pk):
            h.update(k.encode())
            h.update(pk[k].tobytes())
    out = {k: res.get(k) for k in ("character", "crown", "seed", "quest", "won", "reason", "outcome", "stage",
                                   "steps", "michael", "cursed", "error", "arrange_drags", "arrange_calls")}
    out["chosen"] = list(tr.get("chosen", []))
    out["reward"] = [repr(float(r)) for r in tr.get("reward", [])]
    out["logp"] = [repr(float(r)) for r in tr.get("logp", [])]
    out["obs_sha"] = h.hexdigest()
    return out


# ------------------------------------------------------------------ check / record mode

class Checker:
    def __init__(self) -> None:
        from cursed_words_solver.engine import calc, native, native_search, search, solver
        from cursed_words_solver.engine import packet as P

        self.calc, self.native, self.ns, self.S, self.solver, self.P = calc, native, native_search, search, solver, P
        self.c = collections.Counter()
        self.bad: list = []
        self.plans: list = []
        self.pidx: dict[int, int] = {}
        self.calls: list = []
        self.searches: list = []   # (n_results, native?, secs)
        self.inner = 0
        self.in_ref = False
        orig_fast = calc._score_fast
        orig_val = calc.EnginePlan.score_fast_value
        orig_vals = calc.EnginePlan.score_fast_values
        orig_find = native_search.find
        me = self

        def key(s, nd):
            return (repr(s), type(s).__name__, bool(nd))

        def reason(plan):
            h = native.handle(plan)
            return h.reason if not h else "call"

        def rec(plan, path, word, kw, s, nd):
            k = me.pidx.get(id(plan))
            if k is None:
                k = me.pidx[id(plan)] = len(me.plans)
                me.plans.append(plan)
            me.calls.append((k, list(path), word, kw, s, nd))

        def score(plan, path, word="", **kw):
            res = orig_fast(plan, path, word, **kw)
            if me.inner == 0:
                me.c["plan.score"] += 1
                f = sys._getframe(1)
                me.c[f"caller:{os.path.basename(f.f_code.co_filename)}:{f.f_code.co_name}"] += 1
                kwn = {k: v for k, v in kw.items() if v is not None}
                rec(plan, path, word, kwn, res.score, res.nondeterministic)
                if not (set(kwn) - {"words"}):
                    got = native.score_value(plan, list(path), word, kwn.get("words"))
                    if got is None:
                        me.c["plan.score:fallback:" + reason(plan)] += 1
                    else:
                        me.c["plan.score:native_ok"] += 1
                        if key(*got) != key(res.score, res.nondeterministic):
                            me.bad.append(("plan.score", list(path), word, got, (res.score, res.nondeterministic)))
                else:
                    me.c["plan.score:kwargs"] += 1
            return res

        def val(plan, path, word=""):
            me.inner += 1
            try:
                got = orig_val(plan, path, word)
                ref = orig_fast(plan, list(path), word)
            finally:
                me.inner -= 1
            tag = "ref:" if me.in_ref else ""
            me.c[tag + "score_fast_value"] += 1
            if not me.in_ref:
                rec(plan, path, word, {}, ref.score, ref.nondeterministic)
            nat = native.score_value(plan, list(path), word)
            me.c[tag + ("score_fast_value:native" if nat is not None else "score_fast_value:fallback:" + reason(plan))] += 1
            for g in (got, nat):
                if g is not None and key(*g) != key(ref.score, ref.nondeterministic):
                    me.bad.append(("score_fast_value", list(path), word, g, (ref.score, ref.nondeterministic)))
            return got

        def vals(plan, paths, words=None):
            me.inner += 1
            try:
                got = orig_vals(plan, paths, words)
                refs = [orig_fast(plan, list(p), words[k] if words is not None else "") for k, p in enumerate(paths)]
            finally:
                me.inner -= 1
            tag = "ref:" if me.in_ref else ""
            me.c[tag + "score_fast_values"] += 1
            me.c[tag + "score_fast_values:paths"] += len(paths)
            nats = [native.score_value(plan, list(p), words[k] if words is not None else "") for k, p in enumerate(paths)]
            for k, (g, r, nat) in enumerate(zip(got, refs, nats)):
                w = words[k] if words is not None else ""
                if not me.in_ref:
                    rec(plan, paths[k], w, {}, r.score, r.nondeterministic)
                me.c[tag + ("score_fast_values:native" if nat is not None else "score_fast_values:fallback:" + reason(plan))] += 1
                for gg in (g, nat):
                    if gg is not None and key(*gg) != key(r.score, r.nondeterministic):
                        me.bad.append(("score_fast_values", list(paths[k]), w, gg, (r.score, r.nondeterministic)))
            return got

        def find(search, rank, required_indices=frozenset(), limit=None, **kw):
            snap = pickle.dumps(search.plan, protocol=5)
            t = time.perf_counter()
            me.inner += 1
            try:
                got = orig_find(search, rank, required_indices, limit, **kw)
            finally:
                me.inner -= 1
            dt = time.perf_counter() - t
            me.c["search"] += 1
            if got is None:
                me.c["search:fallback"] += 1
                me.searches.append((None, False, dt))
                return None
            # Python reference: fresh plan + search, pure Python scoring
            plan2 = pickle.loads(snap)
            xs = me.S.ExactSearch(plan2, search.trie)
            xs.min_len, xs.max_len = search.min_len, search.max_len
            for k in ("exhaustive_node_budget", "min_start_node_budget", "subset_path_budget", "max_exact_paths",
                      "beam_fixed_width"):
                assert getattr(xs, k) == getattr(search, k), k
            rf = rank or (lambda s: s)
            me.inner += 1
            me.in_ref = True
            saved = calc._NATIVE_ON
            calc._NATIVE_ON = False
            t = time.perf_counter()
            try:
                ref = me.solver._distinct(xs.run(top_n=0, rank=lambda s: rf(me.P.to_int(s))), required_indices)
            finally:
                calc._NATIVE_ON = saved
                me.in_ref = False
                me.inner -= 1
            dtp = time.perf_counter() - t
            if limit:
                ref = ref[:limit]
            def norm(cs):
                return [(c.path, c.word, repr(c.score), type(c.score).__name__, bool(c.nondeterministic)) for c in cs]

            me.c["search:native"] += 1
            me.c["search:results"] += len(got)
            me.searches.append((len(got), True, dt, dtp))
            if norm(got) != norm(ref):
                me.bad.append(("search", len(got), len(ref), norm(got)[:3], norm(ref)[:3]))
                me.c["search:MISMATCH"] += 1
            return got

        calc._score_fast = score
        calc.EnginePlan.score = score
        calc.EnginePlan.score_fast_value = val
        calc.EnginePlan.score_fast_values = vals
        native_search.find = find
        assert native.enabled()


def compare(pa: str, pb: str) -> int:
    """Two traj runs (native vs CWS_NO_NATIVE=1): 0 when every episode is identical."""
    ra, rb = (json.load(open(p))["rows"] for p in (pa, pb))
    same = 0
    for x, y in zip(ra, rb):
        dx = {k: v for k, v in x.items() if k != "wall"}
        dy = {k: v for k, v in y.items() if k != "wall"}
        diff = [k for k in dx if dx[k] != dy.get(k)]
        same += not diff
        print(x["job"], x["character"], x["steps"], x["outcome"], "IDENTICAL" if not diff else f"DIFF {diff}",
              f"{x['wall']:.2f}s vs {y['wall']:.2f}s")
    print(f"{same}/{len(ra)} identical")
    return 0 if same == len(ra) == len(rb) else 1


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["check", "traj", "wall", "prof", "compare"])
    ap.add_argument("out")
    ap.add_argument("other", nargs="?", help="compare: the second traj file")
    ap.add_argument("--jobs", default="0-10", help="indices into JOBS, e.g. 0-10 or 1,5")
    ap.add_argument("--reps", type=int, default=1)
    a = ap.parse_args()
    if a.mode == "compare":
        sys.exit(compare(a.out, a.other))
    idx: list[int] = []
    for part in a.jobs.split(","):
        lo, _, hi = part.partition("-")
        idx += list(range(int(lo), int(hi or lo) + 1))
    from cursed_words_solver.engine import native, native_search
    from cursed_words_solver.rl import play as PL

    PL.init_worker()
    import torch

    torch.set_num_threads(1)
    info = {"native_available": native.AVAILABLE, "search_available": native_search.AVAILABLE,
            "no_native": os.environ.get("CWS_NO_NATIVE")}
    chk = Checker() if a.mode == "check" else None
    rows = []
    if a.mode == "prof":
        import cProfile

        PL.play(job(idx[0]))  # warm (model load, tries)
        pr = cProfile.Profile()
        t = time.perf_counter()
        pr.enable()
        res = PL.play(job(idx[0]))
        pr.disable()
        pr.dump_stats(a.out)
        print(json.dumps({**info, "secs": time.perf_counter() - t, "steps": res.get("steps"),
                          "error": res.get("error"), "nstats": dict(native.STATS),
                          "sstats": dict(native_search.STATS)}))
        return
    for r in range(a.reps):
        for i in idx:
            t = time.perf_counter()
            res = PL.play(job(i, record=a.mode == "traj"))
            dt = time.perf_counter() - t
            if res.get("error"):
                print("ERROR", i, res["error"], res.get("trace"), file=sys.stderr)
            row = digest(res) if a.mode == "traj" else {k: res.get(k) for k in ("character", "crown", "seed", "steps",
                                                                                   "outcome", "error")}
            row.update(job=i, rep=r, wall=dt)
            rows.append(row)
            print(json.dumps({k: row[k] for k in ("job", "rep", "character", "steps", "outcome", "wall")}), flush=True)
    out = {"info": info, "rows": rows, "nstats": dict(native.STATS), "sstats": dict(native_search.STATS),
           "compile": dict(getattr(native, "COMPILE_STATS", {}))}
    if chk is not None:
        out["check"] = dict(chk.c)
        out["mismatches"] = [repr(b)[:600] for b in chk.bad]
        out["searches"] = chk.searches
        with open(a.out.replace(".json", "") + ".calls.pkl", "wb") as f:
            pickle.dump((chk.plans, chk.calls), f, protocol=5)
        print("CHECK", json.dumps(dict(chk.c)), "mismatches", len(chk.bad))
    with open(a.out, "w") as f:
        json.dump(out, f, indent=1, default=str)
    if chk is not None and chk.bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
