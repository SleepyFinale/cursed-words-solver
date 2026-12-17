"""DLC batch B5 part B: the hooks of the Zodiac, Hypercurse, Numbers, Boon, forever-tile and
miscellaneous items and of the 11 DLC pins (``_decompiled/dlc``, v5.17).

Needs batches B1 (catalog), B2 (glyphs, scatter, gridgen), B4 (pools, shop) and B5 part A (the
item base class)."""

from __future__ import annotations

import copy
import json
from collections import Counter

import pytest

glyphs = pytest.importorskip("cursed_words_solver.sim.game.glyphs")

from cursed_words_solver.sim.game import core as C  # noqa: E402
from cursed_words_solver.sim.game import grid_util as GU  # noqa: E402
from cursed_words_solver.sim.game import items as I  # noqa: E402

if not hasattr(I, "adjacent_chain"):
    pytest.skip("needs the v5.17 item base class (batch B5 part A)", allow_module_level=True)

from cursed_words_solver.sim.game import items_dlc_b as B  # noqa: E402
from cursed_words_solver.sim.game import pools  # noqa: E402
from cursed_words_solver.sim.game.core import GridData, Rng, Tile, adjacent_tiles  # noqa: E402
from cursed_words_solver.sim.game.gridgen import generate_grid  # noqa: E402
from cursed_words_solver.sim.game.items import make_item  # noqa: E402
from cursed_words_solver.sim.game.player import Player  # noqa: E402
from cursed_words_solver.sim.game.shop import ItemInStock  # noqa: E402

SEEDS = range(25)
SIGNS = glyphs.ZODIAC_SIGNS
ARIES, TAURUS, GEMINI, CANCER, LEO, VIRGO, LIBRA, SCORPIO, SAGITTARIUS, CAPRICORN, AQUARIUS, PISCES = SIGNS
CLASSES = sorted(cls for cls, k in I._REGISTRY.items() if k.__module__ == B.__name__)
PINS = ("Conifer", "EvilMonkey", "LightBulb", "MagnifyingGlass", "NestingDolls", "PrismaticCrystal", "Sparkles",
        "TennisBall", "Thermometer", "Tram")


class Script(Rng):
    """An ``Rng`` that answers from a list and records the ranges asked for."""

    def __init__(self, *answers) -> None:
        super().__init__(0)
        self.answers, self.asked = list(answers), []

    def range(self, lo, hi):
        self.asked.append((lo, hi))
        value = self.answers.pop(0) if self.answers else lo
        assert lo <= value < hi
        return value


def _player(*items, pin=None, character="WetDennis") -> Player:
    p = Player(character, 0)
    p.pin = pin
    for it in items:
        it = make_item(it) if isinstance(it, str) else it
        slots = p.stickers if it.is_sticker else p.stamps
        slots[slots.index(None)] = it
    return p


def _grid(width=5, height=5, letter="a") -> GridData:
    return GridData(width=width, height=height,
                    tiles=[Tile(x=x, y=y, letter=letter) for y in range(height) for x in range(width)])


def _ctx(p: Player, seed=1, grid=None, *, rng=None, **kw) -> GU.GenCtx:
    kw.setdefault("previous_words", [])
    kw.setdefault("grid_number", 1)
    return GU.GenCtx(player=p, rng=rng or Rng(seed), grid=grid or _grid(), number_of_grids=4, **kw)


def _item(cls: str, level=1) -> I.Item:
    it = make_item(cls)
    for _ in range(level - 1):
        it.upgrade(0)
    return it


def _run(cls, seed=1, *, level=1, grid=None, player=None, **kw) -> tuple[GU.GenCtx, I.Item]:
    it = _item(cls, level) if isinstance(cls, str) else cls
    if player is None:
        player = _player(pin=it) if it.is_pin else _player(it)
    g = _ctx(player, seed, grid, **kw)
    it.start_of_grid(g)
    return g, it


def _of(g, glyph: str) -> list[Tile]:
    return [t for t in g.grid.available() if t.get_glyph() == glyph]


def _signs(g) -> list[str]:
    return [t.letter for t in _of(g, C.G_ZODIAC)]


def _numbers(g) -> list[int]:
    return sorted(t.number for t in _of(g, C.G_NUMBER))


def _coloured(g, colour: str) -> list[Tile]:
    return [t for t in g.grid.available() if t.tile_type == colour]


def _put(grid: GridData, x: int, y: int, how: str, *args) -> Tile:
    t = grid.at(x, y)
    getattr(t, how)(*args)
    return t


def _changed(g) -> list[Tile]:
    return [t for t in g.grid.available()
            if t.get_glyph() != C.G_LETTER or t.tile_type != C.NORMAL or t.letter != "a" or t.lowercase or t.forever]


# ---------------------------------------------------------------- all of them


def test_every_class_is_in_the_catalog():
    assert len(CLASSES) == 77 and set(CLASSES) <= set(I.catalog_rows())
    assert set(PINS) < set(CLASSES)
    for cls in CLASSES:
        it = make_item(cls)
        assert type(it) is I._REGISTRY[cls] and it.is_pin == (cls in PINS)


@pytest.mark.parametrize("cls", CLASSES)
def test_hooks_run_clone_and_export(cls):
    """Every hook on a mixed grid, twice, from copies: same seed, same grid; the state exports."""
    grid = _grid()
    _put(grid, 0, 0, "set_zodiac", ARIES)
    _put(grid, 2, 2, "set_number", -3)
    _put(grid, 4, 4, "set_item", make_item("GoldStar"))
    _put(grid, 3, 1, "set_bracket", ")")
    grid.at(1, 3).tile_type, grid.at(1, 1).custom_bag = C.RED, True

    def play(it) -> tuple:
        p = _player(pin=it) if it.is_pin else _player(it)
        p.money = 20
        rng = Rng(7)
        it.start_of_encounter(p, rng)
        out = []
        for n, reroll in ((1, False), (1, True), (2, False)):
            g = _ctx(p, rng=rng, grid=grid.clone(), grid_number=n, is_reroll=reroll)
            it.start_of_grid(g)
            it.final_start_of_grid(g)
            out += [(t.get_glyph(), t.srep(), t.tile_type, t.forever, t.destroyed, t.value_modifier) for t in g.grid.tiles]
            out.append((g.money_change, g.rerolls_change, [t and t.srep() for t in g.rack]))
        it.make_reroll_check(p, rng)
        it.sell_check(p, rng)
        out.append(json.dumps(it.to_state(), sort_keys=True))
        return tuple(out)

    it = make_item(cls)
    twin = it.clone()
    assert play(it) == play(twin)
    copy.deepcopy(it)


# ---------------------------------------------------------------- Zodiac


def test_constructor_draws():
    """Orders of the dictionaries the constructors pick from."""
    def roll(cls, n, *answers):
        rng = Script(*answers)
        it = make_item(cls)
        it.roll_state(rng)
        assert rng.asked == [(0, n)] * len(it.ROLLED)
        return [it.fields[k] for k in it.ROLLED]

    assert roll("ManInTheMoon", 4, 0) == ["Water"] and roll("Tsukimi", 4, 2) == ["Fire"]
    assert roll("Medallion", 4, 1) == ["Water"] and roll("DesertIsland", 4, 1, 2) == ["Earth", "Fire"]
    assert roll("Horoscope", 12, 0) == [AQUARIUS] and roll("Horoscope", 12, 11) == [VIRGO]
    assert [roll("Zoologist", 7, i)[0] for i in range(7)] == [ARIES, CANCER, CAPRICORN, LEO, PISCES, SCORPIO, TAURUS]
    assert set(B.Horoscope.SIGNS) == set(SIGNS)


@pytest.mark.parametrize("cls", ("Horoscope", "Medallion", "DesertIsland"))
def test_choices_change_every_grid(cls):
    it = make_item(cls)
    seen = {tuple(_run(it, seed, player=_player())[1].fields[k] for k in it.ROLLED) for seed in range(60)}
    assert len(seen) > 3
    assert it.fresh_copy().fields == {**it.fields, **({"AccumulatedValue": 0} if cls == "Horoscope" else {})}


def test_engine_reads_the_choices():
    from cursed_words_solver.engine.dlc_items import _element_field, _is_symbol_element

    class Inst:
        state: dict = {}

    it = make_item("ManInTheMoon")
    it.fields["ChosenElement"] = "Fire"
    Inst.state = {"f:ChosenElement": it.fields["ChosenElement"]}
    assert _is_symbol_element(LEO, _element_field(Inst, "ChosenElement", ""))


def test_element_scatters():
    for seed in SEEDS:
        it = make_item("ManInTheMoon")
        it.fields["ChosenElement"] = "Earth"
        g, _ = _run(it, seed)
        assert len(_signs(g)) == it.var(0) and {glyphs.zodiac_element(s) for s in _signs(g)} == {"earth"}
        g, _ = _run("NationalPark", seed)
        assert sorted(glyphs.zodiac_element(s) for s in _signs(g)) == ["air", "earth", "fire", "water"]
        g, it = _run("Sunshine", seed, level=2)
        assert len(_signs(g)) == it.var(0) == 5
    # created without its draw: drawn on first use, then kept
    g, it = _run("ManInTheMoon")
    assert it.fields["ChosenElement"] in B.ELEMENTS


def test_zoologist():
    it = make_item("Zoologist")
    it.fields["ChosenSign"] = LEO
    assert _signs(_run(it)[0]) == [LEO] * it.var(0)


def test_reroll_checks():
    rng = Rng(0)
    p = _player()
    for cls in ("ManInTheMoon", "NorthWind", "MoonRock", "Tsukimi", "NightLife"):
        it = make_item(cls)
        it.fields["ChosenElement"] = "Fire"
        seen = []
        for _ in range(4):
            it.make_reroll_check(p, rng)
            seen.append(it.fields["ChosenElement"])
        assert seen == ["Water", "Air", "Earth", "Fire"]
    zoo = make_item("Zoologist")
    zoo.fields["ChosenSign"] = TAURUS
    zoo.make_reroll_check(p, rng)
    assert zoo.fields["ChosenSign"] == glyphs.cycle_animal_sign(TAURUS) != TAURUS
    # a held sticker of the same class decides; Moon Rock and Night Life never look at one
    for cls, follows in (("ManInTheMoon", True), ("NorthWind", True), ("MoonRock", False), ("NightLife", False)):
        held, offer = make_item(cls), make_item(cls)
        held.fields["ChosenElement"], offer.fields["ChosenElement"] = "Earth", "Fire"
        offer.make_reroll_check(_player(held), rng)
        assert offer.fields["ChosenElement"] == ("Earth" if follows else "Water")


def test_compass_places_items_in_front_of_the_signs():
    grid = _grid()
    _put(grid, 1, 1, "set_zodiac", ARIES)  # fire: right
    _put(grid, 3, 3, "set_zodiac", LIBRA)  # air: up
    _put(grid, 0, 4, "set_zodiac", CANCER)  # water: left, off the grid
    g, _ = _run("Compass", grid=grid)
    assert {(t.x, t.y) for t in _of(g, C.G_ITEM)} == {(2, 1), (3, 4)}
    assert all(t.item.game_class in pools.scatter_pool("MixedZodiacItems") for t in _of(g, C.G_ITEM))
    grid = _grid()
    _put(grid, 0, 4, "set_zodiac", CANCER)
    g, _ = _run("Compass", grid=grid, player=_player("HungrySnake"))
    assert [(t.x, t.y) for t in _of(g, C.G_ITEM)] == [(4, 4)]


def test_night_life():
    grid = _grid()
    _put(grid, 0, 0, "set_zodiac", ARIES)
    _put(grid, 1, 0, "set_zodiac", TAURUS)
    it = make_item("NightLife")
    it.fields["ChosenElement"] = "Fire"
    _run(it, grid=grid)
    assert (grid.at(0, 0).tile_type, grid.at(1, 0).tile_type) == (C.SHINY, C.VOID)


def test_north_wind_levels():
    for signs, level in ((0, 1), (1, 1), (3, 3)):
        grid = _grid()
        for x in range(signs):
            _put(grid, x, 0, "set_zodiac", (ARIES, LEO, SAGITTARIUS)[x])
        _put(grid, 4, 0, "set_zodiac", TAURUS)
        it = make_item("NorthWind")
        it.fields["ChosenElement"] = "Fire"
        g, _ = _run(it, grid=grid)
        (t,) = _of(g, C.G_ITEM)
        assert t.item.game_class in pools.scatter_pool("SpecificZodiacItems") and t.item.level(0) == level


def test_shooting_star_and_snow_storm():
    for seed in SEEDS:
        grid = _grid()
        for x, s in enumerate((ARIES, LEO, TAURUS)):
            _put(grid, x, 0, "set_zodiac", s)
        g, _ = _run("ShootingStar", seed, grid=grid.clone())
        assert Counter(glyphs.zodiac_element(s) for s in _signs(g)) == {"fire": 4, "earth": 1}
        g, _ = _run("SnowStorm", seed, grid=grid.clone())
        assert len(_signs(g)) == 5 == len(set(_signs(g)))
    assert not _changed(_run("ShootingStar")[0])


def test_horoscope_writer():
    it = make_item("HoroscopeWriter")
    assert not _signs(_run(it)[0]) and "pisces" in it.accumulator_words()
    for word in ("leo", "leo", "virgo", "cat", None):
        it.count_word(word)
    assert Counter(_signs(_run(it)[0])) == {LEO: 2, VIRGO: 1}


# ---------------------------------------------------------------- Hypercurse


def test_hyper_curse_scatters():
    g, it = _run("TemperTantrum", level=2)
    assert len(_of(g, C.G_HYPER)) == it.var(0) == len(_coloured(g, C.RED))
    assert {t.letter for t in _of(g, C.G_HYPER)} <= set(glyphs.HYPER_CURSE_SYMBOLS)
    g, it = _run("Dodo", level=3)
    assert len(_of(g, C.G_HYPER)) == len(_of(g, C.G_CURRENCY)) == it.var(0) == 3
    for seed in SEEDS:
        rows = {t.y for t in _of(_run("NoEntrySign", seed)[0], C.G_HYPER)}
        assert len(rows) == 1
    assert len(_of(_run("NoEntrySign")[0], C.G_HYPER)) == 5


def test_clown_colours_differ():
    p = _player()
    p.run.available_colours = [C.RED, C.BLUE]
    g, it = _run("Clown", level=2, player=p)
    tiles = _of(g, C.G_HYPER)
    assert len(tiles) == it.var(0) == 4 and {t.tile_type for t in tiles} >= {C.RED, C.BLUE}


def test_bin_mixes_in_hyper_curses():
    seen = Counter()
    for seed in range(60):
        g, it = _run("Bin", seed)
        seen.update(t.get_glyph() for t in _changed(g))
    assert 0.3 < seen[C.G_HYPER] / (60 * it.var(0)) < 0.45 and len(seen) > 6


def test_spider_surrounds_its_items():
    for seed in SEEDS:
        g, _ = _run("Spider", seed)
        (t,) = _of(g, C.G_ITEM)
        assert t.item.game_class in pools.scatter_pool("HypercurseItems")
        near = {id(a) for a in adjacent_tiles(g.grid, t.x, t.y, g.player)}
        curses = _of(g, C.G_HYPER)
        assert len(curses) == 3 and all(id(c) in near for c in curses)


# ---------------------------------------------------------------- Numbers


def test_number_scatters():
    assert _numbers(_run("Placebo", level=3)[0]) == [-3, -2, -1, 1, 2, 3]
    for seed in SEEDS:
        numbers = _numbers(_run("Razor", seed)[0])
        assert len(set(numbers)) == 3 and set(numbers) <= set(range(-9, 0))
        g, it = _run("Scientist", seed, level=2)
        assert len(set(_numbers(g))) == 2 and len(_coloured(g, C.VOID)) == 2
    g, it = _run("Razor", level=5)
    assert len(_numbers(g)) == it.var(0) == 11 and set(_numbers(g)) == set(range(-9, 0))


def test_plummeting_anchor_fills_the_gaps():
    grid = _grid()
    _put(grid, 0, 0, "set_number", -1)
    _put(grid, 1, 0, "set_number", -3)
    g, _ = _run("PlummetingAnchor", level=2, grid=grid)
    assert _numbers(g) == [-5, -4, -3, -2, -1] and len(_coloured(g, C.BLUE)) == 3


def test_bison_chain():
    for seed in SEEDS:
        g, _ = _run("BoonOfTheBison", seed)
        chain = sorted(_of(g, C.G_NUMBER), key=lambda t: t.number)
        assert [t.number for t in chain] == [6, 7, 8, 9, 10]
        assert all(C.are_adjacent(a, b) for a, b in zip(chain, chain[1:]))
        # Magnet: every tile next to the number on the grid, as long as there is room
        grid = _grid()
        _put(grid, 2, 2, "set_number", 1)
        g, _ = _run("BoonOfTheBison", seed, grid=grid, player=_player("Magnet"))
        assert all(C.are_adjacent(grid.at(2, 2), t) for t in _of(g, C.G_NUMBER) if t.number >= 6)


def test_number_colouring():
    grid = _grid()
    _put(grid, 0, 0, "set_number", -4)
    _put(grid, 1, 0, "set_number", 4)
    _put(grid, 2, 0, "set_fraction", (1, 2))
    assert len(_coloured(_run("Dracula", grid=grid.clone())[0], C.VOID)) == 3
    assert [t.number for t in _coloured(_run("SilverLining", grid=grid.clone())[0], C.SHINY)] == [-4]
    g, _ = _run("Snowflake", grid=grid.clone())
    assert [t.number for t in _coloured(g, C.SHINY)] == [-4]
    _run("Snowflake", grid=g.grid)
    assert len(_coloured(g, C.SHINY)) == 1  # the lowest has the colour already


def test_drop_of_blood_and_polar_bear():
    grid = _grid(letter="c")
    for x, letter in enumerate("abol"):
        grid.at(x, 0).letter = letter
    g, _ = _run("DropOfBlood", grid=grid)
    tiles = _of(g, C.G_NUMBER)
    assert [(t.x, t.y) for t in tiles] == [(0, 0), (1, 0), (2, 0)] and {t.tile_type for t in tiles} == {C.RED}
    assert len({t.number for t in tiles}) == 3 and all(t.number < 0 for t in tiles)
    grid = _grid()
    _put(grid, 0, 0, "set_number", -1)
    _put(grid, 2, 0, "set_number", -1)
    _put(grid, 4, 4, "set_number", 1)
    g, it = _run("PolarBear", grid=grid)
    assert grid.at(1, 0).value_modifier == -10 and grid.at(0, 1).value_modifier == -5
    assert grid.at(0, 0).value_modifier == 0 == grid.at(3, 3).value_modifier


# ---------------------------------------------------------------- Rainbow, Cursed


def test_party_time_and_chopsticks():
    g, _ = _run("PartyTime")
    assert Counter(t.tile_type for t in _changed(g)) == dict.fromkeys(B.PartyTime.COLOURS, 1)
    for seed in SEEDS:
        a, b = _changed(_run("Chopsticks", seed)[0])
        assert a.is_copy(b) and a.get_glyph() != C.G_HYPER


# ---------------------------------------------------------------- Boons


def test_axolotl():
    for seed in SEEDS:
        g, _ = _run("BoonOfTheAxolotl", seed, level=3)
        q, u = ([t for t in g.grid.available() if t.letter == c] for c in "qu")
        assert len(q) == len(u) == 3
        assert all(any(C.are_adjacent(a, b) for b in u) for a in q)


def test_fox_steals_on_every_grid():
    fox = _item("BoonOfTheFox", 3)
    p = _player(fox)
    for money, stolen in ((10, 3), (2, 2), (0, 0)):
        p.money = money
        g, _ = _run(fox, player=p)
        assert (-g.money_change, sum(g.earnings.values())) == (stolen, -stolen)
    assert fox.fields["MoneyStolen"] == 5


def test_moray_eel_squares_stay_eaten():
    eel = _item("BoonOfTheMorayEel", 2)
    p = _player(eel)
    g = _ctx(p, 3)
    generate_grid(g, 5, 5, [], None)
    eaten = list(eel.fields["EatenCoordinates"])
    assert len(eaten) == eel.var(0) == eel.fields["TilesEaten"] == 3 and len(g.grid.available()) == 22
    g = _ctx(p, 4, grid_number=2)
    generate_grid(g, 5, 5, [], None)
    assert len(g.grid.available()) == 19 and all(g.grid.available_at(x, y) is None for x, y in eaten)
    eel.start_of_encounter(p, Rng(0))
    assert eel.fields["EatenCoordinates"] == [] and eel.fields["TilesEaten"] == 6
    g, _ = _run(eel, grid=_grid(2, 1))
    assert len(g.grid.available()) == 1


def test_yeti_crab_and_bat():
    grid = _grid()
    for x in range(3):
        grid.at(x, 0).tile_type = C.RED
    crab = make_item("BoonOfTheYetiCrab")
    _run(crab, grid=grid)
    assert sum(t.tile_type == C.RED for t in grid.tiles) == 1 and crab.fields["ColoursRemoved"] == 2
    _run(crab, grid=grid)
    assert crab.fields["ColoursRemoved"] == 3
    bat = make_item("BoonOfTheBat")
    bat.start_of_encounter(_player(bat), Rng(0))
    assert bat.fields["Active"] is True


# ---------------------------------------------------------------- colours and forever tiles


@pytest.mark.parametrize("cls,colour", [("Diplodocus", C.CACTUS), ("GoldenEagle", C.GOLD), ("Goose", C.WHITE),
                                        ("Handbag", C.PURPLE), ("Matcha", C.GREEN), ("PopStar", C.PINK)])
def test_colour_scatters(cls, colour):
    p = _player()
    p.run.available_colours = []
    g, it = _run(cls, level=2, player=p)
    tiles = _coloured(g, colour)
    assert len(tiles) == it.var(0) == len(_changed(g)) and p.run.available_colours == [colour]
    assert all(t.forever for t in tiles) == (cls == "Diplodocus")
    assert all(t.get_glyph() == C.G_CURRENCY for t in tiles) == (cls == "PopStar")


def test_elephant_picks_the_best_tile():
    for seed in SEEDS:
        grid = _grid()
        _put(grid, 1, 1, "set_number", 9)
        _put(grid, 3, 1, "set_number", 9)
        _put(grid, 2, 2, "set_number", 50).forever = True
        g, _ = _run("Elephant", seed, grid=grid)
        assert [t.number for t in grid.tiles if t.forever and t.number != 50] == [9]
    assert not _changed(_run("Elephant", grid_number=2)[0])


def test_paintbrush_and_cactus_from_the_rack():
    brush = make_item("Paintbrush")
    p = _player(brush)
    placed = [Tile() for _ in range(3)]
    B.consumable_placed(p, Tile(forever=True), placed[0])  # already a forever tile: no use spent
    B.consumable_placed(p, Tile(), placed[1])
    B.consumable_placed(p, Tile(), placed[2])
    assert [t.forever for t in placed] == [False, True, False]
    brush.start_of_encounter(p, Rng(0))
    B.consumable_placed(p, Tile(), placed[2])
    assert placed[2].forever
    cactus = Tile(tile_type=C.CACTUS)
    p.run.cactus_growth_level = 4
    B.consumable_placed(p, cactus, cactus)
    assert cactus.has_cactus_bonus and cactus.cactus_bonus == p.run.cactus_growth_level == 5
    assert cactus.get_value(p) == 5


def test_phoenix_and_turtle():
    grid = _grid()
    for x in range(5):
        grid.at(x, 0).custom_bag = True
    grid.at(0, 0).forever = True
    g, _ = _run("Phoenix", grid=grid)
    assert sum(t.forever for t in grid.tiles) == 4 and all(t.custom_bag for t in grid.tiles if t.forever)
    g, _ = _run("Turtle", level=2)
    assert len(_of(g, C.G_ITEM)) == 2 and all(t.forever for t in _of(g, C.G_ITEM))


def test_tolling_bell_counts_bag_tiles():
    bell = make_item("TollingBell")
    p = _player(bell)
    p.run.custom_bag_tiles = [Tile(letter="z", custom_bag=True) for _ in range(40)]
    g = _ctx(p, 2)
    generate_grid(g, 5, 5, [], None)
    n = sum(t.custom_bag for t in g.grid.available())
    assert n > 0 and bell.fields["WordScoreBonus"] == 2 * n


# ---------------------------------------------------------------- the rest


def test_creme_caramel():
    it = make_item("CremeCaramel")
    _run(it, grid_number=2)
    assert it.fields["ChosenLetters"] == ["c", "r", "e"]
    _run(it)
    assert len(set(it.fields["ChosenLetters"])) == 3 and it.fields["ChosenLetters"] != ["c", "r", "e"]


def test_elevator():
    p = _player("LeftHumanHand", "Razor", "Elevator")
    for seed in SEEDS:
        p.stamps[0].sell_check(p, Rng(seed))
    assert p.stickers[1].level(0) == 1 + len(SEEDS) and p.stickers[1].times_upgraded == len(SEEDS)
    assert p.stickers[0].times_upgraded == 0
    make_item("Elevator").sell_check(_player(), Rng(0))


def test_flip_flop_moon_cake_karategi():
    g, it = _run("FlipFlop", level=2)
    assert len(_of(g, C.G_ITEM)) == it.var(0)
    assert all(t.item.game_class in pools.scatter_pool("ScoreInversionItems") for t in _of(g, C.G_ITEM))
    assert len(_of(_run("MoonCake")[0], C.G_CURRENCY)) == 3
    it = make_item("Karategi")
    _run(it)
    assert it.fields["Multiplier"] == 100
    seen = [_run(it, seed, is_reroll=True)[1].fields["Multiplier"] for seed in range(200)]
    assert min(seen) < 60 and max(seen) > 190 and 60 < sum(v < 100 for v in seen) < 140
    for coin, roll, value in ((0, 50, 50), (1, 200, 200)):
        rng = Script(coin, roll)
        it.start_of_grid(_ctx(_player(), rng=rng, is_reroll=True))
        assert it.fields["Multiplier"] == value and rng.asked == [(0, 2), (50, 100) if coin == 0 else (100, 201)]


def test_ice_cube():
    cube = make_item("IceCube")
    p = _player(cube)
    cube.start_of_encounter(p, Rng(0))
    assert cube.nested_items() == []
    horoscope, razor = _item("Horoscope", 5), make_item("Razor")
    horoscope.fields["AccumulatedValue"] = 40
    p.frozen_stickers[1] = ItemInStock(horoscope, 10, frozen=True)
    cube.start_of_encounter(p, Rng(0))
    inside = cube.frozen_item
    assert inside is not horoscope and inside.level(0) == 3 and inside.var(0) == 60
    assert inside.fields["AccumulatedValue"] == 40 and horoscope.level(0) == 5 and inside.containing_ice_cube is cube
    assert p.unpacked_of("Horoscope") == [inside] and cube.to_state()["nested"][0]["class"] == "Horoscope"
    p.frozen_stickers[0] = ItemInStock(razor, 10, frozen=True)
    cube.start_of_encounter(p, Rng(0))
    assert cube.frozen_item is inside  # still among the frozen ones
    p.frozen_stickers[1] = None
    cube.start_of_encounter(p, Rng(0))
    assert cube.frozen_item.game_class == "Razor" and cube.frozen_item.level(0) == 3
    twin = cube.clone()
    assert twin.frozen_item.containing_ice_cube is twin and twin.frozen_item is not cube.frozen_item
    p.frozen_stickers[0] = None
    g = _ctx(p, 1)
    generate_grid(g, 5, 5, [], None)  # acts until the next encounter starts
    assert len(_of(g, C.G_NUMBER)) == 7
    cube.start_of_encounter(p, Rng(0))
    assert cube.frozen_item is None


def test_oil_drum_copies_the_best_tiles():
    for seed in SEEDS:
        grid = _grid()
        for x, n in enumerate((20, 30, 40, 5)):
            _put(grid, x, 0, "set_number", n)
        grid.at(1, 0).tile_type = C.PINK
        g, _ = _run("OilDrum", seed, grid=grid)
        assert _numbers(g) == [5, 20, 20, 30, 30, 40, 40]
        assert [t.number for t in _coloured(g, C.PINK)] == [30, 30]
    _run("OilDrum", grid=_grid(1, 1))


def test_takeshis_castle():
    grid = _grid()
    _put(grid, 0, 0, "set_item", _item("Razor", 4))
    _put(grid, 1, 0, "set_item", _item("Razor", 1))
    _put(grid, 2, 0, "set_item", make_item("MoonCake"))
    p = _player()
    p.run.stage = 2
    _run("TakeshisCastle", grid=grid, player=p)
    assert [grid.at(x, 0).item.level(0) for x in (0, 1)] == [2, 2]


def test_rerolls():
    yoyo = make_item("Yoyo")
    p = _player(yoyo)
    assert [_run(yoyo, player=p)[0].rerolls_change for _ in range(2)] == [1, 0]
    yoyo.start_of_encounter(p, Rng(0))
    assert _run(yoyo, player=p, grid_number=2)[0].rerolls_change == 0
    p.money = 9
    yoyo.make_reroll_check(p, Script(1))
    assert p.money == 9
    yoyo.make_reroll_check(p, Script(0))
    assert p.money == 0


def test_counters_start_like_the_game():
    want = {
        "Stopwatch": {"RequiredSigns": list(SIGNS), "Count": 0}, "Gloves": {"Count": 0}, "FrostBite": {"Reduction": 0},
        "BoonOfTheHyena": {"ItemsSold": 0}, "InfiniteLoop": {"ForeverTilesUsed": 0}, "TollingBell": {"WordScoreBonus": 0},
        "LucrativeInvestment": {"Count": 0}, "MagicBeans": {"WobblyCount": 1}, "Owl": {"WordsSubmitted": 0},
        "Duck": {"_targetNumber": 0}, "Karategi": {"Multiplier": 100},
    }
    for cls, fields in want.items():
        assert make_item(cls).fields == fields


# ---------------------------------------------------------------- pins


def test_characters_hold_their_pins():
    for character, pin in (("SandySaguaro2", "Conifer"), ("NinaNix2", "Sparkles"), ("BonesTheDog2", "TennisBall"),
                           ("PrismaticBean2", "PrismaticCrystal")):
        assert type(Player(character, 0).pin) is I._REGISTRY[pin]
    store = Player("SockHead2", 0).pin
    store.upgrade(-1, True)
    assert store.game_class == "DepartmentStore" and (store.var(0), store.var(1)) == (2, 20)


def test_conifer():
    pin = make_item("Conifer")
    pin.upgrade(0)
    for seed in SEEDS:
        g, _ = _run(pin, seed)
        rack = [t for t in g.rack if t is not None]
        assert len(rack) == 2 and all(t.forever and t.was_consumable for t in rack) and not _changed(g)
    assert not any(_run(pin, grid_number=2)[0].rack)


def test_simple_pins():
    pin = _item("EvilMonkey", 3)
    assert len(_of(_run(pin)[0], C.G_HYPER)) == 3
    pin = _item("Tram", 3)
    assert len(_of(_run(pin)[0], C.G_DOMINO)) == 3
    pin = _item("MagnifyingGlass", 2)
    assert sum(t.is_lowercase_letter() for t in _run(pin)[0].grid.tiles) == pin.var(0) == 4
    pin = _item("NestingDolls", 3)
    assert [t.letter for t in _of(_run(pin)[0], C.G_BRACKET)].count("(") == 2
    pin = _item("Thermometer", 4)
    for seed in SEEDS:
        numbers = _numbers(_run(pin, seed)[0])
        assert len(set(numbers)) == 4 and set(numbers) <= set(range(-6, 0))
    assert _numbers(_run(_item("Thermometer", 9))[0]) == [-6, -5, -4, -3, -2, -1]


def test_tennis_ball():
    pin = make_item("TennisBall")
    pin.upgrade(-1, True)
    p = _player(pin=pin)
    g, _ = _run(pin, player=p)
    assert len(_of(g, C.G_DICE)) == 2 == g.rerolls_change
    assert _run(pin, player=p)[0].rerolls_change == 0
    pin.start_of_encounter(p, Rng(0))
    assert _run(pin, player=p)[0].rerolls_change == 2


def test_light_bulb():
    for seed in SEEDS:
        grid = GridData(width=5, height=5,
                        tiles=[Tile(x=x, y=y, letter="abcdefghijklmnopqrstuvwxy"[5 * y + x]) for y in range(5) for x in range(5)])
        grid.at(0, 0).letter = grid.at(4, 4).letter = "z"
        pin = _item("LightBulb", 4)
        g, _ = _run(pin, seed, grid=grid)
        wires = _of(g, C.G_WIRE)
        assert len(wires) == 4
        assert all(C.are_adjacent(w, grid.at(0, 0)) or C.are_adjacent(w, grid.at(4, 4)) for w in wires)
    # all the same letter: their neighbours are common tiles too
    assert len(_of(_run(_item("LightBulb", 2))[0], C.G_WIRE)) == 2
    assert B.LightBulb.most_common_tiles(_grid(6, 5).tiles) == []
    assert not _of(_run("LightBulb", grid=_grid(6, 5))[0], C.G_WIRE)


def test_light_bulb_tags():
    pin = make_item("LightBulb")
    assert pin.tags.count("WireGenerator") == 1  # from the start, so level 2 adds nothing
    before = list(pin.function_tags)
    pin.upgrade(0)
    assert pin.function_tags == before
    pin.upgrade(-1, True)
    assert pin.function_tags.count("SpecificAdditive") == 1 and [pin.level(0), pin.level(1)] == [3, 2]
    assert pin.tags.count("WireGenerator") == 1


def test_prismatic_crystal():
    pin = make_item("PrismaticCrystal")
    for seed in SEEDS:
        p = _player(pin=pin)
        p.run.available_colours = []
        g, _ = _run(pin, seed, player=p)
        colours = [t.tile_type for t in _changed(g)]
        assert len(set(colours)) == len(colours) == pin.var(0) == 3 and set(p.run.available_colours) == set(colours)
        assert C.GLITCH not in colours


def test_sparkles_first_encounter():
    for seed in SEEDS:
        pin = make_item("Sparkles")
        p = _player(pin=pin)
        pin.start_of_encounter(p, Rng(seed))
        (sign,) = pin.signs
        same, other = pin.next_signs
        assert glyphs.zodiac_element(same) == glyphs.zodiac_element(sign) and same != sign
        assert glyphs.zodiac_element(other) != glyphs.zodiac_element(sign)
        assert _signs(_run(pin, seed, player=p)[0]) == [sign]


def test_sparkles_upgrades():
    for seed in SEEDS:
        rng = Rng(seed)
        pin = make_item("Sparkles")
        p = _player(pin=pin)
        pin.start_of_encounter(p, rng)
        first, (_, second) = pin.signs[0], pin.next_signs
        pin.upgrade(1, rng=rng, player=p)
        assert pin.signs == [first, second] and (pin.level(0), pin.level(1)) == (1, 2)
        # two elements missing: the drafts are those two
        drafts = pin.next_signs
        assert len({glyphs.zodiac_element(s) for s in (*pin.signs, *drafts)}) == 4
        pin.upgrade(-1, True, rng=rng, player=p)
        assert pin.signs == [first, second, *drafts] and pin.fields["MostRecentUpgrade"] == 1
        # all four held: any two different elements, with signs it does not have
        a, b = pin.next_signs
        assert glyphs.zodiac_element(a) != glyphs.zodiac_element(b) and not {a, b} & set(pin.signs)
        assert Counter(_signs(_run(pin, seed, player=p)[0])) == Counter(pin.signs)


def test_sparkles_draw_order():
    """One element missing: it is drafted first, then another one."""
    pin = make_item("Sparkles")
    pin.fields["SignsToScatter"] = [pin._row(s) for s in (ARIES, CANCER, LIBRA)]
    rng = Script(0, 2, 1)
    pin.populate_next(rng)
    assert rng.asked == [(0, 3), (0, 3), (0, 2)]
    assert [glyphs.zodiac_element(s) for s in pin.next_signs] == ["earth", "air"]


# ---------------------------------------------------------------- whole runs


def _play(character: str, stickers: tuple[str, ...], stamps: tuple[str, ...], seed: int) -> None:
    """Three encounters with the items held, rerolling and skipping; nothing may raise."""
    from cursed_words_solver.sim.game.encounter import Encounter
    from cursed_words_solver.sim.game.run import Game, RunConfig

    game = Game(RunConfig(character=character, seed=seed))
    p = game.player
    for row, classes in ((p.stickers, stickers), (p.stamps, stamps)):
        for i, cls in enumerate(classes):
            row[i] = make_item(cls)
    for _ in range(3):
        p.money = 5
        enc = Encounter(game)
        while enc.can_submit:
            enc.reroll()
            enc.skip()


@pytest.mark.parametrize("start", range(0, 70, 5))
def test_encounters_with_every_item(start):
    stickers = [c for c in CLASSES if c not in PINS and make_item(c).is_sticker]
    stamps = [c for c in CLASSES if c not in PINS and make_item(c).is_stamp]
    character = ("SandySaguaro2", "Octacles2", "NathaServo2", "WetDennis2", "Spike2", "PrismaticBean2", "NinaNix2",
                 "BonesTheDog2", "HayleyBayles2", "SamGambit2", "SockHead2")[start // 5 % 11]
    _play(character, tuple(stickers[start % len(stickers):][:5]), tuple(stamps[start % len(stamps):][:5]), start)
