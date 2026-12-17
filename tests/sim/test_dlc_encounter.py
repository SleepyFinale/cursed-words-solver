"""Player / run economy, the encounter and the engine's step side effects of v5.17
(``Player.cs``, ``RunProgress.cs``, ``EncounterController.cs``, ``ScoreCalculation.cs``).

Runs on this batch alone and on the merged simulator: catalog rows and glyph names the other
batches add are filled in only where they are missing."""

from __future__ import annotations

import collections
import json
import lzma
from pathlib import Path

import pytest

from cursed_words_solver.engine.item_data import ITEMS
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import items as items_mod
from cursed_words_solver.sim.game import player as player_mod
from cursed_words_solver.sim.game.agent import clone, restore, snapshot
from cursed_words_solver.sim.game.core import GridData, Rng, Tile
from cursed_words_solver.sim.game.encounter import Encounter, rollercoaster_check, split_words
from cursed_words_solver.sim.game.items import make_item
from cursed_words_solver.sim.game.player import BossModifier, Node, Player
from cursed_words_solver.sim.game.run import Game, RunConfig

PAIRS = Path(__file__).resolve().parents[1] / "fixtures" / "sim" / "dlc_encounter_pairs.json.xz"
MERGED_TILES = hasattr(Tile(), "lowercase")  # B2's Tile fields are in


@pytest.fixture(autouse=True)
def _catalog(monkeypatch):
    rows, chars = items_mod.catalog_rows(), player_mod.character_rows()
    for i in ITEMS.values():
        if i.cls not in rows:
            monkeypatch.setitem(rows, i.cls, {
                "type": i.cls, "ok": True, "name": i.cls, "rarity": i.rarity.capitalize(), "cost": i.cost,
                "components": [{"level": a, "increment": b, "value": c} for a, b, c in i.components],
                "relevant_colours": [c.capitalize() for c in i.colours],
            })
    if "PrismaticBean2" not in chars:
        monkeypatch.setitem(chars, "PrismaticBean2",
                            {"type": "PrismaticBean2", "ok": True, "name": "Beans 2", "pin": "PrismaticCrystal"})
    for g, name in (("dice", "Dice"), ("domino", "Domino")):
        if g not in C.GAME_GLYPH_NAMES:
            monkeypatch.setitem(C.GAME_GLYPH_NAMES, g, name)


class FixedRng(Rng):
    """Scripted ``range`` results, then the lowest; records the bounds asked for."""

    def __init__(self, *values):
        super().__init__(0)
        self.values, self.calls = list(values), []

    def range(self, lo, hi):
        self.calls.append((lo, hi))
        v = self.values.pop(0) if self.values else lo
        assert lo <= v < max(hi, lo + 1), (v, lo, hi)
        return v


def _game(**kw) -> Game:
    return Game(RunConfig(character=kw.pop("character", "WetDennis"), seed=kw.pop("seed", 3), **kw))


def _enc(g: Game, tiles: list[Tile] | None = None, items: tuple = (), target: int = 10**6) -> Encounter:
    """``g``'s encounter on a 5x5 grid of plain e's with ``tiles`` on the bottom row."""
    enc, p = g.encounter, g.player
    for cls in items:
        assert p.add_item(make_item(cls), g.rng, acquire=False)
    grid = []
    for y in range(5):
        for x in range(5):
            t = tiles[x] if y == 0 and tiles and x < len(tiles) else Tile(letter="e")
            t.x, t.y = x, y
            grid.append(t)
    enc.grid = GridData(tiles=grid, width=5, height=5, grid_number=1)
    enc.remaining_target = enc.total_target = target
    return enc


def _word(text: str, *types: str) -> list[Tile]:
    out = [Tile(letter=c) for c in text]
    for t, ty in zip(out, types):
        t.tile_type = ty
    return out


def _die(n: int) -> Tile:
    t = Tile()
    t.glyph, t.letter = "dice", chr(0x2680 + n - 1)
    return t


def _path(n: int) -> list[tuple[int, int]]:
    return [(x, 0) for x in range(n)]


# ---------------------------------------------------------------- wallet


def test_wallet_caps_and_pays_like_player_cs():
    p = Player("PrismaticBean2")
    cap = p.pin.var(1)
    assert p.colour_cash_mode and cap == 5
    p.add_colour_cash([C.RED, C.NORMAL, C.BLUE])
    assert p.colour_cash == [C.RED, C.BLUE]
    p.add_colour_cash([C.GOLD] * 9)
    assert p.colour_cash == [C.RED, C.BLUE] + [C.GOLD] * 3
    # a Normal cost takes the newest colour; a missing colour is simply not taken
    assert p.subtract_colour_cash([C.NORMAL, C.RED, C.PINK]) == [C.GOLD, C.RED]
    assert p.colour_cash == [C.BLUE, C.GOLD, C.GOLD]
    assert p.can_afford_colours([C.BLUE, C.NORMAL, C.GOLD])
    assert not p.can_afford_colours([C.BLUE, C.BLUE])
    assert not p.can_afford_colours([C.NORMAL] * 4)
    # costs are paid in order: the Normal takes the only red
    p.colour_cash = [C.BLUE, C.RED]
    assert not p.can_afford_colours([C.NORMAL, C.RED])
    assert p.can_afford_colours([C.RED, C.NORMAL])
    p.change_money(50)
    assert p.money == 0 and p.run.stats.total_cash_earned == 0


@pytest.mark.parametrize("fox", [False, True])
def test_submitted_colours_fill_the_wallet(fox):
    g = _game(character="PrismaticBean2")
    enc = _enc(g, _word("cat", C.RED, C.NORMAL, C.BLUE))
    g.player.stickers = [None] * 5
    g.player.colour_cash = [C.GOLD]
    if fox:
        b = BossModifier("StealsMoney")
        b.set_floor(1, False)
        enc.bosses = [b]
    res = enc.submit(_path(3), ["cat"])
    # the boss step (Fox takes one colour) comes before the colours of the word
    assert g.player.colour_cash == ([C.RED, C.BLUE] if fox else [C.GOLD, C.RED, C.BLUE])
    assert res.money_after == 0
    assert sum(s.wallet_remove for s in res.steps) == int(fox)


def test_wallet_step_effects_of_both_scorers():
    """The compiled path and the reference emit the same side effects, also with no boss or
    currency step before the wallet step; a plan without Prismatic Crystal emits none."""
    for ch, want in (("PrismaticBean2", [(C.RED, C.BLUE)]), ("WetDennis", [])):
        g = _game(character=ch)
        enc = _enc(g, _word("cat", C.RED, C.NORMAL, C.BLUE))
        plan, idx = enc._plan(), enc._path_index(_path(3))
        for res in (plan.score(idx, "cat"), plan._score_ref(idx, "cat")):
            assert [tuple(s.wallet_add) for s in res.steps if s.wallet_add] == want


def test_clearing_pays_no_money_in_colour_cash_mode():
    g = _game(character="PrismaticBean2")
    enc = _enc(g, _word("cat"), target=1)
    enc.submit(_path(3), ["cat"])
    assert enc.won and g.player.money == 0 and enc.payout == 0


# ---------------------------------------------------------------- run progress


def test_several_quests():
    class Q:
        def __init__(self, cls, banned):
            self.game_class, self.banned_bosses = cls, banned

    p = Player("WetDennis")
    run = p.run
    assert run.active_challenges == [] and run.challenge is None
    a, b = Q("TwoWrongs", {0: ("FewerGrids",)}), Q("Embargo", {0: ("SmallGrid", "BigBoss")})
    run.active_challenges = [a, b]
    assert run.challenge is a and run.challenge_is("Embargo") and run.challenge_is("TwoWrongs")
    assert not run.challenge_is("Sudoku")
    for seed in range(60):
        run.boss_drafts = []
        run.generate_boss_drafts(Rng(seed), p)
        assert not {o.game_class for o in run.boss_drafts[0].options} & {"FewerGrids", "SmallGrid", "BigBoss"}
    run.challenge = None
    assert run.active_challenges == []


def test_target_masks_and_whale_multiply():
    p = Player("WetDennis")
    base = [p.run.encounter_target(s, n, p) for s in range(1, 6) for n in (Node.ENCOUNTER_FIRST, Node.BOSS)]
    whale = make_item("BoonOfTheWhale")
    p.stamps[0] = whale
    assert [p.run.encounter_target(s, n, p) for s in range(1, 6) for n in (Node.ENCOUNTER_FIRST, Node.BOSS)] == \
        [2 * b for b in base]
    p.stamps[0] = None
    mask = make_item("DivingMask")
    mask.components[0][2] = 50
    other = make_item("DivingMask")
    other.components[0][2] = 50
    p.stickers[:2] = [mask, other]
    assert p.run.encounter_target(5, Node.BOSS, p) == round(base[-1] / 4)  # 50% x 50%, not 100% off
    p.stamps[0] = whale
    assert p.run.encounter_target(5, Node.BOSS, p) == round(base[-1] / 2)
    mask.components[0][2] = 100
    assert p.run.encounter_target(5, Node.BOSS, p) == 0  # no "at least 1" any more


def test_ice_cube_item_counts_as_held(monkeypatch):
    p = Player("WetDennis")
    cube, whale = make_item("IceCube"), make_item("BoonOfTheWhale")
    monkeypatch.setattr(type(cube), "nested_items", lambda self: [whale] if self is cube else [])
    p.stamps[0] = cube
    assert p.unpacked_of("BoonOfTheWhale") == [whale]
    assert whale in p.all_items_including_nested() and whale in p.all_items_unpacked_shallow()
    assert p.run.encounter_target(1, Node.ENCOUNTER_FIRST, p) == 24


def test_max_upgrade_count():
    p = Player("WetDennis")
    it = make_item("Peach" if "Peach" in items_mod.catalog_rows() else "Lollipop")
    assert p.max_upgrade_count(it) == 2
    assert p.max_upgrade_count(it, is_hippo_button=True) == 99_999_999
    p.pin = make_item("DepartmentStore")
    assert p.max_upgrade_count(it) == 0
    assert p.max_upgrade_count(make_item("HungryHippo")) == 0
    assert p.max_upgrade_count(it, True) == 99_999_999


def test_empty_tile_slots():
    p = Player("WetDennis")
    p.consumables[0] = Tile(letter="a")
    assert p.empty_tile_slots() == 4
    p.stamps[0] = make_item("Stadium")
    assert p.empty_tile_slots() == 9


def test_piggy_bank_is_kept_on_the_run():
    g = _game()
    g.player.money = 1
    g.player.run.piggy_bank = 4
    assert g.player.run.stage == 1 and g.player.run.node == Node.ENCOUNTER_FIRST
    Encounter(g).start()   # stage 1 no longer empties it unpaid
    assert g.player.money >= 9 and g.player.run.piggy_bank == 0
    g.player.run.piggy_bank = 4
    g.player.run.node = Node.ENCOUNTER_SECOND
    Encounter(g).start()
    assert g.player.run.piggy_bank == 4


# ---------------------------------------------------------------- boons, grids, rerolls


def _started(g: Game, *items: str) -> Encounter:
    for cls in items:
        g.player.add_item(make_item(cls), g.rng, acquire=False)
    enc = Encounter(g)
    enc.start()
    return enc


def test_badger_drops_a_grid_per_copy():
    assert _started(_game()).total_grids == 5
    assert _started(_game(), "BoonOfTheBadger").total_grids == 4
    assert _started(_game(), "BoonOfTheBadger", "Diya").total_grids == 5


@pytest.mark.parametrize("floor_mod, boon, want", [
    (None, False, (5, 5)), (None, True, (3, 3)), (1, False, (4, 4)), (2, False, (4, 3)),
    (1, True, (3, 2)), (2, True, (2, 2)),
])
def test_bat_grid_sizes(floor_mod, boon, want):
    g = _game()
    enc = _started(g, *(["BoonOfTheBat"] if boon else []))
    if floor_mod is not None:
        b = BossModifier("SmallGrid")
        b.floor_mod = floor_mod
        enc.bosses = [b]
    assert enc.grid_dims() == want
    if boon:   # read when the scene starts: selling the boon mid-encounter changes nothing
        g.player.stamps = [None] * 5
        assert enc.grid_dims() == want


@pytest.mark.parametrize("boon, boss_mod, stickers, stamps", [
    (False, None, False, False), (True, None, True, True), (False, 1, True, False), (True, 1, True, True),
    (False, 2, True, True),
])
def test_capybara_order(monkeypatch, boon, boss_mod, stickers, stamps):
    g = _game()
    enc = _enc(g, _word("cat"), items=("BoonOfTheCapybara",) if boon else ())
    if boss_mod:
        b = BossModifier("RandomiseItemOrder")
        b.floor_mod = boss_mod
        enc.bosses = [b]
    calls = []
    monkeypatch.setattr(Player, "randomise_item_order", lambda self, rng, inc: calls.append(inc))
    enc.submit(_path(3), ["cat"])
    assert calls == ([stamps] if stickers else [])


def test_reroll_hooks():
    g = _game()
    enc = _enc(g, [_die(5), _die(2)], items=("YinYang", "Racehorse", "Yoyo"))
    yy, yoyo = g.player.stamps[0], g.player.stamps[1]
    horse = g.player.stickers[0]
    assert (yy.game_class, horse.game_class, yoyo.game_class) == ("YinYang", "Racehorse", "Yoyo")
    dom = Tile()
    dom.glyph, dom.letter = "domino", chr(0x1F031 + 7 * 3 + 4)
    dom.x, dom.y = 4, 4
    enc.grid.tiles[-1] = dom
    horse.fields["RemainingRerolls"] = 1
    g.player.money = 9
    enc.rng = FixedRng(1)
    enc._reroll_hooks()
    assert yy.fields["PreviousPipCount"] == 5 + 2 + 7
    assert horse.fields["AccumulatedValue"] == 7 and horse.fields["RemainingRerolls"] == 0
    assert g.player.money == 9 and enc.rng.calls == [(0, 100)]
    enc.rng = FixedRng(0)
    enc._reroll_hooks()
    assert g.player.money == 0   # the 1% Yo-yo roll
    assert horse.fields["AccumulatedValue"] == 7   # only the first rerolls count


# ---------------------------------------------------------------- submit: groups


def test_two_words_submit_their_groups():
    g = _game()
    enc = _enc(g, _word("catat"), items=("Honeypot",))
    res = enc.submit(_path(5), ["cat", "at"])
    hw = enc.previous_words[-1]
    assert hw.words == ["cat", "at"] and hw.lower_words == [] and hw.all_words() == ["cat", "at"]
    assert hw.groups == [[0, 1, 2], [3, 4]]
    assert res.score > 0
    one = _enc(_game(), _word("cat"))
    one.submit(_path(3), ["cat"])
    assert one.previous_words[-1].groups == []


@pytest.mark.skipif(not MERGED_TILES, reason="needs B2's lowercase tiles")
def test_lowercase_word_is_its_own_group():
    g = _game()
    tiles = _word("cathe")
    for t in tiles[3:]:
        t.lowercase = True
    enc = _enc(g, tiles)
    plan = enc._plan()
    sub = split_words(plan, enc._path_index(_path(5)), ["cat", "he"])
    assert sub is not None and (sub.words, sub.lower_words) == (["cat"], ["he"])
    enc.submit(_path(5), ["cat", "he"])
    hw = enc.previous_words[-1]
    assert (hw.words, hw.lower_words, hw.groups) == (["cat"], ["he"], [[0, 1, 2], [3, 4]])


# ---------------------------------------------------------------- submit: dice, items, forever


def test_dice_are_sampled_on_submit_only():
    seen = collections.Counter()
    for seed in range(40):
        g = _game()
        enc = _enc(g, _word("ca") + [_die(6), _die(4)], items=("Casino",))
        g.player.money = 3
        preview = enc.score_preview(_path(4), ["cats"])
        assert preview.nondeterministic and preview.steps[-1].money == pytest.approx(3 + 2 * 10 / 20)
        assert all(not s.dice_rolls for s in preview.steps)
        enc.rng = g.rng = Rng(seed)
        res = enc.submit(_path(4), ["cats"])
        (roll,) = [r for s in res.steps for r in s.dice_rolls]
        assert res.money_after == 3 + (2 if roll <= 10 else 0)
        seen[res.money_after] += 1
    assert set(seen) == {3, 5}


def test_shared_plan_keeps_no_rng():
    g = _game()
    enc = _enc(g, [_die(6), _die(4)], items=("Casino",))
    memo: dict = {}
    enc.score_preview(_path(2), ["at"], memo)
    enc._preview_memo = memo
    enc.submit(_path(2), ["at"])
    assert memo["plan"].rng is None


def test_wheel_of_fortune_upgrades_a_sticker():
    g = _game()
    enc = _enc(g, [_die(6), _die(6)], items=("WheelOfFortune", "Lollipop", "Racehorse"))
    wheel = g.player.stamps[0]
    lolly, horse = g.player.stickers[:2]
    enc.rng = FixedRng(12, 1)   # D100 = 12 <= the dice's 12; second sticker
    enc.submit(_path(2), ["at"])
    assert (lolly.level(0), horse.level(0), horse.times_upgraded) == (1, 2, 1)
    assert int(wheel.fields["BreakChance"]) == 2 and not wheel.fields.get("Broken")
    enc2 = _enc(g, [_die(6), _die(6)])
    enc2.rng = FixedRng(2, 0)   # 2 <= BreakChance: breaks, and still upgrades this once
    enc2.submit(_path(2), ["at"])
    assert wheel.fields["Broken"] is True and lolly.level(0) == 2
    enc3 = _enc(g, [_die(6), _die(6)])
    enc3.rng = FixedRng()
    enc3.submit(_path(2), ["at"])
    assert (1, 101) not in enc3.rng.calls


def test_forever_tiles_lock_into_the_bag():
    g = _game()
    tiles = _word("cat", C.RED)
    tiles[0].forever = True
    enc = _enc(g, tiles)
    enc.submit(_path(3), ["cat"])
    (t,) = g.player.run.custom_bag_tiles
    assert t is not tiles[0] and (t.letter, t.tile_type, t.forever, t.custom_bag) == ("c", C.RED, False, True)


# ---------------------------------------------------------------- rewards, small fixes


def _payout(items=(), rerolls=0, unused=0, node=Node.ENCOUNTER_FIRST, money=0) -> int:
    g = _game()
    enc = _enc(g, _word("cat"), items=items, target=1)
    g.player.run.node, g.player.money = node, money
    enc.rerolls, enc.remaining_grids = rerolls, unused
    enc.submit(_path(3), ["cat"])
    assert enc.won
    return enc.payout


def test_new_rewards():
    assert _payout(unused=2) == 14
    assert _payout(unused=2, node=Node.BOSS) == 19
    # The reward list shows $4 a grid with the Badger; ChangeMoney(10 + unused * 2) is paid.
    assert _payout(("BoonOfTheBadger",), unused=2) == 14
    assert _payout(("StrawberrySwirl",), rerolls=3) == 13
    assert _payout(("StrawberrySwirl",), rerolls=0) == 10
    assert _payout(("Rosette",)) == 10   # no stickers
    assert _payout(("Rosette", "Lollipop")) == 11
    # interest counts the money as it stands after Strawberry Swirl: 10% of 8 + 2 + 10
    assert _payout(("StrawberrySwirl", "Dragon"), rerolls=2, money=8) == 2 + 10 + 2


def test_fountain_pen_counts_pink_in_a_quest():
    g = _game(challenge="TwoWrongs")
    for it in list(g.player.all_items()):
        if not it.is_pin:
            g.player.remove_item(it)
    enc = _enc(g, _word("pink"), items=("FlashyFountainPen",))
    pen = next(i for i in g.player.all_items() if i.game_class == "FlashyFountainPen")
    before = pen.fields[pen.FIELD["pink"]]
    enc.submit(_path(4), ["pink"])
    assert pen.fields[pen.FIELD["pink"]] == before + 1


def test_rollercoaster_never_picks_the_left_hand():
    p = Player("WetDennis")
    p.stickers[0] = make_item("LeftHumanHand")
    rng = FixedRng(0)
    rollercoaster_check(p, rng)
    assert rng.calls == [(0, 10)]
    p.stickers[1] = make_item("Lollipop")
    p.stickers[1].times_upgraded = 9   # no upgrade limit here
    rng = FixedRng(0, 0)
    rollercoaster_check(p, rng)
    assert rng.calls == [(0, 10), (0, 1)] and p.stickers[1].level(0) == 2 and p.stickers[1].times_upgraded == 10


# ---------------------------------------------------------------- copies of a game


def test_copies_carry_the_new_state():
    g = _game(character="PrismaticBean2")
    g.player.colour_cash = [C.RED]
    g.player.run.piggy_bank = 3
    g.player.run.custom_bag_tiles = [Tile(letter="q")]
    g.player.run.excluded_archetypes = ["Dice"]
    g.player.run.archetype_excluded_types = {"Casino"}
    for new in (clone(g), clone(g, light=True), restore(snapshot(g)), restore(snapshot(g, light=True))):
        p = new.player
        assert p.colour_cash == [C.RED] and p.run.piggy_bank == 3 and p.run.archetype_excluded_types == {"Casino"}
        assert [t.letter for t in p.run.custom_bag_tiles] == ["q"] and p.run.excluded_archetypes == ["Dice"]
        p.add_colour_cash([C.BLUE])
        p.run.custom_bag_tiles.append(Tile(letter="z"))
        p.run.piggy_bank = 0
    assert g.player.colour_cash == [C.RED] and len(g.player.run.custom_bag_tiles) == 1 and g.player.run.piggy_bank == 3


# ---------------------------------------------------------------- captured submits


@pytest.mark.skipif(not MERGED_TILES, reason="needs B2's importer for DLC tiles")
def test_captured_submits_move_the_state_like_the_game():
    """Real v5.15-v5.17 submits against the game's next grid: score, money, wallet, rack size and
    remaining target (no dice or glitch tiles: those roll)."""
    from cursed_words_solver.sim.game.bridge import player_state
    from cursed_words_solver.sim.game.importer import apply_player, game_from_game_state

    rows = json.loads(lzma.decompress(PAIRS.read_bytes()))
    wallets = 0
    for r in rows:
        gs, want = r["state"], r["after"]
        g = game_from_game_state(gs)
        apply_player(g.player, {**gs, "player": {**gs["player"], **r["scoring_items"]}})
        res = g.encounter.submit([tuple(p) for p in r["path"]], r["words"])
        got = {
            "money": g.player.money, "colour_cash": player_state(g.player)["colour_cash"],
            "rack": len(g.player.tiles()), "remaining_target": g.encounter.remaining_target,
            "score": abs(res.score) if want["score"] is not None else None,
        }
        want = {**want, "score": abs(want["score"]) if want["score"] is not None else None}
        assert got == want, r["name"]
        wallets += bool(want["colour_cash"])
    assert len(rows) >= 25 and wallets >= 4


# ---------------------------------------------------------------- review findings


def test_start_of_grid_money_is_paid_per_step():
    """``ChangeMoney`` runs once per grid step: each loss counts for the Piggy Bank (class
    ``CoinPurse``) and each gain for TotalCashEarned, also when they cancel out."""
    from cursed_words_solver.sim.game.grid_util import GenCtx

    g = _game()
    enc = _enc(g, items=("CoinPurse",))
    p = g.player
    purse, earned, money = p.unpacked_of("CoinPurse")[0], p.run.stats.total_cash_earned, p.money
    ctx = GenCtx(player=p, rng=g.rng, grid=enc.grid, grid_number=1, number_of_grids=3, previous_words=[])
    ctx.rack = list(p.consumables)
    before = int(purse.fields.get("Count", 0))
    for change in (3, -3, 0):
        ctx.add_money(change)
    assert ctx.money_change == 0
    enc._apply_viz(ctx)
    assert (p.money, purse.fields["Count"], p.run.stats.total_cash_earned) == (money, before + 1, earned + 3)


def test_overhand_outside_playing_favourites_list_gives_no_repeats():
    """``GetStickers()`` hides an Overhand that is not the favourite, for the counters and the score."""
    from cursed_words_solver.sim.game.encounter import _stamp_applications

    for quest, want in ((None, 2), ("PlayingFavourites", 1)):
        g = _game(character="HumanBoy", challenge=quest)
        p = g.player
        hand = next(i for i in p.stickers if i is not None and i.game_class == "LeftHumanHand")
        right = next(i for i in p.stamps if i is not None and i.game_class == "RightHumanHand")
        over, stamp = make_item("Overhand"), make_item("BarChart")
        p.stickers[:] = [hand, over, None, None, None]
        p.stamps[:] = [right, stamp, None, None, None]
        base = 1 + (max(0, p.pin.var(1) - 1) if len(p.pin.components) > 1 else 0)
        assert _stamp_applications(p, stamp) - base == (over.var(0) if want == 2 else 0)
        assert bool(g.encounter._plan().overhand) == (want == 2)
