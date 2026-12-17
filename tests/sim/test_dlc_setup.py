"""DLC run setup: archetype exclusion, Build-a-Quest, the new quests and characters, and the
append-only obs v5 vocabularies."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from cursed_words_solver.sim.game import archetypes as A
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import features as F
from cursed_words_solver.sim.game.challenges import (BASE_QUESTS, DLC_QUESTS, QUESTS, active_challenges,
                                                     check_combination, incompatible_challenges, make_challenge,
                                                     starting_tiles)
from cursed_words_solver.sim.game.core import Rng
from cursed_words_solver.sim.game.run import DEFAULT_UNLOCKED, Game, RunConfig

ROOT = Path(__file__).resolve().parents[2]


class Picks:
    """Scripted ``Random.Range``: (pool size, pick) per draw, so the pool sizes are checked too."""

    def __init__(self, *picks):
        self.picks = list(picks)

    def range(self, lo, hi):
        n, k = self.picks.pop(0)
        assert (lo, hi) == (0, n)
        return k


def _run(*quests, dlc_disabled=False):
    return SimpleNamespace(active_challenges=[make_challenge(q) for q in quests], challenge=None,
                           dlc_disabled=dlc_disabled)


# ------------------------------------------------------------------- archetype exclusion
#
# Hand traces of RunProgress.GetArchetypeExcludedItemTypes. Unlocked order: Numbers Chess Cards
# Cursed Rainbow | Dice Wires Dominoes Lowercase Zodiac Hypercurse Brackets; the "at most two
# out" pool: Numbers Chess Dice Zodiac.


def test_trace_dice_bring_dominoes():
    # Meg 2: Brackets, Cursed, Rainbow. Pool of 4 -> [0] Numbers, of 3 -> [1] Dice. Left: Chess
    # Cards Wires Dominoes Lowercase Zodiac Hypercurse -> [2] Wires (6 in). Last slot: Dice is in
    # and Dominoes is not, so Dominoes joins without a draw.
    run, rng = _run(), Picks((4, 0), (3, 1), (7, 2))
    A.choose(run, "Spike2", rng)
    assert run.excluded_archetypes == ["Chess", "Cards", "Lowercase", "Zodiac", "Hypercurse"] and not rng.picks
    assert "SpiderWeb" in run.archetype_excluded_types and "Taco" not in run.archetype_excluded_types
    assert set(A.included(run)) == {"Brackets", "Cursed", "Rainbow", "Numbers", "Dice", "Wires", "Dominoes"}


def test_trace_dominoes_bring_dice():
    # Rodman: Rainbow, Cursed. Pool [1] Chess, [0] Numbers. Left: Cards Dice Wires Dominoes
    # Lowercase Zodiac Hypercurse Brackets -> [3] Dominoes, then [0] Cards; Dice fills the last slot.
    run, rng = _run(), Picks((4, 1), (3, 0), (8, 3), (7, 0))
    A.choose(run, "WetDennis", rng)
    assert run.excluded_archetypes == ["Wires", "Lowercase", "Zodiac", "Hypercurse", "Brackets"] and not rng.picks


def test_trace_neither_dice_nor_dominoes():
    # Sandy 2 has no archetype: Cursed, Rainbow. Pool [0] Numbers, [2] Zodiac. Left: Chess Cards
    # Dice Wires Dominoes Lowercase Hypercurse Brackets -> [7] Brackets, [6] Hypercurse, then a
    # plain last draw of 6 -> [5] Lowercase.
    run, rng = _run(), Picks((4, 0), (3, 2), (8, 7), (7, 6), (6, 5))
    A.choose(run, "SandySaguaro2", rng)
    assert run.excluded_archetypes == ["Chess", "Cards", "Dice", "Wires", "Dominoes"] and not rng.picks


def test_trace_duplicate_tag_loses_a_slot():
    # Hayley + Advent Calendar: Numbers counts twice (the game adds it again), so 6 distinct
    # archetypes are in. Pool left Chess Dice Zodiac -> one draw, [0] Chess; then 5 in already.
    run = _run("Sudoku")
    rng = Picks((3, 0), (8, 0), (7, 1))   # left: Cards Dice Wires Dominoes Lowercase Zodiac Hypercurse Brackets
    A.choose(run, "HayleyBayles", rng)
    assert not rng.picks and len(A.included(run)) == 6
    assert set(A.included(run)) == {"Numbers", "Cursed", "Rainbow", "Chess", "Cards", "Wires"}


def test_exclusion_invariants():
    forced = A._bulk()["characters_by_exclusion_tag"]
    seen = set()
    for ch in sorted(DEFAULT_UNLOCKED):
        for seed in range(40):
            run = _run()
            A.choose(run, ch, Rng(seed))
            inc = set(A.included(run))
            assert len(inc) == 7 and len(run.excluded_archetypes) == 5
            assert {"Cursed", "Rainbow"} <= inc and forced.get(ch, "Cursed") in inc
            assert len({"Chess", "Dice", "Numbers", "Zodiac"} - inc) <= 2
            by_tag = {c for t in run.excluded_archetypes for c in A.items_by_archetype()[t]}
            extra = A.colour_cash_banned() if ch == "PrismaticBean2" else set()
            assert run.archetype_excluded_types == by_tag | extra
            seen |= set(run.excluded_archetypes)
    assert seen == set(A.ARCHETYPES) - {"Cursed", "Rainbow"}


def test_exclusion_off_and_few_unlocks():
    run = _run()
    A.choose(run, "PrismaticBean2", Picks(), exclude=False)   # only the colour-cash bans
    assert run.excluded_archetypes == [] and run.archetype_excluded_types == A.colour_cash_banned()
    A.include_all(run)   # Mouse Trap sold
    assert not run.archetype_excluded_types
    A.choose(run, "WetDennis", Picks(), unlocks=("NumbersUnlock", "ChessUnlock", "NegativeNumbersUnlock"))
    assert run.excluded_archetypes == []
    run = _run(dlc_disabled=True)
    A.choose(run, "WetDennis", Picks())
    assert run.excluded_archetypes == [] and A.included(run) == A.BASE_ARCHETYPES


def test_restrict_glyphs_and_item_available():
    run = SimpleNamespace(excluded_archetypes=["Numbers", "Dice", "Hypercurse"],
                          archetype_excluded_types={"CricketBat"}, dlc_disabled=False)
    pool = [C.G_LETTER, C.G_NUMBER, C.G_FRACTION, "dice", "domino", "hyper_curse", C.G_CHESS]
    assert A.restrict_glyphs(run, pool) == [C.G_LETTER, "domino", "hyper_curse", C.G_CHESS]   # no rule for Hypercurse
    assert pool[1] == C.G_NUMBER   # the pool itself is untouched
    assert not A.item_available(run, "CricketBat") and A.item_available(run, "BulletTrain")
    run.dlc_disabled = True
    assert not A.item_available(run, "BulletTrain") and A.item_available(run, "Fan")


# ------------------------------------------------------------------------- Build-a-Quest


def test_incompatible_quests():
    out = incompatible_challenges(["Sudoku"])
    assert {"Sudoku", "SupplyAndDemand", "CursedClubhouseChallenge", "Lexographer"} <= out and "TwoWrongs" not in out
    lax = incompatible_challenges(["Sudoku"], chaotic=True)
    assert "SupplyAndDemand" not in lax and "Lexographer" in lax
    sandy = incompatible_challenges(["DLCSandyUnlock"])
    assert {"DLCMegUnlock", "DLCHumanBoyUnlock", "DLCBeansUnlock"} <= sandy   # another forced character
    for a, b in (("Chromaphilia", "Chromaphobia"), ("Sudoku", "Embargo")):
        assert (b in incompatible_challenges([a])) == (a in incompatible_challenges([b]))


def test_check_combination():
    check_combination(["Sudoku", "TwoWrongs"])
    with pytest.raises(ValueError, match="Advent Calendar"):
        check_combination(["SupplyAndDemand", "Sudoku"])
    check_combination(["SupplyAndDemand", "Sudoku"], chaotic=True)
    with pytest.raises(ValueError, match="without the DLC"):
        check_combination(["DLCMegUnlock"], dlc_disabled=True)
    with pytest.raises(ValueError):
        Game(RunConfig(challenges=("Chromaphilia", "Chromaphobia")))


def test_combined_starting_tiles():
    def tiles(*names):
        return starting_tiles([make_challenge(q) for q in names], Rng(1))

    assert [t.number for t in tiles("Sudoku")] == [1, 2, 3, 4, 5]
    assert len({t.suit for t in tiles("Sudoku", "TheBonesRound")}) == 1
    assert {t.tile_type for t in tiles("Sudoku", "TwoWrongs")} == {C.VOID}
    assert tiles("TwoWrongs") == []
    seen = {starting_tiles([make_challenge("Sudoku"), make_challenge("Chromaphilia")], Rng(s))[0].tile_type
            for s in range(20)}
    assert seen == {C.RED, C.BLUE}


def test_several_quests_in_one_run():
    g = Game(RunConfig(character="NinaNix", challenges=("Advent Calendar", "DLCSandyUnlock"), ascension=5, seed=4))
    run, p = g.player.run, g.player
    assert [c.game_class for c in active_challenges(run)] == ["Sudoku", "DLCSandyUnlock"]
    assert p.character == "SandySaguaro" and run.ascension == 0   # forced character; quests play at crown 0
    assert sum(t is not None for t in p.consumables) >= 5
    owned = [i for i in (*p.stickers, *p.stamps) if i is not None]
    assert {"EfficientRecycler", "Eraser", "NewEruptingVolcano"} <= {i.game_class for i in owned}
    assert RunConfig(challenge="Sudoku+DLCSandyUnlock").quests() == ("Sudoku", "DLCSandyUnlock")
    assert RunConfig(challenge="Sudoku").quests() == ("Sudoku",) and RunConfig().quests() == ()


@pytest.mark.parametrize("quest", DLC_QUESTS)
def test_dlc_quests_start(quest):
    g = Game(RunConfig(character="Octacles", challenge=quest, seed=2))
    assert g.phase == "encounter" and g.player.character == (QUESTS[quest]["character"] or "Octacles")
    if quest == "DLCBeansUnlock":
        assert g.player.pin.relevant_colours and set(g.player.pin.relevant_colours) == {C.GLITCH}


def test_containment_protocol_bans_length_boss():
    # DLCHumanBoyUnlock bans it at floor indexes 1-4 (counted from 0): the first floor may have it
    for seed in range(40):
        drafts = Game(RunConfig(challenge="DLCHumanBoyUnlock", seed=seed)).player.run.boss_drafts
        assert all(b.game_class != "MaxWordLength" for d in drafts[1:5] for b in d.options)


def test_dlc_characters_start():
    assert len(DEFAULT_UNLOCKED) == 22
    for ch in sorted(c for c in DEFAULT_UNLOCKED if c.endswith("2")):
        g = Game(RunConfig(character=ch, ascension=7, seed=1))
        assert g.phase == "encounter" and g.player.character == ch
        assert len(g.player.run.excluded_archetypes) == 5


def test_dlc_disabled():
    g = Game(RunConfig(character="WetDennis", dlc_disabled=True, seed=3))
    assert g.player.run.excluded_archetypes == [] and not g.player.run.archetype_excluded_types
    with pytest.raises(ValueError):
        Game(RunConfig(character="Rodman 2", dlc_disabled=True))
    for q in BASE_QUESTS:
        Game(RunConfig(challenge=q, dlc_disabled=True, seed=1))


def test_exclude_archetypes_switch_and_determinism():
    def ex(**kw):
        return Game(RunConfig(character="NinaNix", seed=11, **kw)).player.run.excluded_archetypes

    assert ex() == ex() and len(ex()) == 5
    assert ex(exclude_archetypes=False) == []


# -------------------------------------------------------------------------- RL obs v5

# sha256 (first 16 hex) of the v4 columns / class ids as the pre-DLC code computed them
V4 = {"token": (212, "acfb33ffd3625dcd"), "global": (256, "9fafa3f032f8a2f8"), "action": (54, "beb42ce01aa0bdbb"),
      "classes": (321, "8e0600598fcbf5f1"), "features": (2088, "734bc46bf42d7a87")}


def test_v4_layout_is_a_frozen_prefix():
    from cursed_words_solver.rl import actions, obs

    now = {"token": obs.token_columns(), "global": obs.global_columns(), "action": actions.action_columns(),
           "classes": obs.class_vocab(), "features": F.feature_names()}
    for kind, (n, sha) in V4.items():
        v4 = F.layout(kind, [], version=4)
        assert len(v4) == n and hashlib.sha256("\n".join(v4).encode()).hexdigest()[:16] == sha, kind
        cols = list(now[kind])
        assert cols[:n] == v4 and len(cols) > n and len(set(cols)) == len(cols), kind
    assert obs.OBS_VERSION == 5
    assert (obs.LEGACY_GLOBAL[-1], obs.LEGACY_TOKEN[-1], actions.LEGACY_ACTION[-1], obs.LEGACY_CLASSES[-1]) == (
        V4["global"][0], V4["token"][0], V4["action"][0], V4["classes"][0])


def test_vocab_file_is_up_to_date():
    spec = importlib.util.spec_from_file_location("update_rl_vocab", ROOT / "scripts" / "update_rl_vocab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.current()["names"] == F.frozen_vocab()["names"]
    assert mod.current()["layouts"] == F.frozen_vocab()["layouts"], "run scripts/update_rl_vocab.py"


def test_obs_v5_run_columns():
    from cursed_words_solver.rl import obs as O

    g = Game(RunConfig(character="Spike2", challenges=("Sudoku", "DecisionParalysis"), seed=5))
    col, x = O.global_columns(), O.observe(g, probe=False).glob
    assert x[col["n_active_quests"]] > 0 and x[col["dlc_char"]] == 1.0
    assert x[col["quest:Sudoku"]] == x[col["quest:DecisionParalysis"]] == 1.0 and x[col["char:Spike2"]] == 1.0
    on = {n.split(":")[1] for n, i in col.items() if n.startswith("archetype_included:") and x[i]}
    assert on == set(A.included(g.player.run))
    assert F.encode(g)[F._index()["n_quests"]] == 2


def test_obs_v5_tile_columns():
    from cursed_words_solver.rl import obs as O

    g = Game(RunConfig(seed=5))
    a, b, c, d = rack = [C.Tile() for _ in range(4)]
    g.player.consumables[:4] = rack
    a.glyph, a.letter = "dice", "⚄"
    b.glyph, b.letter = "domino", chr(0x1F031 + 2 * 7 + 5)   # 2|5
    c.glyph, c.letter = "wire", "║"
    d.lowercase = True
    o, col = O.observe(g, probe=False), O.token_columns()
    f = o.tok_feat[[i for i, t in enumerate(o.tok_type) if int(t) == O.TOK_RACK]]
    assert f[0, col["dice_pips"]] == pytest.approx(5 / 6)
    assert f[1, [col["domino_low"], col["domino_high"]]] == pytest.approx([2 / 6, 5 / 6])
    assert f[2, col["wire:I"]] == 1.0 and f[3, col["lowercase"]] == 1.0


def test_v4_checkpoint_and_rows_still_load():
    torch = pytest.importorskip("torch")
    from cursed_words_solver.rl import obs as O
    from cursed_words_solver.rl.env import pack
    from cursed_words_solver.rl.env import CWEnv
    from cursed_words_solver.rl.model import ModelConfig, Policy, collate, default_config, pad_state, upgrade_config

    class _NoWords:
        wordlist = None

        def words(self, game, top_n=5):
            return []

    cur = default_config()
    old = ModelConfig(**{**cur.__dict__, "n_global": 256, "n_tok_feat": 212, "n_act_feat": 54, "n_classes": 321})
    assert upgrade_config(old) == cur
    torch.manual_seed(0)
    m = Policy(cur).eval()
    # a v4 state = the current one cut to the v4 widths (every v4 column is a prefix)
    cut = {"glob_in.0.weight": 256, "tok_in.weight": 212}
    state = {k: v[:, : cut[k]] if k in cut else v[:321] if k == "cls_emb.weight" else v
             for k, v in m.state_dict().items()}
    m.load_state_dict(pad_state(state, cur))
    assert not m.cls_emb.weight[321:].any()
    pk = pack(CWEnv(_NoWords()).reset(character="WetDennis", crown=1, seed=4))
    v4 = {**pk, "glob": pk["glob"][:256], "tok_feat": pk["tok_feat"][:, :212]}
    with torch.no_grad():
        assert torch.allclose(m(collate([pk]))["logits"], m(collate([v4]))["logits"], atol=1e-5)
    assert np.asarray(pk["tok_feat"]).shape[1] == O.n_token_features()


# ------------------------------------------------------------------------ build plans


def test_dlc_plans_and_themes():
    from cursed_words_solver.rl import targets as T
    from cursed_words_solver.sim.game.items import catalog_rows
    from cursed_words_solver.sim.game.policy import plan_class

    new = T.PLANS[14:]
    assert new == ("Dice", "Dominoes", "Wires", "Zodiac", "Brackets", "Hypercurse", "Lowercase", "NegativeNumbers",
                   "Forever")
    for p in new:
        got = {plan_class(p, c) for c in catalog_rows()}
        assert {"generator", "fits"} <= got, p
    assert plan_class("Zodiac", "Compass") == "fits" and plan_class("Dice", "SkiBoots") == "generator"
    assert set(T.THEMES) == set(DEFAULT_UNLOCKED)
    tag = A._bulk()["characters_by_exclusion_tag"]
    for ch in DEFAULT_UNLOCKED:
        if ch.endswith("2") and ch in tag:   # the pin's archetype is the first theme
            assert T.PLAN_ARCHETYPES[T.THEMES[ch][0]] == tag[ch], ch
            run = _run()
            A.choose(run, ch, Rng(3))
            assert T.playable(T.THEMES[ch][0], run)
    run = SimpleNamespace(excluded_archetypes=["Dice"], dlc_disabled=False)
    assert not T.playable("Red+Dice", run) and T.playable("Red", run) and T.playable("", run)


def test_excluded_types_survive_clones_unchanged():
    import copy
    import pickle

    g = Game(RunConfig(character="PrismaticBean2", seed=4))
    types = g.player.run.archetype_excluded_types
    assert types > A.colour_cash_banned()
    for twin in (copy.deepcopy(types), pickle.loads(pickle.dumps(types))):
        assert twin is types   # immutable and interned: same iteration order in every clone
    A.include_all(g.player.run)
    assert not g.player.run.archetype_excluded_types and types


def test_default_unlocks_are_shared_by_clones():
    import copy
    import pickle

    cfg = RunConfig()
    for twin in (copy.deepcopy(cfg), pickle.loads(pickle.dumps(cfg))):
        assert twin.unlocked_characters is DEFAULT_UNLOCKED
