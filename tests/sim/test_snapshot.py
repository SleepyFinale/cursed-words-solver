"""``agent.snapshot`` / ``restore`` (pickle once, restore many) and the action builder's
afterstates built from them: the same states, candidates and features as a fresh ``clone`` per
afterstate (the reference ``_ref_builder`` below is the builder before snapshots)."""

from __future__ import annotations

import random

import numpy as np
import pytest

from cursed_words_solver.sim.game import agent
from cursed_words_solver.sim.game.agent import apply, clone, determinize, legal_actions, restore, snapshot

from .test_clone_parity import _same, _shared, states  # noqa: F401  (module fixture)


def _same_restored(ref, new, shared, source) -> None:
    """``_same(ref, new)`` for a restored copy ``new`` (a game, or a (result, game) pair) of
    ``source``: its event log starts with ``source``'s own ``Event`` objects (restore shares
    them; the log is append-only and events are never changed), so the logs are compared on
    their own and the rest without them (an event's word list is not the copied history's)."""
    ga, gb = (ref, new) if not isinstance(ref, tuple) else (ref[1], new[1])
    assert all(x is y for x, y in zip(gb.events, source.events)) and len(gb.events) >= len(source.events)
    assert gb.events is not source.events
    _same(list(ga.events), list(gb.events), set())
    ea, eb = ga.events, gb.events
    ga.events = gb.events = None
    try:
        _same(ref, new, shared)
    finally:
        ga.events, gb.events = ea, eb


def test_restore_matches_clone(states):  # noqa: F811
    for g, _ in states:
        for light in (False, True):
            snap = snapshot(g, light=light)
            shared = set(_shared(g, light))
            a, b = restore(snap), restore(snap)
            _same_restored(agent._pickle_clone(g, light), a, shared, g)   # what clone(g, light) gives
            _same_restored(agent._deepcopy_clone(g, light), b, shared, g)
            assert a is not b and a.player is not b.player and a.rng is not b.rng
            if light:
                assert a.player.run.stats is g.player.run.stats


def test_restored_afterstates_match_fresh_clones(states):  # noqa: F811
    """determinize(clone) once, snapshot it, restore it per action (the builder's afterstates)
    == a fresh determinize(clone) per action: same results, states and next draws."""
    for n, (g, chosen) in enumerate(states):
        acts = legal_actions(g)
        if chosen is not None and chosen not in acts:
            acts.insert(0, chosen)
        rnd = random.Random(n)
        acts = acts[:2] + rnd.sample(acts[2:], min(3, len(acts) - 2)) if len(acts) > 5 else acts
        for light in ([False, True] if g.phase in ("shop", "boss_draft", "pin_reward") else [False]):
            key = f"snap|{n}"
            g0 = determinize(clone(g, light=light), key)
            snap = snapshot(g0, light=light)
            for a in acts:
                ref = determinize(clone(g, light=light), key)
                new = restore(snap)
                ra, rb = apply(ref, a), apply(new, a)
                assert repr(ra) == repr(rb)
                _same_restored((ra, ref), (rb, new), set(_shared(g, light)), g0)
                assert ref.rng.range(0, 10**9) == new.rng.range(0, 10**9)


# ---------------------------------------------------------------- the action builder


def _ref_builder(cands):
    """The candidate builder with a fresh clone per afterstate (as before snapshots)."""
    from cursed_words_solver.rl import actions as AC

    class Ref(AC.CandidateBuilder):
        def _after_game(self, game, light, key):
            return determinize(clone(game, light=light), key)

        def move_after(self, game, c, base):
            mode = self.lim.move_afterstates
            if not self.lim.afterstates or mode == "none":
                return
            p = game.player
            if mode == "hands" and not AC.has_hands(p):
                return
            try:
                g = clone(game, light=True)
                if apply(g, c.action) is False:
                    return
            except Exception:
                return
            col, f = self.col, c.feat
            d = AC.summary(g) - base
            f[col["mv_d_levels"]] = d[1]
            f[col["mv_d_counters"]] = d[2]
            f[col["mv_d_sell_value"]] = AC._slg(d[5])
            f[col["mv_d_valid"]] = 1.0
            b, a = AC.hb_favourites(p), AC.hb_favourites(g.player)
            f[col["mv_fav_sticker_change"]] = float(b[1] != a[1] or (b[0] is None) != (a[0] is None)
                                                    or (b[0] is not None and b[0].game_class != a[0].game_class))
            f[col["mv_fav_stamp_change"]] = float(b[3] != a[3] or (b[2] is None) != (a[2] is None)
                                                  or (b[2] is not None and b[2].game_class != a[2].game_class))
            lock = lambda it: float(it is not None and bool(it.costs_money_to_sell))   # noqa: E731
            f[col["mv_fav_padlock"]] = lock(a[0]) + lock(a[2]) - lock(b[0]) - lock(b[2])
            f[col["mv_fav_level"]] = (AC._fav_level(a[2]) - AC._fav_level(b[2])) / 5.0

    return Ref(cands)


def _cands_key(cs):
    return [(c.action.kind, repr(c.action.args), c.action.label, c.atype, c.ref1, c.ref2, c.feat.tobytes()) for c in cs]


@pytest.mark.parametrize("run", [("SockHead", 2, 11), ("NathaServo", 1, 12), ("Spike", 0, 13, "Masochist")])
def test_builder_snapshots_match_fresh_clones(run, monkeypatch):
    """Every decision of a run (random candidate picks, so sells / moves / buys happen): the
    builder's candidates and features equal the reference's, under the snapshot checks."""
    from cursed_words_solver.rl import actions as AC
    from cursed_words_solver.rl.actions import CandidateBuilder
    from cursed_words_solver.sim.game.agent import Candidates
    from cursed_words_solver.sim.game.run import Game, RunConfig

    monkeypatch.setattr(agent, "CHECK_SNAPSHOT", True)
    monkeypatch.setattr(AC, "CHECK_SNAPSHOT", True)
    try:
        cands = Candidates(effort=0.01, cheap_floor=True)
        ch, cr, sd, *q = run
        g = Game(RunConfig(character=ch, ascension=cr, seed=sd, challenge=q[0] if q else None, keyed_rng=True))
    except FileNotFoundError as exc:
        pytest.skip(f"word list not installed: {exc}")
    new_b, ref_b = CandidateBuilder(cands), _ref_builder(cands)
    rng = random.Random(sd)
    kinds = set()
    for step in range(45):
        if g.phase == "done":
            break
        key = f"after|{step}"
        # each on its own copy: light afterstates share run.stats with the state they list
        a, b = clone(g), clone(g)
        cn = new_b.build(a, key=key)
        cr_ = ref_b.build(b, key=key)
        assert _cands_key(cn) == _cands_key(cr_), (step, g.phase)
        assert cn, g.phase
        kinds |= {c.action.kind for c in cn if c.feat.any()}
        c = cn[rng.randrange(len(cn))]
        apply(g, c.action)
    assert {"move", "sell"} <= kinds or g.phase == "done", kinds


def test_builder_drops_snapshots_and_restores_gc(states):  # noqa: F811
    import gc

    from cursed_words_solver.rl.actions import CandidateBuilder

    class _NoWords:
        wordlist = None

        def words(self, game, top_n=5):
            return []

    b = CandidateBuilder(_NoWords())
    g = next(g for g, _ in states if g.phase == "shop" and any(g.player.stickers))
    assert gc.isenabled()
    cs = b.build(g)
    assert cs and gc.isenabled() and b._snaps == {} and b._snap_game is None
    gc.disable()
    try:
        b.build(g)
        assert not gc.isenabled()
    finally:
        gc.enable()
    assert any(c.feat.any() for c in cs if c.action.kind in ("buy", "sell"))
    np.testing.assert_array_equal(
        np.stack([c.feat for c in cs]), np.stack([c.feat for c in b.build(clone(g))]))


def test_snapshot_falls_back_like_clone(states, monkeypatch):  # noqa: F811
    """Unpicklable state or ``CWS_DEEPCOPY_CLONE=1``: restore is the deepcopy reference, as clone."""
    g = next(g for g, _ in states if g.phase == "encounter")

    def boom(*_):
        raise TypeError("unpicklable")

    for light in (False, True):
        shared = set(_shared(g, light))
        monkeypatch.setenv("CWS_DEEPCOPY_CLONE", "1")
        snap = snapshot(g, light=light)
        monkeypatch.delenv("CWS_DEEPCOPY_CLONE")
        assert snap.data is None
        _same(agent._deepcopy_clone(g, light), restore(snap), shared)
        words = g.words
        with monkeypatch.context() as m:
            m.setattr(agent.pickle, "dumps", boom)
            snap = snapshot(g, light=light)
        assert snap.data is None and g.words is words   # the failed dump left g intact
        _same(agent._deepcopy_clone(g, light), restore(snap), shared)


def test_copies_rebuild_the_game_rng_from_its_state(states):  # noqa: F811
    """``clone`` / ``restore`` rebuild the game RNG's ``random.Random`` from its state (not
    pickled): same class, state, attributes and draws as a plain pickle copy; the shop and
    encounter still share it; the source keeps its own; restore gives each copy a new list
    of the source's events."""
    import pickle

    for g, _ in states:
        g = determinize(clone(g), "rng")   # one KeyedRng shared by game, shop and encounter
        g.rng.range(0, 7)
        g.rng._r.gauss(0, 1)   # gauss_next set
        src = g.rng._r
        for new in (clone(g), clone(g, light=True), restore(snapshot(g)), restore(snapshot(g, light=True))):
            ref = pickle.loads(pickle.dumps(g.rng, pickle.HIGHEST_PROTOCOL))
            r = new.rng._r
            assert type(r) is random.Random and r is not src and g.rng._r is src
            assert vars(r) == vars(ref._r) and r.getstate() == src.getstate()
            for other in (new.shop, new.encounter):
                assert other is None or other.rng is new.rng
            assert [new.rng.range(0, 10**9) for _ in range(5)] == [ref.range(0, 10**9) for _ in range(5)]
            assert new.events == g.events and new.events is not g.events


def _submits(g, cands):
    return [a for a in legal_actions(g, cands) if a.kind == "submit" and len(a.args) == 2]


def test_preview_memo_afterstates_match_fresh_clones(states):  # noqa: F811
    """Straight submits restored from one snapshot share the engine plan of that state
    (``Encounter._preview_memo``): same results, states and next draws as a fresh clone per
    submit, also when a Glitch tile on some paths makes those score on their own plan."""
    from cursed_words_solver.sim.game import core as C
    from cursed_words_solver.sim.game.agent import Candidates

    try:
        cands = Candidates(effort=0.01, cheap_floor=True)
    except FileNotFoundError as exc:
        pytest.skip(f"word list not installed: {exc}")
    used = glitched = 0
    for n, (g, _) in enumerate(states):
        if g.phase != "encounter" or g.encounter.michael_draft is not None or g.encounter.finale:
            continue
        for glitch in (False, True):
            src = clone(g)
            acts = _submits(src, cands)
            if not acts:
                continue
            if glitch:   # a Glitch tile on the best word's path: that submit settles it
                x, y = acts[0].args[0][0]
                src.encounter.grid.at(x, y).tile_type = C.GLITCH
            key = f"memo|{n}|{glitch}"
            snap = snapshot(determinize(clone(src), key))
            memo: dict = {}
            for a in acts:
                ref = determinize(clone(src), key)
                new = restore(snap)
                enc = new.encounter
                enc._preview_memo = memo
                ra, rb = apply(ref, a), apply(new, a)
                assert "_preview_memo" not in vars(enc)
                assert repr(ra) == repr(rb)
                _same_restored((ra, ref), (rb, new), set(_shared(src, False)), snap.source)
                assert ref.rng.range(0, 10**9) == new.rng.range(0, 10**9)
            used += "plan" in memo
            glitched += glitch
    assert used and glitched
