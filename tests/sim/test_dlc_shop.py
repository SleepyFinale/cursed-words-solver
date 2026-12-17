"""Shop and item pools of v5.17 (``ShopController`` / ``ItemPools`` / ``ScatteredItemPools``)."""

from __future__ import annotations

import collections

import pytest

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import items as items_mod
from cursed_words_solver.sim.game import pools, shop as shop_mod
from cursed_words_solver.sim.game.items import make_item
from cursed_words_solver.sim.game.player import Node
from cursed_words_solver.sim.game.run import Game, RunConfig
from cursed_words_solver.sim.game.shop import ItemInStock, Shop, can_sell, sell_item

# Catalog rows the tests need (cost, rarity, components, flags); only classes missing from
# run_catalog.json are added, so a regenerated catalog wins.
_STAMP, _STICKER = [], [{"level": 1, "increment": 2, "value": 2}]
_ROWS = {
    "SaltShaker": ("Rare", 20, _STAMP, {"is_food": True}),
    "Whiskey": ("Rare", 16, _STAMP, {"is_food": True}),
    "DNDPlayer": ("Common", 12, _STAMP, {"ban_in_colour_cash_mode": True}),
    "Elevator": ("Common", 20, _STAMP, {}),
    "MouseTrap": ("Common", 10, _STAMP, {}),
    "IceCube": ("Rare", 25, _STAMP, {}),
    "BoonOfTheHyena": ("Rare", 15, _STAMP, {}),
    "BoonOfTheWhale": ("Rare", 20, _STAMP, {}),
    "ManInTheMoon": ("Common", 11, _STICKER, {}),
    "Zoologist": ("Rare", 15, _STICKER, {}),
    "Tsukimi": ("Rare", 18, _STAMP, {}),
    "DepartmentStore": ("Unique", 0, [{"level": 1, "increment": 1, "value": 1}, {"level": 1, "increment": 0, "value": 20}], {}),
    "PrismaticCrystal": ("Unique", 0, [{"level": 1, "increment": 1, "value": 3}, {"level": 1, "increment": 1, "value": 5}], {}),
}


@pytest.fixture(autouse=True)
def _catalog():
    rows = items_mod.catalog_rows()
    added = [c for c in _ROWS if c not in rows]
    for c in added:
        rarity, cost, comps, extra = _ROWS[c]
        slot = {0: "stamp", 1: "sticker", 2: "pin"}[len(comps)]
        rows[c] = {"type": c, "ok": True, "name": c, "rarity": rarity, "cost": cost, "slot": slot,
                   "components": comps, "tags": [], "relevant_colours": [], "is_dlc": True, **extra}
    pools._pools.cache_clear()
    pools._dlc_classes.cache_clear()
    yield
    for c in added:
        del rows[c]
    pools._pools.cache_clear()
    pools._dlc_classes.cache_clear()


class FixedRng:
    """Scripted ``range`` results (then 0); records the bounds asked for."""

    def __init__(self, *values):
        self.values, self.calls = list(values), []

    def range(self, lo, hi):
        self.calls.append((lo, hi))
        v = self.values.pop(0) if self.values else lo
        assert lo <= v < max(hi, lo + 1), (v, lo, hi)
        return v


def _game(seed=7, **kw) -> Game:
    return Game(RunConfig(character=kw.pop("character", "WetDennis"), seed=seed, **kw))


def _shop(g: Game, node=Node.SHOP_ONE, stage=2, money=100, pin=None) -> Shop:
    p = g.player
    p.run.node, p.run.stage, p.money = node, stage, money
    p.stickers[:] = [None] * len(p.stickers)
    p.stamps[:] = [None] * len(p.stamps)
    if pin:
        p.pin = make_item(pin)
    g.encounter = None
    g.shop = Shop(p, g.rng)
    return g.shop


def _colour_shop(wallet, **kw) -> Shop:
    s = _shop(_game(**kw), pin="PrismaticCrystal")
    _set_wallet(s.player, wallet)
    return s


def _set_wallet(player, wallet):
    player.colour_cash[:] = wallet


def _hold(player, cls, slot=None):
    it = make_item(cls)
    bar = player.stickers if it.is_sticker else player.stamps
    bar[bar.index(None) if slot is None else slot] = it
    return it


# ---------------------------------------------------------------- offers


@pytest.mark.parametrize("cost, coloured, free", [
    (4, 1, 1), (11, 1, 1), (12, 2, 0), (14, 2, 0), (15, 2, 1), (18, 2, 1),
    (19, 3, 0), (20, 3, 0), (21, 3, 1), (25, 3, 1), (26, 4, 0)])
def test_colour_cost_bands(cost, coloured, free):
    it = make_item("Amphora")
    it.base_cost = cost
    rng = FixedRng(0, 1, 2, 9)
    got = shop_mod.colour_cost(it, rng)
    assert rng.calls == [(0, 10)] * coloured
    assert got == [C.RED, C.BLUE, C.VOID, C.WHITE][:coloured] + [C.NORMAL] * free


def test_offer_constructor_draws_colour_cost_but_known_price_does_not():
    g = _game()
    it = make_item("Amphora")
    rng = FixedRng()
    offer = ItemInStock(it, g.player, rng)
    assert offer.cost == it.get_cost(g.player) and len(rng.calls) >= 1
    assert ItemInStock(it, 12).colour_cost == []


def test_first_shop_always_has_one_starter_item():
    seen = collections.Counter()
    for seed in range(40):
        g = _game(seed)
        s = _shop(g, stage=1)
        intro = set(g.player.intro_items)
        assert any(o.item.game_class in intro for o in s.stickers)
        seen.update(i for i, o in enumerate(s.stickers) if o.item.game_class in intro)
        assert all(o.first_discount and not o.free for o in s.stickers + s.stamps)
    assert len(seen) == 4  # any slot


def test_starter_item_skips_stock_and_falls_back_to_a_biased_pick():
    g = _game()
    rng = FixedRng(0)
    assert pools.character_starter_item(rng, g.player, g.player.intro_items) is None
    assert rng.calls == []
    g.player.intro_items = []
    s = _shop(g, stage=1)
    assert all(o is not None for o in s.stickers)


def test_excluded_archetypes_never_offered():
    g = _game()
    run = g.player.run
    out = set(pools.sticker_pool()[::2]) | set(pools.stamp_pool()[::2])
    run.archetype_excluded_types = out
    for _ in range(30):
        s = _shop(g)
        assert not {o.item.game_class for o in s.stickers + s.stamps} & out
    assert all(pools.random_scattered_item(g.rng, g.player).game_class not in out for _ in range(200))


def test_dlc_switch_hides_dlc_items():
    g = _game()
    g.player.run.dlc_disabled = True
    dlc = pools._dlc_classes()
    assert "SaltShaker" in dlc
    got = {pools.random_stamp(g.rng, g.player, ()).game_class for _ in range(400)}
    got |= {pools.random_scattered_item(g.rng, g.player).game_class for _ in range(400)}
    assert not got & dlc


def test_surprise_delivery_respects_the_dlc_switch():
    dlc, got = pools._dlc_classes(), {False: set(), True: set()}
    for off in (False, True):
        for seed in range(40):
            s = _shop(_game(seed))
            s.player.run.dlc_disabled = off
            _hold(s.player, "SurpriseDelivery")
            s.leave()
            got[off] |= {i.game_class for i in s.player.stickers if i is not None}
    assert got[False] & dlc and got[True] and not got[True] & dlc


def test_salt_shaker_bleaches_and_oops_all_glitch_wins():
    g = _game()
    s = _shop(g)
    it = make_item("Amphora")
    it.relevant_colours = [C.RED, C.BLUE]
    _hold(g.player, "SaltShaker")
    s._recolour(it)
    assert it.relevant_colours == [C.NORMAL] * 2
    g.player.run.challenge_is = lambda name: name == "DLCBeansUnlock"
    s._recolour(it)
    assert it.relevant_colours == [C.GLITCH] * 2


def test_department_store_offers_come_upgraded_and_cannot_stack():
    g = _game()
    s = _shop(g, pin="DepartmentStore")
    for _ in range(2):
        g.player.pin.upgrade(0)
    assert g.player.pin.var(0) == 3
    s._gen_sticker(0, False, False)
    offer = s.stickers[0]
    assert offer.item.level(0) == 3 and offer.item.times_upgraded == 0
    base = offer.item.base_cost
    assert offer.cost == base + 2 * ((base + 1) // 2)
    assert s.buy("sticker", 0)
    held = next(i for i in g.player.stickers if i is not None)
    s.stickers[1] = ItemInStock(make_item(held.game_class), 1)
    assert pools.max_upgrade_count(g.player, held) == 0
    assert not s.can_buy("sticker", 1)


def test_human_boy_2_has_no_foil_stickers_but_the_roll_is_drawn():
    g = _game()
    s = _shop(g)
    s.foil_percent = 100
    s._gen_sticker(0, False, False)
    assert s.stickers[0].item.is_foil
    g.player.character = "SockHead2"
    s._gen_sticker(0, False, False)
    assert not s.stickers[0].item.is_foil


# ---------------------------------------------------------------- tiles


def test_shop_tile_mix():
    g = _game()
    g.player.run.excluded_archetypes = []  # whatever this run leaves out
    n = 4000
    tiles = [shop_mod.shop_weighted_random_tile(g.rng, g.player) for _ in range(n)]
    assert all(t.was_consumable for t in tiles)
    lower = sum(bool(getattr(t, "lowercase", False)) for t in tiles)
    assert lower / n == pytest.approx(1 / 16, abs=0.015)
    g.player.run.excluded_archetypes = ["Lowercase"]
    assert not any(getattr(shop_mod.shop_weighted_random_tile(g.rng, g.player), "lowercase", False) for _ in range(500))


def test_whiskey_makes_forever_tiles():
    g = _game()
    s = _shop(g)
    assert not any(getattr(t.tile, "forever", False) for t in s.tiles)
    _hold(g.player, "Whiskey")
    s._gen_tile(0)
    assert s.tiles[0].tile.forever
    _hold(g.player, "DeliveryTruck")
    s._gen_tile(1)
    assert s.tiles[1].tile.forever and s.tiles[1].tile.get_glyph() == C.G_ITEM


def test_dnd_player_fills_the_rack_on_entry_only():
    g = _game()
    s = _shop(g)
    p = g.player
    _hold(p, "DNDPlayer")
    for t in list(p.tiles()):
        p.remove_tile(t)
    p.money = 10
    g.shop = s = Shop(p, g.rng)
    assert p.money == 7
    assert len(p.tiles()) == p.consumable_capacity()
    s.reroll()
    assert p.money == 7 - 1


# ---------------------------------------------------------------- prices


def test_get_cost_scales_with_level():
    g = _game()
    _shop(g)
    it = make_item("Amphora")
    it.base_cost = 13
    it.upgrade(0)
    it.upgrade(0)
    it.discount = 4
    assert it.get_cost(g.player) == 13 + 2 * 7 - 4
    _hold(g.player, "BoonOfTheWhale")
    assert it.get_cost(g.player) == 23 // 2


def test_bargain_hunter_price_climbs_with_each_purchase():
    from cursed_words_solver.sim.game.challenges import ChallengeRun

    g = _game()
    quest = ChallengeRun("DLCMegUnlock")
    g.player.run.active_challenges = [quest]
    s = _shop(g, money=100)
    assert [o.cost for o in s.stickers] == [0] * 4
    assert s.buy("sticker", 0)
    assert g.player.money == 100  # the price shown when bought
    assert all(o.cost == 5 for o in s.stickers + s.stamps if o is not None)
    assert s.buy("stamp", 0)
    assert g.player.money == 95 and s.stickers[1].cost == 10
    assert s.buy_tile(0)
    assert s.stickers[1].cost == 10  # tiles don't raise it


def test_blessing_of_the_shopkeeper_costs_its_listed_price():
    g = _game()
    s = _shop(g, money=50)
    s.stamps[0] = ItemInStock(make_item("BlessingOfTheShopkeeper"), 20)
    assert s.buy("stamp", 0)
    assert g.player.money == 30
    assert all(o.cost == 10 for o in s.stickers if o is not None)


def test_receipt_refunds_in_full_only_after_this_shop():
    g = _game()
    s = _shop(g, money=50)
    _hold(g.player, "Receipt")
    s.stickers[0] = ItemInStock(make_item("Amphora"), 13)
    assert s.buy("sticker", 0)
    it = next(i for i in g.player.stickers if i is not None)
    assert it.purchased_this_shop and it.sell_value(g.player) == 6
    s.leave()
    assert not it.purchased_this_shop and it.sell_value(g.player) == 13


# ---------------------------------------------------------------- buying


def test_first_item_discount_does_not_pay_for_an_upgrade():
    g = _game()
    s = _shop(g, money=0)
    _hold(g.player, "Amphora")
    s.stickers[0] = ItemInStock(make_item("Amphora"), 13, first_discount=True)
    s.stickers[1] = ItemInStock(make_item("Broom"), 12, first_discount=True)
    assert not s.can_buy("sticker", 0)
    assert s.buy("sticker", 1)
    assert g.player.money == 0


def test_first_discount_upgrade_books_nothing_on_the_held_sticker():
    s = _shop(_game(), money=100)
    held = _hold(s.player, "Amphora")
    s.stickers[0] = ItemInStock(make_item("Amphora"), 14, first_discount=True)
    assert s.buy("sticker", 0)
    assert held.times_upgraded == 1 and held.money_invested == [] and s.player.money == 100
    s.stickers[0] = ItemInStock(make_item("Broom"), 14, first_discount=True)
    assert s.buy("sticker", 0)
    assert next(i for i in s.player.stickers if i is not None and i.game_class == "Broom").money_invested == [0]


def test_hungry_hippo_eats_food_stickers_and_stamps():
    g = _game()
    s = _shop(g, money=100)
    hippo = _hold(g.player, "HungryHippo")
    s.stamps[0] = ItemInStock(make_item("SaltShaker"), 20)
    s.stickers[0] = ItemInStock(make_item("Amphora"), 13)
    assert s.can_feed_hippo("stamp", 0) and not s.can_feed_hippo("sticker", 0)
    assert s.buy("stamp", 0, hippo=True)
    assert s.stamps[0] is None and g.player.money == 80
    assert (hippo.level(0), hippo.times_upgraded) == (2, 1)
    food = next(c for c in pools.sticker_pool() if items_mod.catalog_rows()[c].get("is_food"))
    it = make_item(food)
    it.upgrade(0)
    it.upgrade(0)
    s.stickers[1] = ItemInStock(it, 10)
    assert s.buy("sticker", 1, hippo=True)  # past the usual cap: feeds its level
    assert (hippo.level(0), hippo.times_upgraded) == (5, 4)
    assert sum(i is not None for i in g.player.stickers) == 1


# ---------------------------------------------------------------- colour cash


def test_colour_purchase_takes_exact_then_any():
    s = _colour_shop([C.RED, C.BLUE, C.VOID])
    p = s.player
    s.stickers[0] = ItemInStock(make_item("Amphora"), 13, colours=[C.BLUE, C.NORMAL])
    s.stickers[1] = ItemInStock(make_item("Broom"), 1, colours=[C.GREEN])
    money = p.money
    assert not s.can_buy("sticker", 1)
    assert s.buy("sticker", 0)
    assert p.colour_cash == [C.RED] and p.money == money
    it = next(i for i in p.stickers if i is not None)
    assert it.colours_invested == [C.BLUE, C.VOID] and not it.money_invested
    sell_item(p, it, s.rng)
    assert p.colour_cash == [C.RED, C.BLUE] and p.money == money


def test_colour_wallet_is_capped_and_never_holds_normal():
    s = _colour_shop([C.RED] * 4)
    s.player.add_colour_cash([C.NORMAL, C.BLUE, C.GREEN])
    assert s.player.colour_cash == [C.RED] * 4 + [C.BLUE]


@pytest.mark.parametrize("kind, cls", [("sticker", "Amphora"), ("stamp", "Receipt")])
def test_imported_frozen_offers_get_a_colour_cost(kind, cls):
    """The importer restores frozen offers with a price only; they must not be free."""
    s = _colour_shop([])
    p = s.player
    held = p.frozen_stickers if kind == "sticker" else p.frozen_stamps
    held[0] = ItemInStock(make_item(cls), 14, frozen=True)
    s = Shop(p, s.rng)
    offer = (s.stickers if kind == "sticker" else s.stamps)[0]
    assert offer is held[0] and 2 <= len(offer.colour_cost) <= 4
    assert not s.can_buy(kind, 0) and not s.buy(kind, 0)
    drawn = list(offer.colour_cost)
    s._generate(False, is_reroll=True, free=False)
    assert offer.colour_cost == drawn  # drawn once, then kept
    _set_wallet(p, [C.RED if c == C.NORMAL else c for c in drawn])
    assert s.buy(kind, 0) and not p.colour_cash


def test_colour_cost_is_only_drawn_late_in_colour_cash_runs():
    s = _shop(_game())
    rng = FixedRng()
    offer = ItemInStock(make_item("Amphora"), 14, frozen=True)
    offer.draw_missing_colours(s.player, rng)
    assert offer.colour_cost == [] and not rng.calls
    s = _colour_shop([])
    s.stickers[0] = offer
    assert not s.affordable(offer)


def test_snapshot_shop_shares_its_frozen_offer_with_the_player():
    s = _colour_shop([])
    p = s.player
    p.frozen_stickers[1] = ItemInStock(make_item("Amphora"), 14, frozen=True)
    snap = {"offers": [{"slot": "sticker", "index": 1, "game_class": "Amphora", "base_price": 14, "frozen": True},
                       {"slot": "sticker", "index": 2, "game_class": "Broom", "base_price": 9, "colour_cost": []}]}
    s = Shop.from_snapshot(p, s.rng, snap)
    assert s.stickers[1] is p.frozen_stickers[1] and s.stickers[1].colour_cost
    assert s.stickers[2].colour_cost and p.frozen_stickers[2] is None
    assert not s.can_buy("sticker", 1) and not s.can_buy("sticker", 2)


def test_colour_restock_tiles_and_padlocks():
    s = _colour_shop([C.RED, C.BLUE, C.GREEN])
    p = s.player
    assert s.reroll() is not False
    assert p.colour_cash == [C.RED, C.BLUE]
    assert s.buy_tile(0)
    assert p.colour_cash == [C.RED]
    lock = _hold(p, "StampPadlock")
    assert not can_sell(p, lock)
    _set_wallet(p, [C.RED, C.BLUE, C.GREEN, C.PINK])
    assert can_sell(p, lock)
    sell_item(p, lock, s.rng)
    assert p.colour_cash == [C.RED]
    _set_wallet(p, [])
    assert not s.can_reroll() and not s.can_buy_tile(1)


# ---------------------------------------------------------------- restocks


def test_frozen_zodiac_offers_cycle_on_restock():
    g = _game()
    s = _shop(g)
    it = make_item("ManInTheMoon")
    it.fields["ChosenElement"] = "Fire"
    s.stickers[0] = ItemInStock(it, 11)
    assert s.toggle_freeze("sticker", 0)
    seen = []
    for _ in range(4):
        s.reroll()
        assert s.stickers[0].item is it
        seen.append(it.fields["ChosenElement"])
    assert seen == ["Water", "Air", "Earth", "Fire"]
    _hold(g.player, "ManInTheMoon").fields["ChosenElement"] = "Earth"
    s.reroll()
    assert it.fields["ChosenElement"] == "Earth"


def test_zodiac_items_roll_their_state_when_offered():
    g = _game()
    _shop(g)
    got = {pools.create_item("Tsukimi", g.player, g.rng).fields["ChosenElement"] for _ in range(60)}
    assert got == {"Water", "Air", "Fire", "Earth"}
    _hold(g.player, "Zoologist").fields["ChosenSign"] = "♓︎"
    assert all(pools.create_item("Zoologist", g.player, g.rng).fields["ChosenSign"] == "♓︎" for _ in range(20))


# ---------------------------------------------------------------- selling


def test_elevator_upgrades_a_random_sticker_past_its_cap():
    g = _game()
    _shop(g)
    p = g.player
    _hold(p, "LeftHumanHand")
    it = _hold(p, "Amphora")
    it.times_upgraded = 2
    sell_item(p, _hold(p, "Elevator"), g.rng)
    assert (it.level(0), it.times_upgraded) == (2, 3)


def test_mouse_trap_brings_every_archetype_back():
    g = _game()
    _shop(g)
    run = g.player.run
    run.archetype_excluded_types, run.excluded_archetypes = {"Zoologist"}, ["Zodiac"]
    sell_item(g.player, _hold(g.player, "MouseTrap"), g.rng)
    assert not run.archetype_excluded_types and not run.excluded_archetypes


def test_hyena_counts_every_sale():
    g = _game()
    s = _shop(g)
    hyena = _hold(g.player, "BoonOfTheHyena")
    for _ in range(2):
        s.sell(_hold(g.player, "Amphora"))
    assert hyena.fields["ItemsSold"] == 2


# ---------------------------------------------------------------- pools


@pytest.mark.parametrize("held", [0, 3, 5])
def test_upgrade_roll_odds_follow_the_number_of_stickers(held):
    g = _game()
    _shop(g)
    for cls in ("Amphora", "Broom", "Candle", "Parrot", "Sunflower")[:held]:
        _hold(g.player, cls)
    rng = FixedRng(1, 0)  # no dependency, upgrade rolled
    it = pools.build_biased_sticker(rng, g.player, [])
    assert rng.calls[:2] == [(0, 10), (0, (6 - held) * 5 + 5)]
    if held:
        assert it.game_class == "Amphora"


def test_generator_branch_falls_through_to_a_random_item():
    g = _game()
    _shop(g, stage=1)
    generators = {c for c in pools.sticker_pool()
                  if set(items_mod.catalog_rows()[c].get("tags") or ()) & set(pools.GENERATOR_TAGS)}
    rng = FixedRng(*[1] * 5, 0)
    assert pools.build_biased_sticker(rng, g.player, list(generators)) is not None


def test_scatter_pools():
    every = pools._all_scatter_classes()
    assert len(pools.SCATTER_POOL_ORDER) == 20 and len(every) == len(set(every))
    assert "NumberBuildStickers" not in pools.SCATTER_POOL_ORDER
    g = _game()
    _shop(g)
    for name in pools.SCATTER_POOL_ORDER:
        got = pools.random_pool_item(g.rng, name, g.player).game_class
        assert got in pools.scatter_pool(name) or got == "GraduationCap"
    assert pools.random_colour_build_item(g.rng, C.GLITCH).game_class == "ErrorItem"
    assert pools.random_colour_build_item(g.rng, C.PINK) is None


def test_rarity_weighted_item():
    rows = items_mod.catalog_rows()
    rare, common = "BlessingOfTheShopkeeper", "DNDPlayer"
    assert rows[rare]["rarity"] == "Rare"
    g = _game()
    for roll, want in ((9, rare), (10, common), (99, common)):
        assert pools.rarity_weighted_item(FixedRng(roll), [rare, common, common], g.player).game_class == want
    assert pools.rarity_weighted_item(FixedRng(50), [rare], g.player).game_class == "GraduationCap"
    g.player.character = "PrismaticBean2"
    assert pools.rarity_weighted_item(FixedRng(50), [common], g.player).game_class == "GraduationCap"


def test_unknown_colour_cost_is_drawn_not_free():
    g = _game(character="PrismaticBean2")
    offer = ItemInStock(make_item("Amphora"), 7, frozen=True)
    assert offer.colour_cost == []
    offer.draw_missing_colours(g.player, g.rng)
    assert 2 <= len(offer.colour_cost) <= 4


def test_available_stickers_without_dlc():
    g = _game()
    rows = items_mod.catalog_rows()
    assert any(rows[c].get("is_dlc") for c in pools.available_stickers(g.player))
    g.player.run.dlc_disabled = True
    got = pools.available_stickers(g.player)
    assert got and not any(rows[c].get("is_dlc") for c in got)
