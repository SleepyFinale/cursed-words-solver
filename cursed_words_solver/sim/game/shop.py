"""``ShopController`` port (v5.17): stock, buying / upgrading, freezing, rerolls, tiles, selling.

Prismatic Bean 2 (the Prismatic Crystal pin) pays in colours: offers cost
``ItemInStock.colour_cost``, restocks and tiles one wallet entry, and sells refund half of
the invested colours. Money prices are still tracked but unused in that mode.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cursed_words_solver.engine.model import ZODIAC_ANIMALS
from cursed_words_solver.sim.game import archetypes, core as C
from cursed_words_solver.sim.game.core import Rng, Tile, randomly_curse_tile
from cursed_words_solver.sim.game.items import Item, make_item, random_coloured_tile_type, random_tile_type
from cursed_words_solver.sim.game.player import Node
from cursed_words_solver.sim.game.pools import (
    available_stickers,
    ELEMENT_CYCLE,
    build_biased_stamp,
    build_biased_sticker,
    character_starter_item,
    create_item,
    max_upgrade_count,
    random_scattered_item,
    random_sticker,
    rarity_of,
    sync_with_held,
)

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.encounter import Encounter
    from cursed_words_solver.sim.game.player import Player

TILE_COSTS = {
    C.NORMAL: 2, C.RED: 3, C.BLUE: 3, C.VOID: 2, C.SHINY: 4, C.PURPLE: 3, C.GOLD: 3,
    C.WHITE: 3, C.GREEN: 3, C.CACTUS: 3, C.PINK: 3, C.GLITCH: 3,
}
# ``ItemInStock.GetColourCost`` palette.
_COST_COLOURS = (C.RED, C.BLUE, C.VOID, C.SHINY, C.CACTUS, C.GREEN, C.PURPLE, C.GOLD, C.PINK, C.WHITE)
# (highest base cost, coloured entries, entries of any colour)
_COST_BANDS = ((11, 1, 1), (14, 2, 0), (18, 2, 1), (20, 3, 0), (25, 3, 1))
# Frozen offers that run MakeRerollCheck on a restock.
_REROLL_CHECK_STICKERS = ("ManInTheMoon", "Zoologist", "NorthWind")
_REROLL_CHECK_STAMPS = ("MoonRock", "Tsukimi", "NightLife")
DND_PLAYER_PRICE = 3
BARGAIN_HUNTER_STEP = 5  # DLCMegUnlock.CurrentPurchasePrice per purchase


def colour_cash_mode(player: "Player") -> bool:
    """``MyCharacter.CharacterItem is PrismaticCrystal``."""
    return player.pin is not None and player.pin.game_class == "PrismaticCrystal"


# ---------------------------------------------------------------------------- offers


def colour_cost(item: Item, rng: Rng) -> list[str]:
    """``ItemInStock.GetColourCost``: 1-4 draws by base ``Cost``, made for every character."""
    coloured, free = next(((n, f) for top, n, f in _COST_BANDS if item.base_cost <= top), (4, 0))
    return [_COST_COLOURS[rng.range(0, 10)] for _ in range(coloured)] + [C.NORMAL] * free


class ItemInStock:
    """One shop offer.

    ``ItemInStock(item, player, rng)`` is the game's constructor: current price, colour cost
    drawn. ``ItemInStock(item, 12)`` restores a known price (imports, tests); its colour cost
    is what ``colours`` says, empty when unknown. ``Shop`` draws an unknown one when it takes
    the offer in (``draw_missing_colours``)."""

    def __init__(self, item: Item, player: "Player | int" = 0, rng: Rng | None = None, *, frozen: bool = False,
                 first_discount: bool = False, free: bool = False, colours: list[str] | None = None) -> None:
        self.item = item
        self.frozen = frozen
        self.first_discount = first_discount
        self.free = free
        if isinstance(player, int):
            self.cost = player
            self.colour_cost = list(colours or ())
        else:
            self.cost = item.get_cost(player)
            self.colour_cost = list(colours) if colours is not None else colour_cost(item, rng)

    def reset_cost(self, player: "Player") -> None:
        self.cost = self.item.get_cost(player)

    def draw_missing_colours(self, player: "Player", rng: Rng) -> None:
        """Roll the colour cost of a restored offer that came without one (a real offer always
        has 2-4 entries). Only colour-cash runs read it, so only those draw."""
        if not self.colour_cost and colour_cash_mode(player):
            self.colour_cost = colour_cost(self.item, rng)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<offer {self.item!r} ${self.cost}{' frozen' if self.frozen else ''}>"


@dataclass(eq=False)
class TileInStock:
    tile: Tile
    price: int
    bought: bool = False

    def get_price(self, player: "Player") -> int:
        return 1 if player.unpacked_of("FallingLeaf") else self.price

    def colour_cost(self) -> list[str]:
        """``GetColourCost``: one wallet entry of any colour."""
        return [C.NORMAL]


# ---------------------------------------------------------------------------- Bargain Hunter


def _bargain_quest(player: "Player"):
    """The active Bargain Hunter (``DLCMegUnlock``) quest, if any."""
    run = player.run
    quests = getattr(run, "active_challenges", None)
    if quests is None:
        quests = [run.challenge] if run.challenge is not None else []
    return next((c for c in quests if c.game_class == "DLCMegUnlock"), None)


def bargain_price(player: "Player") -> int | None:
    """``DLCMegUnlock.CurrentPurchasePrice``, which replaces every item's ``Cost`` and is kept
    as ``purchase_price`` on the quest object; None without the quest."""
    quest = _bargain_quest(player)
    return None if quest is None else int(getattr(quest, "purchase_price", 0))


def _raise_bargain_price(player: "Player") -> None:
    quest = _bargain_quest(player)
    if quest is not None:
        quest.purchase_price = int(getattr(quest, "purchase_price", 0)) + BARGAIN_HUNTER_STEP


# ---------------------------------------------------------------------------- selling


def sell_item(player: "Player", item: Item, rng: Rng, *, encounter: "Encounter | None" = None, shop: "Shop | None" = None) -> int | None:
    """``InventoryVisualController`` sell (returns money change, None when not allowed)."""
    if not can_sell(player, item):
        return None
    pf = player.run.challenge_is("PlayingFavourites")
    triggers = not pf or item is _hb_fav_stamp(player) or item.is_hb_favourite_sticker
    player.remove_item(item)
    for hyena in player.unpacked_of("BoonOfTheHyena"):  # counts inert (Playing Favourites) sells too
        hyena.fields["ItemsSold"] = int(hyena.fields.get("ItemsSold", 0)) + 1
    sold = item
    if triggers:
        if item.game_class == "IceCube":  # sells as the sticker frozen inside
            item = next((i for i in item.nested_items() if i is not None), item)
        cls = item.game_class
        if cls == "MysteryGift":
            gift = random_sticker(rng, player, [s.game_class for s in player.stickers_list(for_comparison=True)], "Rare")
            if gift is not None:
                for _ in range(1, item.level(0)):
                    gift.upgrade(0)
                gift.is_foil = item.is_foil
                gift.times_upgraded = item.times_upgraded
                player.add_item(gift, rng)
        elif cls == "SewingNeedle":
            black = set(item.fields.get("BlacklistedItems", ()))
            pool = [s for s in player.stickers_list(for_comparison=True) if s.game_class not in black]
            if len(pool) >= 2:
                a = pool.pop(rng.range(0, len(pool)))
                b = pool.pop(rng.range(0, len(pool)))
                foil = a.is_foil or b.is_foil
                lvl = max(a.level(0), b.level(0))
                fr = make_item("Frankenstein")
                for part in (a, b):
                    cp = part.clone()
                    cp.is_foil = False
                    while cp.level(0) > 1:
                        cp.downgrade(0)
                    fr.stitched.append(cp)
                fr._retag()
                for _ in range(1, lvl):
                    fr.upgrade(0)
                fr.is_foil = foil
                fr.times_upgraded = lvl - 1
                fr.money_invested = list(a.money_invested) + list(b.money_invested)
                player.remove_item(a)
                player.remove_item(b)
                player.add_item(fr, rng)
        elif cls == "SignalReceiver" and encounter is not None:
            owned = {i.game_class for i in player.all_items(for_comparison=True)}
            for fr in player.unpacked_of("Frankenstein", for_comparison=True):
                owned |= {s.game_class for s in fr.stitched}
            cands = [t for t in encounter.grid.available() if t.get_glyph() == C.G_ITEM and t.item is not None
                     and t.item.is_sticker and t.item.game_class not in owned]
            if cands and sold is not item:
                # The game reads the Ice Cube's own (missing) level here: the handler throws
                # after the cube is gone, so no sticker and no refund.
                return 0
            if cands:
                got = create_item(cands[rng.range(0, len(cands))].item.game_class, player, rng)
                for _ in range(1, item.level(0)):
                    got.upgrade(0)
                got.is_foil = item.is_foil
                got.times_upgraded = item.times_upgraded
                player.add_item(got, rng)
        elif cls == "Stadium":
            for i in range(5, 10):
                player.consumables[i] = None
        elif cls == "Unicorn":
            plain = [s for s in player.stickers_list(for_comparison=True) if not s.is_foil]
            if plain:
                plain[rng.range(0, len(plain))].is_foil = True
        elif cls == "Elevator":
            item.sell_check(player, rng)
        elif cls == "MouseTrap":
            archetypes.include_all(player.run)
    before = player.money
    if colour_cash_mode(player):
        if sold.costs_money_to_sell:
            player.subtract_colour_cash(sold.sell_colour_cost)
        else:
            player.add_colour_cash(sold.colour_cash_sell_value())
    else:
        player.change_money(-sold.sell_cost if sold.costs_money_to_sell else sold.sell_value(player))
    if shop is not None:
        shop.after_sell()
    return player.money - before


def can_sell(player: "Player", item: Item) -> bool:
    if player.run.challenge_is("Embargo"):
        return False
    if item.costs_money_to_sell:
        payable = (len(player.colour_cash) >= len(item.sell_colour_cost) if colour_cash_mode(player)
                   else player.money >= item.sell_cost)
        return payable and (item in player.stickers or item in player.stamps)
    if item.selling_prevented:
        return False
    return item in player.stickers or item in player.stamps


def shop_weighted_random_tile(rng: Rng, player: "Player") -> Tile:
    """``GetShopWeightedRandomTile`` (every character unlocked, so Sam Gambit's 3-in-4 rule)."""
    tile = Tile()
    rng.range(0, 4)  # the base 1-in-4 roll, overwritten by Sam Gambit's
    if rng.range(0, 4) <= 2:
        randomly_curse_tile(tile, rng, player, False)
        tile.tile_type = random_tile_type(rng, player)
    else:
        tile.set_letter(C.random_letter_weighted(rng))
        if rng.range(0, 4) == 0 and "Lowercase" not in getattr(player.run, "excluded_archetypes", ()):
            tile.set_lowercase(C.random_letter_weighted(rng))
        tile.tile_type = random_coloured_tile_type(rng, player)
    tile.was_consumable = True
    return tile


def _hb_fav_stamp(player: "Player") -> Item | None:
    return next((s for s in player.stamps_list(for_comparison=True) if player.is_hb_favourite_stamp(s)), None)


class Shop:
    """One shop visit (ShopZero / ShopOne / ShopTwo / Meg shop).

    ``character_never_won`` is accepted for old callers and ignored: since the DLC the first
    shop always holds one of the character's starter items."""

    def __init__(self, player: "Player", rng: Rng, *, character_never_won: bool = False) -> None:
        self.player = player
        self.rng = rng
        run = player.run
        self.is_meg = run.node == Node.MEG_SHOP
        self._meg_frozen: tuple[list, list] | None = None
        if self.is_meg:
            self._meg_frozen = (list(player.frozen_stickers), list(player.frozen_stamps))
            player.frozen_stickers = [None] * 4
            player.frozen_stamps = [None] * 2
        self.stickers: list[ItemInStock | None] = [None] * 4
        self.stamps: list[ItemInStock | None] = [None] * 2
        self.tiles: list[TileInStock | None] = [None] * 2
        self.foil_percent = 5 if player.unpacked_of("FortuneCookie") else 1
        self.reroll_price = 2 if run.asc(2) else 1
        if self.is_meg:
            self.reroll_price = 1
        self.reroll_deduction = 1 if player.unpacked_of("FriedShrimp") else 0
        self.reroll_count = 0
        self.used_angel = False
        self.free_item_active = run.node == Node.SHOP_ONE and run.stage == 1 and not run.asc(2)
        for skate in player.unpacked_of("RollerSkate"):
            skate.fields["PreviousShopRestockCount"] = 0
        player._shop_listener = self._on_item_event
        self._stocks = 0   # stocks generated so far (keys determinized restocks, see _generate)
        self._generate(self.free_item_active, is_reroll=False, free=self.angel_available())
        self.left = False

    @classmethod
    def from_snapshot(cls, player: "Player", rng: Rng, snap: dict[str, Any]) -> "Shop":
        """Rebuild a live shop from melmod ``run_state.shop`` (no stock is generated)."""
        from cursed_words_solver.sim.game.importer import item_from_row, tile_from_row

        self = cls.__new__(cls)
        self.player, self.rng = player, rng
        run = player.run
        self.is_meg = run.node == Node.MEG_SHOP
        self._meg_frozen = None
        self.stickers = [None] * 4
        self.stamps = [None] * 2
        self.tiles = [None] * 2
        self.foil_percent = 5 if player.unpacked_of("FortuneCookie") else 1
        self.reroll_price = int(snap.get("restock_cost") or 1)
        self.reroll_deduction = 1 if player.unpacked_of("FriedShrimp") else 0
        self.reroll_count = 0
        self.used_angel = bool(player.unpacked_of("FutureFunds")) and not snap.get("angel_investment_available")
        self.free_item_active = bool(snap.get("free_item_available"))
        self.left = False
        self._stocks = 1   # the snapshot's stock is the first; a restock is the 2nd
        for o in snap.get("offers") or ():
            slot, idx = o.get("slot"), int(o.get("index", 0))
            if slot in ("sticker", "stamp"):
                state = o.get("item_state") if isinstance(o.get("item_state"), dict) else None
                row = state or {"class": o.get("game_class") or "", "id": o.get("id")}
                it = item_from_row(row)
                if it is None:
                    continue
                it.is_foil = bool(o.get("foil", it.is_foil))
                colours = o.get("colour_cost")  # not exported yet: drawn below when the mode needs it
                if isinstance(colours, list):
                    colours = [C.TYPE_FROM_GAME.get(str(c), str(c).lower()) for c in colours]
                else:
                    colours = None
                offer = ItemInStock(it, int(o.get("base_price", o.get("price", 0)) or 0), colours=colours,
                                    frozen=bool(o.get("frozen")), first_discount=bool(o.get("first_discount")),
                                    free=bool(o.get("free")))
                offer.draw_missing_colours(player, rng)
                arr, held = ((self.stickers, player.frozen_stickers) if slot == "sticker"
                             else (self.stamps, player.frozen_stamps))
                if 0 <= idx < len(arr):
                    arr[idx] = offer
                    if offer.frozen and held[idx] is not None and held[idx].item.game_class == it.game_class:
                        held[idx] = offer  # one object in the game: same price and colours later
            elif slot == "tile" and 0 <= idx < 2:
                ts = o.get("tile_state")
                if isinstance(ts, dict):
                    tile = tile_from_row(ts)
                else:
                    tile = Tile()
                    tile.set_letter(str(o.get("letter") or "a").lower())
                    tile.tile_type = C.TYPE_FROM_GAME.get(str(o.get("color") or "").capitalize(), C.NORMAL)
                self.tiles[idx] = TileInStock(tile, int(o.get("base_price", o.get("price", 2)) or 2), bought=bool(o.get("sold")))
        player._shop_listener = self._on_item_event
        return self

    # -- prices -------------------------------------------------------------------

    @property
    def reroll_cost(self) -> int:
        return max(self.reroll_price - self.reroll_deduction, 0)

    def angel_available(self) -> bool:
        return not self.used_angel and bool(self.player.unpacked_of("FutureFunds"))

    def offer_cost(self, offer: ItemInStock) -> int:
        if offer.first_discount or self.angel_available():
            return 0
        return offer.cost

    # -- generation -----------------------------------------------------------------

    def _generate(self, first_shop: bool, *, is_reroll: bool, free: bool) -> None:
        """``GenerateGoodsInStock``."""
        player, run, rng = self.player, self.player.run, self.rng
        # determinized futures: the k-th stock of this shop comes from its own keyed stream
        # (getattr: shops pickled before the counter existed)
        self._stocks = getattr(self, "_stocks", 0) + 1
        rng.mark("shop", run.stage, run.node.name, self._stocks)   # no-op on the game's own Rng
        if not is_reroll:
            for _ in player.unpacked_of("DNDPlayer"):
                player.change_money(-DND_PLAYER_PRICE)
                for _ in range(max(player.consumable_capacity() - len(player.tiles()), 0)):  # GetEmptyTileSlots
                    tile = Tile()
                    rng.range(1, 7)  # a roll the game throws away
                    tile.set_random_dice(rng)
                    player.add_tile(tile)
        starter_idx = -1
        if run.node == Node.SHOP_ONE and run.stage == 1 and not is_reroll:
            starter_idx = rng.range(0, 4)
        if is_reroll and player.unpacked_of("Eraser"):  # only shown slots (IsShown)
            shown = ([] if self.slots_hidden("sticker") else self.stickers) + ([] if self.slots_hidden("stamp") else self.stamps)
            for o in shown:
                if o is not None and not o.frozen:
                    run.embargoed.add(o.item.game_class)
        for k in range(4):
            held = player.frozen_stickers[k]
            if held is None:
                if k == starter_idx and not self.slots_hidden("sticker"):
                    black = [s.game_class for s in player.stickers_list(for_comparison=True)
                             if s.times_upgraded >= max_upgrade_count(player, s)]
                    black += [o.item.game_class for o in self.stickers if o is not None]
                    black += [f.item.game_class for f in player.frozen_stickers if f is not None]
                    it = character_starter_item(rng, player, black)
                    if it is None:  # Human Boy 2 has no starter items
                        self._gen_sticker(k, first_shop, free, bias=True)
                    else:  # never free, whatever ``free`` says
                        self.stickers[k] = self._offer(it, first_discount=first_shop)
                else:
                    self._gen_sticker(k, first_shop, free)
            else:
                if not is_reroll and player.unpacked_of("DownwardTrendingChart"):
                    held.item.discount += 2
                    held.reset_cost(player)
                held.draw_missing_colours(player, rng)
                held.first_discount, held.free = first_shop, free
                self.stickers[k] = held
        for k in range(2):
            held = player.frozen_stamps[k]
            if held is None:
                self._gen_stamp(k, first_shop, free)
            else:
                if not is_reroll and player.unpacked_of("DownwardTrendingChart"):
                    held.item.discount += 2
                    held.reset_cost(player)
                if not is_reroll and held.item.game_class == "Avocado":
                    held.item.fields["IsMushy"] = True
                held.draw_missing_colours(player, rng)
                held.first_discount, held.free = first_shop, free
                self.stamps[k] = held
        for k in range(2):
            self._gen_tile(k)

    def _recolour(self, it: Item) -> None:
        """Colour Swap / Can of Beans, then Salt Shaker, then Oops All Glitch!."""
        player, run = self.player, self.player.run
        if run.challenge_is("ColourSwap") or player.unpacked_of("CanOfBeans"):
            it.randomise_relevant_colours(player, self.rng)
        if player.unpacked_of("SaltShaker"):
            it.bleach_relevant_colours(player)
        if run.challenge_is("DLCBeansUnlock"):
            it.glitch_relevant_colours(player)

    def _offer(self, it: Item | None, *, first_discount: bool = False, free: bool = False) -> ItemInStock | None:
        if it is None:
            return None
        self._recolour(it)
        return ItemInStock(it, self.player, self.rng, first_discount=first_discount, free=free)

    def _gen_sticker(self, k: int, first_shop: bool, free: bool, bias: bool = False) -> None:
        player, run, rng = self.player, self.player.run, self.rng
        if run.challenge_is("Masochist") or run.challenge_is("InTheBeginning"):
            return
        cur = self.stickers[k]
        if cur is not None and cur.frozen:
            return
        foil = rng.range(0, 100) < self.foil_percent and player.character != "SockHead2"
        if foil and not first_shop:
            black = [o.item.game_class for o in self.stickers if o is not None]
            black += [f.item.game_class for f in player.frozen_stickers if f is not None]
            black += [s.game_class for s in player.stickers_list(for_comparison=True) if s.is_foil]
        else:
            black = [s.game_class for s in player.stickers_list(for_comparison=True) if s.times_upgraded >= max_upgrade_count(player, s)]
            black += [o.item.game_class for o in self.stickers if o is not None]
            black += [f.item.game_class for f in player.frozen_stickers if f is not None]
        black += list(getattr(run, "archetype_excluded_types", ()))
        black += list(run.embargoed)
        black = [b for b in black if b != "Frankenstein"]
        if first_shop:
            it = build_biased_sticker(rng, player, black, rarity="Common", bias_for_build=bias)
            self.stickers[k] = self._offer(it, first_discount=True)
            return
        it = build_biased_sticker(rng, player, black, bias_for_build=bias)
        if it is not None and player.pin is not None and player.pin.game_class == "DepartmentStore":
            for _ in range(player.pin.var(0) - 1):
                it.upgrade(0, rng=rng, player=player)
        offer = self._offer(it, free=free)
        if offer is not None:
            offer.item.is_foil = foil
        self.stickers[k] = offer

    def _gen_stamp(self, k: int, first_shop: bool, free: bool) -> None:
        player, run, rng = self.player, self.player.run, self.rng
        if run.challenge_is("Antiphilatelist") or run.challenge_is("InTheBeginning"):
            return
        cur = self.stamps[k]
        if cur is not None and cur.frozen:
            return
        black = [s.game_class for s in player.stamps_list(for_comparison=True)]
        black += [o.item.game_class for o in self.stamps if o is not None]
        black += [f.item.game_class for f in player.frozen_stamps if f is not None]
        black += list(getattr(run, "archetype_excluded_types", ()))
        black += list(run.embargoed)
        it = build_biased_stamp(rng, player, black, rarity="Common" if first_shop else None)
        self.stamps[k] = self._offer(it, first_discount=first_shop, free=free and not first_shop)

    def _gen_tile(self, k: int) -> None:
        """``GenerateTileInStock`` / ``GenerateScatteredItemTilesInStock``."""
        player, rng = self.player, self.rng
        forever = bool(player.unpacked_of("Whiskey"))
        if player.unpacked_of("DeliveryTruck"):
            t = Tile()
            it = random_scattered_item(rng, player)
            self._recolour(it)
            t.set_forever(forever)
            t.set_item(it)
            t.tile_type = random_tile_type(rng, player)
            if rng.range(0, 10) == 0:
                t.set_suit(C.random_card_suit(rng))
        else:
            t = shop_weighted_random_tile(rng, player)
            t.set_forever(forever)
        self.tiles[k] = TileInStock(t, TILE_COSTS[t.tile_type])

    # -- events from items -----------------------------------------------------------

    def _on_item_event(self, kind: str) -> bool:
        if kind == "repopulate":
            # RepopulateShopItems: the restock price only. Item prices follow UpdateCosts, after
            # the purchase is paid (Blessing of the Shopkeeper costs its listed price).
            self.reroll_deduction = 1 if self.player.unpacked_of("FriedShrimp") else 0
        elif kind == "foil":
            self.foil_percent = 5 if self.player.unpacked_of("FortuneCookie") else 0
        elif kind == "volcano":
            for o in self.stickers + self.stamps:
                if o is not None:
                    o.frozen = False
            self.player.frozen_stickers = [None] * 4
            self.player.frozen_stamps = [None] * 2
        return True

    def update_costs(self) -> None:
        for o in self.stickers + self.stamps:
            if o is not None:
                o.reset_cost(self.player)

    def _reset_first_discounts(self) -> None:
        for o in self.stickers + self.stamps:
            if o is not None and (o.first_discount or o.free):
                o.reset_cost(self.player)
                o.first_discount = False
                o.free = False

    def after_sell(self) -> None:
        self.foil_percent = 5 if self.player.unpacked_of("FortuneCookie") else 0
        self.update_costs()
        self.reroll_deduction = 1 if self.player.unpacked_of("FriedShrimp") else 0

    # -- actions ------------------------------------------------------------------

    def _owned_or_stitched(self, cls: str) -> bool:
        player = self.player
        if any(i.game_class == cls for i in player.all_items(for_comparison=True)):
            return True
        for fr in player.stickers_list(for_comparison=True):
            if fr.game_class == "Frankenstein" and any(s.game_class == cls for s in fr.stitched[:2]):
                return True
        return False

    def slots_hidden(self, kind: str) -> bool:
        """``ShopController``: Masochist / In The Beginning hide the sticker slots and
        Antiphilatelist / In The Beginning the stamp slots (an offer generated there, such as
        the first-shop character starter sticker, can't be clicked)."""
        run = self.player.run
        if kind == "sticker":
            return run.challenge_is("Masochist") or run.challenge_is("InTheBeginning")
        return run.challenge_is("Antiphilatelist") or run.challenge_is("InTheBeginning")

    def affordable(self, offer: ItemInStock) -> bool:
        if colour_cash_mode(self.player):
            # an unknown (empty) cost is not a free offer
            return bool(offer.colour_cost) and self.player.can_afford_colours(offer.colour_cost)
        return offer.cost <= self.player.money

    def can_feed_hippo(self, kind: str, index: int) -> bool:
        """Hippo button: shown on food offers (stickers and stamps) while a Hungry Hippo is
        held; the first-item discount does not cover it."""
        stock = self.stickers if kind == "sticker" else self.stamps
        if not (0 <= index < len(stock)) or stock[index] is None or self.slots_hidden(kind):
            return False
        offer = stock[index]
        if not offer.item.is_food or not any(i.game_class == "HungryHippo" for i in self.player.all_items(for_comparison=True)):
            return False
        return self.affordable(offer) or self.angel_available()

    def can_buy(self, kind: str, index: int) -> bool:
        stock = self.stickers if kind == "sticker" else self.stamps
        if not (0 <= index < len(stock)) or stock[index] is None or self.slots_hidden(kind):
            return False
        offer = stock[index]
        player = self.player
        affordable = self.affordable(offer) or self.angel_available()
        if not affordable and not offer.first_discount:
            return False
        if kind == "stamp":
            if len(player.stamps_list(for_comparison=True)) >= 5 or None not in player.stamps:
                return False
            return not any(s.game_class == offer.item.game_class for s in player.stamps_list(for_comparison=True))
        owned = self._owned_or_stitched(offer.item.game_class)
        if len(player.stickers_list(for_comparison=True)) >= 5 and not owned:
            return False
        if owned and not affordable:  # the UPGRADE button ignores the first-item discount
            return False
        targets = self._upgrade_targets(offer.item)
        if any(t.times_upgraded >= max_upgrade_count(player, t) for t in targets):
            return False
        if not targets and None not in player.stickers:
            return False
        return True

    def _upgrade_targets(self, item: Item) -> list[Item]:
        player = self.player
        out = [s for s in player.stickers_list(for_comparison=True) if s.game_class == item.game_class]
        for fr in player.stickers_list(for_comparison=True):
            if fr.game_class == "Frankenstein" and any(s.game_class == item.game_class for s in fr.stitched[:2]):
                out.append(fr)
        return out

    def buy(self, kind: str, index: int, *, hippo: bool = False) -> bool:
        """``OnItemBuyButtonClicked`` / ``OnHippoButtonClicked``."""
        if not (self.can_feed_hippo(kind, index) if hippo else self.can_buy(kind, index)):
            return False
        self.free_item_active = False
        stock = self.stickers if kind == "sticker" else self.stamps
        offer = stock[index]
        assert offer is not None
        if kind == "stamp" and not hippo:
            ok = self._buy_stamp(index, offer)
        else:
            ok = self._buy_sticker(kind, index, offer, hippo)
        self._reset_first_discounts()
        self.update_costs()
        if ok and self.player.unpacked_of("EfficientRecycler"):
            self._restock_counters(hippo)
            self._generate(False, is_reroll=True, free=self.angel_available())
        return ok

    def _pay(self, offer: ItemInStock, target: Item, *, new: bool, angel: bool) -> None:
        player = self.player
        if angel:
            self.used_angel = True
            target.money_invested.append(0)
        elif not offer.first_discount:
            if colour_cash_mode(player):
                target.invest_colours(player.subtract_colour_cash(offer.colour_cost))
            else:
                player.change_money(-offer.cost)
                target.money_invested.append(offer.cost)
            if new:
                target.purchased_this_shop = True
        elif new:  # on an upgrade the game books this 0 on the discarded offer, not the held copy
            target.money_invested.append(0)

    def _buy_stamp(self, index: int, offer: ItemInStock) -> bool:
        player = self.player
        if None not in player.stamps:
            return False
        if any(s.game_class == offer.item.game_class for s in player.stamps_list(for_comparison=True)):
            return False
        angel = self.angel_available()  # read before the stamp (Future Funds itself) is added
        player.add_item(offer.item, self.rng)
        _raise_bargain_price(player)
        self._pay(offer, offer.item, new=True, angel=angel)
        player.frozen_stamps[index] = None
        self.stamps[index] = None
        if player.run.challenge_is("DecisionParalysis"):
            self._gen_stamp(index, False, False)
        return True

    def _buy_sticker(self, kind: str, index: int, offer: ItemInStock, hippo: bool) -> bool:
        """``BuySticker``; ``hippo`` feeds the offer (sticker or stamp) to the Hungry Hippo."""
        player = self.player
        item = offer.item
        if hippo:
            hh = make_item("HungryHippo")
            hh.is_foil = item.is_foil
            item = hh
        if item.is_foil:
            held = next((s for s in player.stickers_list(for_comparison=True) if s.game_class == item.game_class), None)
            if held is not None:
                held.is_foil = True
        targets = self._upgrade_targets(item)
        if any(t.times_upgraded >= max_upgrade_count(player, t, hippo) for t in targets):
            return False
        if not targets and None not in player.stickers:
            return False
        if targets:
            tgt = targets[0]
            # the offer's level in upgrades (Department Store offers); a stamp feeds one
            for _ in range(offer.item.level(0) if offer.item.components else 1):
                tgt.upgrade(0, rng=self.rng, player=player)
                tgt.times_upgraded += 1
            if item.is_foil and tgt.game_class == "Frankenstein":
                tgt.is_foil = True
        else:
            tgt = item
            player.add_item(item, self.rng)
        _raise_bargain_price(player)
        self._pay(offer, tgt, new=not targets, angel=self.angel_available())
        if kind == "stamp":
            player.frozen_stamps[index] = None
            self.stamps[index] = None
        else:
            player.frozen_stickers[index] = None
            self.stickers[index] = None
        if player.run.challenge_is("DecisionParalysis"):
            self._gen_sticker(index, False, False)
        return True

    def _restock_hooks(self, for_comparison: bool = False) -> None:
        """What every restock runs before the new stock: Rollercoaster, Lollipop, Snail, then
        the frozen Zodiac offers' ``MakeRerollCheck``."""
        player = self.player
        from cursed_words_solver.sim.game.encounter import rollercoaster_check

        for _ in player.unpacked_of("Rollercoaster"):
            rollercoaster_check(player, self.rng)
        for pop in player.unpacked_of("Lollipop", for_comparison=for_comparison):
            pop.fields["Bonus"] = int(pop.fields.get("Bonus", 0)) + pop.var(0)
        for snail in player.unpacked_of("Snail", for_comparison=for_comparison):
            snail.fields["RerollCount"] = int(snail.fields.get("RerollCount", 0)) + 1
        for frozen, classes in ((player.frozen_stickers, _REROLL_CHECK_STICKERS),
                                (player.frozen_stamps, _REROLL_CHECK_STAMPS)):
            for f in frozen:
                if f is not None and f.item.game_class in classes:
                    f.item.make_reroll_check(player, self.rng)

    def _count_restock(self) -> None:
        self.reroll_count += 1
        for skate in self.player.unpacked_of("RollerSkate"):
            skate.fields["PreviousShopRestockCount"] = self.reroll_count

    def _restock_counters(self, hippo: bool) -> None:
        """Efficient Recycler's free restock after a purchase."""
        self._restock_hooks(for_comparison=not hippo)
        self._count_restock()

    def can_reroll(self) -> bool:
        payable = bool(self.player.colour_cash) if colour_cash_mode(self.player) else self.player.money >= self.reroll_cost
        return payable and not self.player.run.challenge_is("DecisionParalysis")

    def reroll(self) -> bool:
        """``OnRerollButtonClickedCallback``."""
        if not self.can_reroll():
            return False
        self.free_item_active = False
        player = self.player
        self._restock_hooks()
        if colour_cash_mode(player):
            player.subtract_colour_cash([C.NORMAL])
        else:
            player.change_money(-self.reroll_cost)
        self.reroll_price = 1 if self.is_meg else self.reroll_price + 1
        self._count_restock()
        self._generate(False, is_reroll=True, free=self.angel_available())
        self.reroll_deduction = 1 if player.unpacked_of("FriedShrimp") else 0
        return True

    def toggle_freeze(self, kind: str, index: int) -> bool:
        stock = self.stickers if kind == "sticker" else self.stamps
        frozen = self.player.frozen_stickers if kind == "sticker" else self.player.frozen_stamps
        if not (0 <= index < len(stock)) or stock[index] is None or self.slots_hidden(kind):
            return False
        if self.player.unpacked_of("NewEruptingVolcano"):  # its freeze buttons are hidden
            return False
        offer = stock[index]
        offer.frozen = not offer.frozen
        frozen[index] = offer if frozen[index] is None else None
        return True

    def can_buy_tile(self, index: int) -> bool:
        offer = self.tiles[index] if 0 <= index < 2 else None
        player = self.player
        if offer is None or offer.bought:
            return False
        if not (player.can_afford_colours(offer.colour_cost()) if colour_cash_mode(player)
                else player.money >= offer.get_price(player)):
            return False
        n = len(player.tiles())
        return n < player.consumable_capacity()

    def buy_tile(self, index: int) -> bool:
        if not self.can_buy_tile(index):
            return False
        offer = self.tiles[index]
        player = self.player
        if None not in player.consumables:
            return False
        player.add_tile(offer.tile)
        if colour_cash_mode(player):
            player.subtract_colour_cash(offer.colour_cost())
        else:
            player.change_money(-offer.get_price(player))
        if player.run.challenge_is("DecisionParalysis"):
            self._gen_tile(index)
        else:
            offer.bought = True
        return True

    def sell(self, item: Item) -> int | None:
        return sell_item(self.player, item, self.rng, shop=self)

    def leave(self) -> None:
        """``OnLeaveShopButtonClickedCallback``."""
        player = self.player
        for skate in player.unpacked_of("RollerSkate"):
            skate.fields["PreviousShopRestockCount"] = self.reroll_count
        for _ in player.unpacked_of("SurpriseDelivery"):
            owned = {s.game_class for s in player.stickers_list(for_comparison=True)}
            pool = [c for c in available_stickers(player) if c not in owned and rarity_of(c) == "Common"]
            if pool:
                player.add_item(create_item(pool[self.rng.range(0, len(pool))], player, self.rng), self.rng)
        for f in player.frozen_stamps:
            if f is not None and f.item.game_class == "ShavedIce":
                f.item.fields["Freezes"] = int(f.item.fields.get("Freezes", 0)) + 1
        if self.is_meg and self._meg_frozen is not None:
            player.frozen_stickers, player.frozen_stamps = self._meg_frozen
        for it in player.all_items():
            it.purchased_this_shop = False
        player._shop_listener = None
        self.left = True

    # -- observation ------------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        p = self.player
        return {
            "stickers": [None if o is None else {"cls": o.item.game_class, "cost": self.offer_cost(o), "foil": o.item.is_foil, "frozen": o.frozen} for o in self.stickers],
            "stamps": [None if o is None else {"cls": o.item.game_class, "cost": self.offer_cost(o), "frozen": o.frozen} for o in self.stamps],
            "tiles": [None if o is None or o.bought else {"tile": o.tile.srep(), "type": o.tile.tile_type, "cost": o.get_price(p)} for o in self.tiles],
            "reroll_cost": self.reroll_cost,
            "money": p.money,
            **({"colour_cash": list(p.colour_cash),
                "colour_costs": [None if o is None else list(o.colour_cost) for o in self.stickers + self.stamps]}
               if colour_cash_mode(p) else {}),
        }
