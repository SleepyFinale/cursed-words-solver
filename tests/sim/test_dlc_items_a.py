"""DLC batch B5 part A: the item base class, the changed pre-DLC classes, and the hooks of the
Dice, Dominoes, Wires, Brackets and Lowercase items (``_decompiled/dlc``, v5.17).

Needs batches B1 (catalog), B2 (glyphs, scatter) and B4 (pools)."""

from __future__ import annotations

import random
from collections import Counter

import pytest

glyphs = pytest.importorskip("cursed_words_solver.sim.game.glyphs")

from cursed_words_solver.sim.game import core as C  # noqa: E402
from cursed_words_solver.sim.game import grid_util as GU  # noqa: E402
from cursed_words_solver.sim.game import items as I  # noqa: E402
from cursed_words_solver.sim.game import items_dlc_a as A  # noqa: E402
from cursed_words_solver.sim.game.challenges import ChallengeRun  # noqa: E402
from cursed_words_solver.sim.game.core import GridData, Rng, Tile, adjacent_tiles  # noqa: E402
from cursed_words_solver.sim.game.items import make_item  # noqa: E402
from cursed_words_solver.sim.game.player import HistoricWord, Player  # noqa: E402

SEEDS = range(25)


def _player(*items, pin=None) -> Player:
    p = Player("WetDennis", 0)
    p.pin = pin
    for it in items:
        it = make_item(it) if isinstance(it, str) else it
        slots = p.stickers if it.is_sticker else p.stamps
        slots[slots.index(None)] = it
    return p


def _grid(width=5, height=5, letter="a", **kw) -> GridData:
    return GridData(width=width, height=height,
                    tiles=[Tile(x=x, y=y, letter=letter, **kw) for y in range(height) for x in range(width)])


def _ctx(p: Player, seed=1, grid=None, **kw) -> GU.GenCtx:
    kw.setdefault("previous_words", [])
    return GU.GenCtx(player=p, rng=Rng(seed), grid=grid or _grid(), grid_number=1, number_of_grids=4,
                     word_source=lambda n: "cat", **kw)


def _run(cls: str, seed=1, *, level=1, grid=None, player=None, **kw) -> tuple[GU.GenCtx, I.Item]:
    it = make_item(cls)
    for _ in range(level - 1):
        it.upgrade(0)
    g = _ctx(player or _player(it), seed, grid, **kw)
    it.start_of_grid(g)
    return g, it


def _of(g, glyph: str) -> list[Tile]:
    return [t for t in g.grid.available() if t.get_glyph() == glyph]


def _changed(g) -> list[Tile]:
    return [t for t in g.grid.available()
            if t.get_glyph() != C.G_LETTER or t.tile_type != C.NORMAL or t.letter != "a" or t.lowercase]


def _pips(g) -> list[int]:
    return [glyphs.dice_pips(t.letter) for t in _of(g, C.G_DICE)]


def _sides(g) -> list[tuple[int, int]]:
    return [tuple(glyphs.domino_values(t.letter)) for t in _of(g, C.G_DOMINO)]


def _state(g) -> list[tuple]:
    return [(t.get_glyph(), t.letter, t.number, t.tile_type, t.lowercase, t.value_modifier,
             t.item.game_class if t.item else None) for t in g.grid.tiles]


def _put(grid: GridData, x: int, y: int, how: str, *args) -> Tile:
    t = grid.tile_at(x, y) if hasattr(grid, "tile_at") else next(t for t in grid.tiles if (t.x, t.y) == (x, y))
    getattr(t, how)(*args)
    return t


# ---------------------------------------------------------------- Dice


@pytest.mark.parametrize("level", (1, 2, 4))
def test_eureka_lemon_adds_up(level):
    kinds = Counter()
    for seed in SEEDS:
        g, it = _run("EurekaLemon", seed, level=level)
        dominoes = [a + b for a, b in _sides(g)]
        assert sum(_pips(g)) + sum(dominoes) == it.var(0)
        kinds.update(dice=len(_pips(g)), dominoes=len(dominoes))
    assert kinds["dice"] and kinds["dominoes"]


def test_eureka_lemon_without_the_dice_archetype():
    for seed in SEEDS:
        p = _player()
        p.run.excluded_archetypes = ["Dice"]
        g, _ = _run("EurekaLemon", seed, player=p)
        assert not _pips(g) and sum(a + b for a, b in _sides(g)) == 6


def test_plain_dice_items():
    g, it = _run("Football", level=2)
    assert _pips(g) == [1] * it.var(0) and {t.tile_type for t in _of(g, C.G_DICE)} == {C.VOID}
    g, it = _run("SkiBoots", level=2)
    assert sorted(_pips(g)) == [1, 2, 3]
    g, it = _run("SkiBoots", level=5)
    assert sorted(_pips(g)) == [1, 2, 3, 4, 5, 6] and {t.tile_type for t in _of(g, C.G_DICE)} == {C.BLUE}


def test_strawberry():
    seen = set()
    for seed in range(40):
        pips = _pips(_run("Strawberry", seed)[0])
        assert pips == [len(pips)] * len(pips)
        seen.add(len(pips))
    assert seen == {1, 2, 3}
    assert _pips(_run("Strawberry", level=8)[0]) == [6] * 8


def test_scared_to_look_stops_at_a_six():
    for seed in SEEDS:
        g, _ = _run("ScaredToLook", seed, grid=_grid(8, 8))
        pips = _pips(g)
        assert pips.count(6) == 1 or (6 not in pips and len(pips) == 25)


def test_fingers_crossed_and_rock_climber():
    from cursed_words_solver.sim.game import pools

    counts = set()
    for seed in SEEDS:
        g, _ = _run("FingersCrossed", seed)
        items = [t.item.game_class for t in _of(g, C.G_ITEM)]
        assert set(items) <= set(pools.scatter_pool("DiceItems"))
        counts.add(len(items))
    assert min(counts) >= 1 and max(counts) == 6
    grid = _grid()
    for x in range(5):
        _put(grid, x, 0, "set_dice", x + 1)
    g, _ = _run("RockClimber", grid=grid)
    assert sorted(_pips(g)) == [2, 3, 4, 5, 6]


def test_yin_yang_compares_with_the_rerolled_grid():
    for before, want in ((3, 115), (9, 100), (12, 85)):
        it = make_item("YinYang")
        grid = _grid()
        _put(grid, 0, 0, "set_dice", 4)
        _put(grid, 1, 0, "set_domino", glyphs.domino_by_values(Rng(1), 2, 3))
        g = _ctx(_player(it), grid=grid)
        it.fields["PreviousPipCount"] = before
        it.final_start_of_grid(g)
        assert it.fields["Multiplier"] == 100
        g.is_reroll = True
        it.final_start_of_grid(g)
        assert it.fields["Multiplier"] == want


def test_counters_start_like_the_game():
    want = {
        "Racehorse": {"AccumulatedValue": 0, "RemainingRerolls": 1}, "WheelOfFortune": {"BreakChance": 1, "Broken": False},
        "YinYang": {"PreviousPipCount": 0, "Multiplier": 100}, "DeadBattery": {"StoredWireCount": 0},
        "Basket": {"Score": 0}, "LifeBelt": {"EmptyPairsSubmitted": 0},
    }
    for cls, fields in want.items():
        assert make_item(cls).fields == fields
    horse = make_item("Racehorse")
    horse.upgrade(0)
    horse.start_of_encounter(_player(horse), Rng(1))
    assert horse.fields["RemainingRerolls"] == horse.var(0) == 2


# ---------------------------------------------------------------- Dominoes


def test_dominoes_with_a_given_side():
    for cls, side, colour in (("BulletTrain", 1, C.BLUE), ("Cookie", 0, C.NORMAL)):
        for seed in SEEDS:
            g, it = _run(cls, seed, level=2)
            assert len(_sides(g)) == it.var(0) == 3 and all(side in s for s in _sides(g))
            assert {t.tile_type for t in _of(g, C.G_DOMINO)} == {colour}
    for seed in SEEDS:
        g, it = _run("CrossedFlags", seed, level=3)
        assert len(_sides(g)) == 3 and all(a == b for a, b in _sides(g))
        g, _ = _run("Motorcycle", seed)
        assert len(_sides(g)) == 3 and all(6 <= a + b <= 12 for a, b in _sides(g))


def test_bubbles_puts_an_item_next_to_each_domino():
    for seed in SEEDS:
        g, _ = _run("Bubbles", seed)
        (domino,), (item,) = _of(g, C.G_DOMINO), _of(g, C.G_ITEM)
        assert 0 in glyphs.domino_values(domino.letter)
        assert max(abs(domino.x - item.x), abs(domino.y - item.y)) == 1


def test_squid_and_teddy_bear():
    g, it = _run("Squid")
    assert Counter(t.tile_type for t in _of(g, C.G_DOMINO)) == Counter(it.relevant_colours)
    for seed in SEEDS:
        grid = _grid()
        for x, (a, b) in enumerate(((3, 5), (0, 4), (6, 6))):
            _put(grid, x, 0, "set_domino", glyphs.domino_by_values(Rng(1), a, b))
        g, _ = _run("TeddyBear", seed, grid=grid)
        got = [sorted(s) for s in _sides(g)]
        assert got[0] in ([0, 3], [0, 5]) and got[1:] == [[0, 4], [0, 6]]


def test_race_car():
    glyph_seen, sides = set(), set()
    for seed in SEEDS:
        grid = _grid(letter="q", lowercase=True)
        _put(grid, 2, 2, "set_domino", glyphs.domino_by_values(Rng(1), 0, 5))
        next(t for t in grid.tiles if (t.x, t.y) == (1, 1)).lowercase = False  # the only wanted neighbour
        g, _ = _run("RaceCar", seed, grid=grid)
        t = next(t for t in g.grid.tiles if (t.x, t.y) == (1, 1))
        assert t.get_glyph() in (C.G_DICE, C.G_NUMBER)
        glyph_seen.add(t.get_glyph())
        sides.add(glyphs.dice_pips(t.letter) if t.get_glyph() == C.G_DICE else t.number)
    assert glyph_seen == {C.G_DICE, C.G_NUMBER} and sides == {5}  # never the empty side


def test_tube_chain_matches():
    for seed in SEEDS:
        g, it = _run("Tube", seed, level=3)
        dominoes = _of(g, C.G_DOMINO)
        assert len(dominoes) == it.var(0)
        assert {t.tile_type for t in dominoes} == {it.relevant_colours[0]}

        def ordered(chain, rest, open_side):
            if not rest:
                return True
            for t in rest:
                near = not chain or max(abs(t.x - chain[-1].x), abs(t.y - chain[-1].y)) == 1
                a, b = glyphs.domino_values(t.letter)
                for enter, leave in ((a, b), (b, a)):
                    if near and open_side in (None, enter):
                        if ordered(chain + [t], [r for r in rest if r is not t], leave):
                            return True
            return False

        assert ordered([], dominoes, None)


# ---------------------------------------------------------------- the chain shared with Ten-pin Bowling


def _literal_chain(g, available, length):
    """``GetAdjacentTiles`` / ``GetTileAdjacentToList``, transcribed."""

    def extend(lst, avail, desired):
        ids = {id(t) for t in lst}
        av = {id(t) for t in avail}
        near = [t for t in GU.shuffle(g.rng, adjacent_tiles(g.grid, lst[0].x, lst[0].y, g.player))
                if id(t) in av and id(t) not in ids]
        if near:
            new = [near[0]] + lst
            return new if len(new) == desired else extend(new, [t for t in avail if t is not near[0]], desired)
        adj = adjacent_tiles(g.grid, lst[-1].x, lst[-1].y, g.player)
        source = [t for t in adj if id(t) in av]
        GU.shuffle(g.rng, adj)
        source = [t for t in source if id(t) not in ids]
        if source:
            new = lst + [source[0]]
            return new if len(new) == desired else extend(new, [t for t in avail if t is not source[0]], desired)
        return None

    found, num = None, length
    while num > 0 and found is None:
        for t in available:
            if found is not None:
                break
            found = extend([t], available, num)
        num -= 1
    return found or []


def test_chain_draws_like_the_game():
    for seed in range(60):
        pyrng = random.Random(seed)
        grid = _grid(4, 4)
        available = [t for t in grid.tiles if pyrng.random() < pyrng.choice((0.2, 0.5, 0.9))]
        pyrng.shuffle(available)
        length = pyrng.randint(1, 7)
        a, b = _ctx(_player(), seed, grid), _ctx(_player(), seed, grid)
        got, want = I.adjacent_chain(a, available, length), _literal_chain(b, available, length)
        assert [(t.x, t.y) for t in got] == [(t.x, t.y) for t in want]
        assert a.rng.range(0, 10**6) == b.rng.range(0, 10**6)


# ---------------------------------------------------------------- Wires


def test_wire_items():
    g, it = _run("Satellite")
    assert Counter(t.letter for t in _of(g, C.G_WIRE)) == Counter([glyphs.L_WIRE, glyphs.I_WIRE, glyphs.T_WIRE])
    assert {t.tile_type for t in _of(g, C.G_WIRE)} == {C.BLUE}
    for seed in SEEDS:
        g, it = _run("ElectricPlug", seed, level=2)
        wires = _of(g, C.G_WIRE)
        assert len(wires) == 4 and all(t.x in (0, 4) or t.y in (0, 4) for t in wires)
        g, it = _run("Screwdriver", seed, level=2)
        assert len(_of(g, C.G_WIRE)) == it.var(0) == 3
        g, it = _run("Headphones", seed, level=2)
        assert all(n % 2 == 0 for n in Counter(t.item.game_class for t in _of(g, C.G_ITEM)).values())
        assert len({id(t.item) for t in _of(g, C.G_ITEM)}) == 4


def test_a_chain_of_one_gives_up():
    """``GetTileAdjacentToList`` checks the length only after adding a second tile."""
    g = _ctx(_player())
    assert I.adjacent_chain(g, g.grid.available(), 1) == []
    assert len(I.adjacent_chain(g, g.grid.available(), 2)) == 2


def test_dead_battery_nat_h1_and_trusty_wrench():
    it = make_item("DeadBattery")
    g = _ctx(_player(it))
    it.start_of_grid(g)
    assert not _changed(g)
    it.fields["StoredWireCount"] = 3
    it.start_of_grid(g)
    assert len(_of(g, C.G_WIRE)) == 3
    make_item("TrustyWrench").start_of_grid(g)
    assert {t.letter for t in _of(g, C.G_WIRE)} == {glyphs.T_WIRE}

    grid = _grid()
    for x, ch in enumerate("lit"):
        _put(grid, x, 0, "set_glyph", C.G_LETTER)
        grid.tiles[x].letter = ch
        _put(grid, x, 1, "set_lowercase", ch)
    g, _ = _run("NatH1", grid=grid)
    assert [t.letter for t in grid.tiles[:3]] == [glyphs.L_WIRE, glyphs.I_WIRE, glyphs.T_WIRE]
    # A lowercase l is spelt "<lower:l>" in the game, so it stays; i and t turn.
    assert [t.get_glyph() for t in grid.tiles[5:8]] == [C.G_LETTER, C.G_WIRE, C.G_WIRE]


# ---------------------------------------------------------------- Brackets


def test_bactrian_camel_and_double_vision():
    g, _ = _run("BactrianCamel")
    assert all(t.letter == {0: "(", 4: ")"}.get(t.x, "a") for t in g.grid.tiles)
    make_item("DoubleVision").start_of_grid(g)
    make_item("DoubleVision").start_of_grid(g)
    assert all(t.letter == {0: "((", 4: "))"}.get(t.x, "a") for t in g.grid.tiles)


def test_brackets_alternate():
    g, it = _run("WiltedFlower", level=2)
    assert Counter(t.letter for t in _of(g, C.G_BRACKET)) == {"(": 2, ")": 2}
    assert {t.tile_type for t in _of(g, C.G_BRACKET)} == {C.RED}
    g, it = _run("Lotus", level=2)
    assert Counter(t.letter for t in _of(g, C.G_BRACKET)) == {"((": 2, "))": 1}


def test_bleached_brackets_clear_the_tile_colour():
    it = make_item("WiltedFlower")
    it.relevant_colours = [C.NORMAL]
    g = _ctx(_player(it), grid=_grid(tile_type=C.BLUE))
    it.start_of_grid(g)
    assert {t.tile_type for t in _of(g, C.G_BRACKET)} == {C.NORMAL}
    g, _ = _run("Lotus", grid=_grid(tile_type=C.BLUE))
    assert {t.tile_type for t in _of(g, C.G_BRACKET)} == {C.BLUE}


def test_bouquet_colours_differ():
    for seed in SEEDS:
        p = _player()
        p.run.available_colours = [C.RED, C.BLUE]
        g, it = _run("Bouquet", seed, level=2, player=p)
        colours = [t.tile_type for t in _of(g, C.G_BRACKET)]
        assert len(colours) == len(set(colours)) == 3 and {C.RED, C.BLUE} < set(colours)
        assert len(p.run.available_colours) == 3


def test_basket_fixes_every_bracket_value():
    grid = _grid()
    for x, colour in enumerate((C.NORMAL, C.RED, C.PURPLE, C.VOID)):
        t = _put(grid, x, 0, "set_bracket", "(")
        t.tile_type, t.value_modifier = colour, 7
    it = make_item("Basket")
    it.fields["Score"] = 20
    g = _ctx(_player(it), grid=grid)
    it.start_of_grid(g)
    assert [t.get_value(g.player) for t in grid.tiles[:4]] == [20, 20, 20, -20]


def test_bowl_and_spoon_dolphin_programmer():
    from cursed_words_solver.sim.game import pools

    g, _ = _run("WiltedFlower", level=3)
    for t in _of(g, C.G_BRACKET)[:1]:
        t.set_glyph(C.G_LETTER)
    make_item("BowlAndSpoon").start_of_grid(g)
    items = [t.item.game_class for t in _of(g, C.G_ITEM)]
    assert len(items) == 2 and set(items) <= set(pools.scatter_pool("BracketsItems"))
    for seed in SEEDS:
        g, _ = _run("Dolphin", seed)
        (b,), (blank,) = _of(g, C.G_BRACKET), _of(g, C.G_BLANK)
        assert b.tile_type == C.BLUE and max(abs(b.x - blank.x), abs(b.y - blank.y)) == 1
    g, _ = _run("Programmer")
    assert [t.letter for t in g.rack if t] == ["("] and not _changed(g)


# ---------------------------------------------------------------- Lowercase


def test_lowercase_items():
    g, it = _run("Crayon", level=2)
    low = [t for t in g.grid.tiles if t.is_lowercase_letter()]
    assert sorted(t.letter for t in low) == list("abcd") and {t.tile_type for t in low} == {C.RED}
    g, it = _run("Peanuts")
    assert sum(t.is_lowercase_letter() for t in g.grid.tiles) == 3
    g, _ = _run("Surfer")
    assert {(t.x, t.y) for t in g.grid.tiles if t.is_lowercase_letter()} == {(x, 2) for x in range(5)}
    assert all(t.tile_type == C.BLUE for t in g.grid.tiles if t.y == 2)
    assert not _changed(_run("Surfer", grid=_grid(5, 4))[0])


def test_juggler_copies_the_rack():
    rack = [None] * 10
    rack[0] = Tile(letter="z", tile_type=C.RED, value_modifier=4, already_on_rack=True)
    rack[1] = Tile()
    rack[1].set_bracket("(")
    rack[2] = Tile(letter="k")
    g, _ = _run("Juggler", rack=rack)
    got = {t.letter: t for t in g.grid.tiles if t.lowercase}
    assert set(got) == {"z", "k"}
    assert got["z"].tile_type == C.RED and got["z"].value_modifier == 4
    assert all(t.was_consumable and not t.already_on_rack for t in got.values())
    assert rack[0].letter == "z" and not rack[0].lowercase


# ---------------------------------------------------------------- every class


def _part_a() -> list[str]:
    return sorted(k.game_class for k in vars(A).values()
                  if isinstance(k, type) and issubclass(k, I.Item) and k is not I.Item)


@pytest.mark.parametrize("cls", _part_a())
def test_seeded_start_of_grid(cls):
    """Same seed, same grid; a full grid (nothing left to scatter on) does not crash."""
    assert type(make_item(cls)) is not I.Item and I.catalog_rows()[cls]
    for seed in range(5):
        a, _ = _run(cls, seed, level=2 if make_item(cls).components else 1)
        b, _ = _run(cls, seed, level=2 if make_item(cls).components else 1)
        assert _state(a) == _state(b)
        assert a.rng.range(0, 10**6) == b.rng.range(0, 10**6)
    full = _grid()
    for t in full.tiles:
        t.set_glyph(C.G_BLANK)
        t.tile_type = C.RED
    _run(cls, grid=full)
    empty = _grid()
    for t in empty.tiles:
        t.destroyed = True
    _run(cls, grid=empty)


# ---------------------------------------------------------------- the base class


def test_sell_value_and_the_receipt():
    it = make_item("Cookie")
    it.money_invested = [9, 7, 5]
    assert it.sell_value(_player(it)) == 4 + 1 + 1
    assert it.sell_value(_player(it, "Receipt")) == 21
    it.purchased_this_shop = True
    assert it.sell_value(_player(it, "Receipt")) == 6


def test_get_cost():
    p, it = _player(), make_item("Cookie")
    it.base_cost = 9
    assert it.get_cost(p) == 9
    it.upgrade(0)
    assert it.get_cost(p) == 14  # + (9 + 1) // 2
    it.discount = 3
    assert it.get_cost(p) == 11
    assert it.get_cost(_player("Avocado")) == 22
    it.discount = 50
    assert it.get_cost(_player("Avocado")) == 0
    red = make_item("WiltedFlower")
    red.base_cost = 6
    assert red.get_cost(_player("NorthernCardinal")) == 2
    blue = make_item("BulletTrain")
    blue.base_cost = 6
    assert blue.get_cost(_player("NorthernCardinal")) == 6


def test_bargain_hunter_price():
    p, it = _player(), make_item("Cookie")
    quest = ChallengeRun(game_class="DLCMegUnlock")
    quest.purchase_price = 7
    p.run.challenge, p.run.active_challenges = quest, [quest]
    it.base_cost = 99
    assert it.get_cost(p) == 7
    it.upgrade(0)
    assert it.get_cost(p) == 11


def test_bleach_and_glitch():
    held, offer = make_item("Squid"), make_item("Squid")
    offer.bleach_relevant_colours(_player())
    assert offer.relevant_colours == [C.NORMAL] * 2
    offer.glitch_relevant_colours(_player())
    assert offer.relevant_colours == [C.GLITCH] * 2
    held.relevant_colours = [C.PINK, C.GOLD]
    offer.bleach_relevant_colours(_player(held))
    assert offer.relevant_colours == [C.PINK, C.GOLD] and offer.relevant_colours is not held.relevant_colours
    offer.glitch_relevant_colours(_player(held))
    assert offer.relevant_colours == [C.GLITCH] * 2  # only stickers copy the held one here
    held = make_item("Tube")
    held.relevant_colours = [C.PINK]
    offer = make_item("Tube")
    offer.glitch_relevant_colours(_player(held))
    assert offer.relevant_colours == [C.PINK]


def test_colour_cash_fields():
    it = make_item("Cookie")
    it.invest_colours([C.RED, C.BLUE, C.RED])
    assert it.colour_cash_sell_value() == [C.RED]
    copy = it.create_independent_copy()
    copy.colours_invested.append(C.PINK)
    assert len(it.colours_invested) == 3
    pad = make_item("StickerPadlock")
    assert pad.sell_colour_cost == [C.NORMAL] * 3
    pad.upgrade(0)
    assert len(pad.sell_colour_cost) == 4
    pad.downgrade(0)
    assert pad.sell_colour_cost == make_item("StampPadlock").sell_colour_cost == [C.NORMAL] * 3
    assert "Dominoes" in it.archetype_tags and not it.purchased_this_shop


def test_every_item_prices_and_clones():
    p = _player("NorthernCardinal")
    for cls in I.catalog_rows():
        it = make_item(cls)
        assert it.get_cost(p) >= 0
        it.make_reroll_check(p, Rng(1))
        assert it.create_independent_copy().game_class == cls


# ---------------------------------------------------------------- changed pre-DLC classes


def test_crystal_ball_curses():
    it = make_item("CrystalBall")
    p = _player(it)
    p.run.excluded_archetypes = ["Dice", "Chess"]
    it.start_of_grid(_ctx(p))
    kinds = it.fields["AvailableCurseTypes"]
    assert kinds[-4:] == ["Domino", "Bracket", "Zodiac", "Wire"] and not {"Chess", "Dice"} & set(kinds)
    p.run.excluded_archetypes = []
    it.start_of_grid(_ctx(p))
    assert it.fields["AvailableCurseTypes"] is kinds  # fixed for good
    p.run.dlc_disabled = True
    old = make_item("CrystalBall")
    old.start_of_grid(_ctx(p))
    assert len(old.fields["AvailableCurseTypes"]) == 7


def test_supervillain_covers_every_curse():
    for seed in SEEDS:
        g, _ = _run("Supervillain", seed)
        kinds = set().union(*(t.curse_types(g.player) for t in g.grid.available()))
        assert {C.C_DICE, C.C_DOMINO, C.C_WIRE, C.C_BRACKET, C.C_HYPER, C.C_ZODIAC, C.C_BLANK, C.C_CARD} <= kinds
        before = _state(g)
        make_item("Supervillain").start_of_grid(g)
        assert _state(g) == before


def test_bucket_drafts_differ():
    for seed in SEEDS:
        it, rng = make_item("Bucket"), Rng(seed)
        p = _player(pin=it)
        it.start_of_encounter(p, rng)
        assert len(it.tiles_in_bucket) == 1
        for choice in (0, 1):
            a, b = (set(t.curse_types(p)) for t in it.next_tiles)
            assert a - b and b - a
            assert C.C_ITEM not in a | b
            it.upgrade(choice, rng=rng, player=p)
        assert len(it.tiles_in_bucket) == 3


def test_michaels_book_words():
    it = make_item("MichaelsBook")
    g = _ctx(_player(it))
    words = iter([f"w{i:02d}" for i in range(200)])
    g.word_source = lambda n: next(words)
    it.start_of_grid(g)
    assert it.fields["CurrentWord"] == f"w{it.level(0):02d}" and len(it.fields["StarterWords"]) == 100
    it.upgrade(0)
    assert it.fields["CurrentWord"] == "w02"
    it.start_of_grid(g)
    assert it.fields["CurrentWord"] == "w02"


def test_rainbow_runs_out_of_colours():
    it, p = make_item("Rainbow"), _player()
    for seed in range(12):
        it.upgrade(0, rng=Rng(seed), player=p)
    assert it.level(0) == 13


def test_ram_skips_excluded_archetypes():
    it = make_item("RandomAccessMemory")
    assert "CremeCaramel" in it.BLACKLIST


def test_ghost_counts_the_last_word():
    it = make_item("Ghost")
    tiles = [Tile(letter="a"), Tile(), Tile(letter="b")]
    tiles[1].set_bracket("(")
    last = HistoricWord.__new__(HistoricWord)
    last.tiles = tiles
    g = _ctx(_player(it), previous_words=[last])
    it.start_of_grid(g)
    assert all(t.letter in ("(", "a") for t in g.grid.tiles)
