"""DLC board generation: forever-tile bag, Mammoth, cactus checks, Ice Cube, quests (batch B2)."""

from __future__ import annotations

from collections import Counter

import pytest

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import glyphs, gridgen
from cursed_words_solver.sim.game import grid_util as GU
from cursed_words_solver.sim.game.challenges import ChallengeRun
from cursed_words_solver.sim.game.core import GridData, Rng, Tile
from cursed_words_solver.sim.game.items import Item, make_item
from cursed_words_solver.sim.game.player import BossModifier, Node, Player

from .dlc_catalog_shim import dlc_catalog


@pytest.fixture(autouse=True)
def _catalog():
    with dlc_catalog():
        yield


class LogRng(Rng):
    """Records every draw; ``script`` overrides the first results."""

    def __init__(self, seed=0, script=()) -> None:
        super().__init__(seed)
        self.log: list[tuple] = []
        self.script = list(script)

    def range(self, lo, hi):
        v = super().range(lo, hi)
        v = self.script.pop(0) if self.script else v
        self.log.append(("i", lo, hi))
        return v

    def range_f(self, lo, hi):
        v = super().range_f(lo, hi)
        v = self.script.pop(0) if self.script else v
        self.log.append(("f", lo, hi))
        return v


class Spy(Item):
    """Test double: notes its start-of-grid calls and runs ``effect``."""

    game_class = "Brick"

    def __init__(self, effect=None, name="spy", calls=None) -> None:
        super().__init__("Brick")
        self.effect, self.tag, self.calls = effect, name, calls if calls is not None else []

    def start_of_grid(self, g) -> None:
        self.calls.append((self.tag, "start"))
        if self.effect:
            self.effect(g)

    def final_start_of_grid(self, g) -> None:
        self.calls.append((self.tag, "final"))


def _player(*quests, stickers=(), stamps=(), pin=None) -> Player:
    p = Player("WetDennis", 0)
    p.pin = pin
    for slots, items in ((p.stickers, stickers), (p.stamps, stamps)):
        for i, it in enumerate(items):
            slots[i] = make_item(it) if isinstance(it, str) else it
    _set_quests(p, *quests)
    p.run.stage, p.run.node = 1, Node.ENCOUNTER_FIRST
    p.run.custom_bag_tiles = []
    return p


def _set_quests(p: Player, *quests) -> None:
    objs = [ChallengeRun(game_class=q) if isinstance(q, str) else q for q in quests]
    p.run.challenge = objs[0] if objs else None
    p.run.active_challenges = objs
    if not p.run.challenge_is("x") and len(objs) > 1 and not p.run.challenge_is(objs[1].game_class):
        # Before batch B3 a run holds one quest: give the test several.
        p.run.challenge_is = lambda name: any(o.game_class == name for o in objs)


def _ctx(p: Player, rng: Rng | None = None, *, reroll=False, size=5) -> GU.GenCtx:
    return GU.GenCtx(player=p, rng=rng or Rng(1), grid=GridData(width=size, height=size), grid_number=1,
                     number_of_grids=4, previous_words=[], is_reroll=reroll, word_source=lambda n: "cacti")


def _bag(n: int) -> list[Tile]:
    out = []
    for i in range(n):
        t = Tile(letter="abcdefghij"[i % 10], tile_type=C.RED)
        t.custom_bag = True
        out.append(t)
    return out


def _letters(size=5, **kw) -> GridData:
    return GridData(width=size, height=size,
                    tiles=[Tile(x=x, y=y, letter="a", **kw) for y in range(size) for x in range(size)])


# ---------------------------------------------------------------- the bag of forever tiles


def test_empty_bag_still_rolls_the_shuffle():
    rng = LogRng()
    assert gridgen.custom_bag_slots(_ctx(_player(), rng), 25) == [None] * 25
    assert rng.log == [("i", 0, 25)] * 25  # every null leaves its slot free


def test_bag_draws_follow_the_game():
    """One float per slot until the bag is empty, one pick per hit, then the shuffle."""
    p = _player()
    p.run.custom_bag_tiles = _bag(2)
    hit, miss = 0.0, 0.9
    rng = LogRng(script=[miss, hit, 1, miss, hit, 0])
    slots = gridgen.custom_bag_slots(_ctx(p, rng), 9)
    f, i = ("f", 0.0, 1.0), "i"
    assert rng.log[:6] == [f, f, (i, 0, 2), f, f, (i, 0, 1)]
    assert len(rng.log) == 6 + 9
    assert Counter(t.letter for t in slots if t) == Counter("ab")
    assert len(p.run.custom_bag_tiles) == 2  # the bag itself is untouched


@pytest.mark.parametrize(("clock", "weight"), [(False, 1), (True, 2)])
def test_bag_chance(clock, weight):
    """n / (60 + n) per slot, n doubled by Antique Clock."""
    p = _player(stamps=["AntiqueClock"] if clock else [])
    p.run.custom_bag_tiles = _bag(6)
    edge = 6 * weight / (60 + 6 * weight)
    for roll, expected in ((edge - 1e-9, 1), (edge, 0)):
        rng = LogRng(script=[roll, 0] if expected else [roll])
        slots = gridgen.custom_bag_slots(_ctx(p, rng), 1)
        assert sum(t is not None for t in slots) == expected


def test_bag_tiles_land_on_the_grid_as_bag_copies():
    p = _player(stickers=["TollingBell"])
    p.run.custom_bag_tiles = _bag(40)
    g = _ctx(p)
    grid = gridgen.generate_basic_grid(g, 5, 5, [])
    drawn = [t for t in grid.tiles if t.custom_bag]
    assert 3 < len(drawn) < 20
    assert all(t.tile_type == C.RED and not t.forever and not any(t is b for b in p.run.custom_bag_tiles) for t in drawn)
    assert [(t.x, t.y) for t in grid.tiles] == [(i % 5, i // 5) for i in range(25)]
    bell = p.stickers[0]
    assert bell.fields["WordScoreBonus"] == len(drawn) * bell.var(0)


def test_static_tiles_replace_bag_tiles():
    p = _player()
    p.run.custom_bag_tiles = _bag(200)
    keep = [Tile(x=x, y=0, letter="z") for x in range(5)]
    grid = gridgen.generate_basic_grid(_ctx(p), 5, 5, [], keep)
    assert all(a is b for a, b in zip(grid.tiles[:5], keep))


# ---------------------------------------------------------------- cactus


def _grow(*coords):
    def effect(g):
        for c in coords:
            g.grid.at(*c).tile_type = C.CACTUS
    return effect


def test_cactus_check_runs_after_every_item():
    """The growth level counts up tile by tile, in the order the items make them."""
    p = _player(stickers=[Spy(_grow((4, 4))), Spy(_grow((0, 0), (1, 0)))])
    g = _ctx(p)
    g.grid = _letters()
    gridgen.item_adjustments(g)
    at = g.grid.at
    assert [at(4, 4).cactus_bonus, at(0, 0).cactus_bonus, at(1, 0).cactus_bonus] == [1, 2, 3]
    assert p.run.cactus_growth_level == 3
    assert at(1, 0).get_value(p) == 3 and not at(2, 2).has_cactus_bonus
    gridgen.cactus_check(g, False)
    assert p.run.cactus_growth_level == 3


def test_cactus_seedling_grows_by_two_and_bosses_count():
    seedling = make_item("SaguaroSeedling")
    seedling.relevant_colours = [C.CACTUS]
    p = _player(stickers=[seedling])
    g = _ctx(p)
    g.grid = _letters()
    gridgen.boss_adjustments(g, [BossModifier("PrismaticBeanBoss")])
    cacti = [t for t in g.grid.tiles if t.tile_type == C.CACTUS]
    assert cacti and [t.cactus_bonus for t in cacti] == [2 * (i + 1) for i in range(len(cacti))]


# ---------------------------------------------------------------- Mammoth


def _mammoth(chance: int):
    m = make_item("Mammoth")
    m.components[0][2] = chance
    assert m.var(0) == chance
    return m


def test_mammoth_rolls_once_per_changed_tile():
    def effect(g):
        g.grid.at(0, 0).tile_type = C.RED
        g.grid.at(1, 0).set_number(3)
        g.grid.at(2, 0).set_suit(C.HEARTS)
        g.grid.at(3, 0).set_lowercase("a")
        g.grid.at(4, 0).set_letter("a")  # no visible change
        g.grid.at(0, 1).change_value_modifier(5)  # nor here
        g.grid.at(1, 1).set_letter("b")  # already a forever tile

    p = _player(stickers=[_mammoth(100), Spy(effect)])
    rng = LogRng()
    g = _ctx(p, rng)
    g.grid = _letters()
    g.grid.at(1, 1).set_forever(True)
    gridgen.item_adjustments(g)
    assert {(t.x, t.y) for t in g.grid.tiles if t.forever} == {(0, 0), (1, 0), (2, 0), (3, 0), (1, 1)}
    assert rng.log == [("i", 0, 100)] * 4


def test_two_mammoths_stop_at_the_first_success():
    def effect(g):
        g.grid.at(0, 0).tile_type = C.RED
        g.grid.at(1, 0).tile_type = C.RED

    p = _player(stickers=[_mammoth(50), _mammoth(50), Spy(effect)])
    rng = LogRng(script=[49, 50, 50])
    g = _ctx(p, rng)
    g.grid = _letters()
    gridgen.item_adjustments(g)
    assert [(t.x, t.y) for t in g.grid.tiles if t.forever] == [(0, 0)]
    assert len(rng.log) == 3


# ---------------------------------------------------------------- Ice Cube


def _ice_cube(frozen) -> Item:
    cube = make_item("IceCube")
    cube.frozen_item = frozen
    return cube


def test_ice_cube_runs_its_frozen_sticker():
    calls: list = []
    p = _player(stickers=[Spy(name="s", calls=calls)], stamps=[_ice_cube(None), _ice_cube(Spy(name="ice", calls=calls))])
    g = _ctx(p)
    g.grid = _letters()
    gridgen.item_adjustments(g)
    assert calls == [("s", "start"), ("ice", "start"), ("s", "final"), ("ice", "final")]
    calls.clear()
    gridgen.item_adjustments(g, backwards=True)
    assert calls == [("ice", "start"), ("s", "start"), ("ice", "final"), ("s", "final")]


def test_overhand_repeats_the_ice_cube():
    calls: list = []
    p = _player(stickers=["Overhand"], stamps=[_ice_cube(Spy(name="ice", calls=calls))])
    g = _ctx(p)
    g.grid = _letters()
    gridgen.item_adjustments(g)
    n = 1 + p.stickers[0].var(0)
    assert calls == [("ice", "start")] * n + [("ice", "final")] * n


# ---------------------------------------------------------------- tiles lost for the encounter


def test_moray_eel_squares_stay_eaten():
    eel = make_item("BoonOfTheMorayEel")
    eel.fields["EatenCoordinates"] = [(1, 2), (4, 4)]
    grid = gridgen.generate_basic_grid(_ctx(_player(stickers=[eel])), 5, 5, [])
    assert {(t.x, t.y) for t in grid.tiles if t.destroyed and t.gone} == {(1, 2), (4, 4)}
    assert len(grid.available()) == 23


# ---------------------------------------------------------------- quests


def test_containment_protocol_marks_one_tile_per_floor():
    p = _player("DLCHumanBoyUnlock")
    for stage in (1, 4):
        p.run.stage = stage
        g = _ctx(p)
        g.grid = _letters()
        g.grid.at(0, 0).destroyed = True
        g.grid.at(1, 1).required = True
        gridgen.challenge_adjustments(g)
        marked = [t for t in g.grid.tiles if t.required]
        assert len(marked) == stage and not g.grid.at(0, 0).required
        assert {id(t) for t in marked} == {id(t) for t in p.run.active_challenges[0].required_tiles}
        gridgen.challenge_adjustments(g)  # a new grid starts over
        assert sum(t.required for t in g.grid.tiles) == stage


def test_key_to_the_basement_curses_every_tile():
    grid = gridgen.generate_basic_grid(_ctx(_player("CursedClubhouseChallenge")), 5, 5, [])
    assert all(t.glyph != C.G_LETTER for t in grid.tiles)
    assert len({t.glyph for t in grid.tiles}) >= 6


def test_sudoku_in_the_void_numbers_the_edge():
    p = _player("Sudoku", "CallOfTheVoid")
    grid = gridgen.generate_basic_grid(_ctx(p), 5, 5, [])
    assert sorted(t.number for t in GU.edge_tiles(grid)) == list(range(1, 17))
    middle = [t for t in grid.tiles if t.in_void]
    assert len(middle) == 9 and all(t.glyph == C.G_LETTER for t in middle)


@pytest.mark.parametrize("quests", [("MunchTime",), ("MunchTime", "SicilianDefense")])
def test_munch_time_path_covers_the_grid(quests):
    p = _player(*quests)
    grid = gridgen.generate_basic_grid(_ctx(p), 5, 5, [])
    path = p.run.active_challenges[0].path
    assert len(path) == 25 == len(set(path))
    knight = len(quests) > 1
    for i, (x, y) in enumerate(path[1:], 1):
        near = {tuple(sorted((abs(x - a), abs(y - b)))) for a, b in path[:i]}
        assert (1, 2) in near if knight else near & {(0, 1), (1, 1)}
    assert len(grid.available()) == 25


# ---------------------------------------------------------------- scatter


def _bracket_grid(symbol: str) -> GridData:
    grid = _letters()
    grid.at(2, 2).set_bracket(symbol)
    return grid


@pytest.mark.parametrize("symbol", ["(", ")"])
def test_hamburger_puts_brackets_next_to_their_partner(symbol):
    """A bracket goes next to one that faces the same way as ``open_bracket`` says the game looks for."""
    near = {(x, y) for x in (1, 2, 3) for y in (1, 2, 3)} - {(2, 2)}
    for held in (True, False):
        g = _ctx(_player(stamps=["Hamburger"] if held else []), Rng(4))
        hits = {True: set(), False: set()}
        for open_bracket in (True, False):
            for _ in range(200):
                g.grid = _bracket_grid(symbol)
                t = GU.tile_for_item_scatter(g, C.NORMAL, C.G_BRACKET, open_bracket=open_bracket)
                hits[open_bracket].add((t.x, t.y))
        # IsCloseBracket(tile) != isOpenBracket: an open bracket looks for open ones.
        assert hits[symbol == "("] == near if held else hits[True] - near
        assert hits[symbol != "("] - near


def test_hamburger_and_saxophone_combine():
    sax = make_item("Saxophone")
    sax.relevant_colours = [C.BLUE]
    g = _ctx(_player(stickers=[sax], stamps=["Hamburger"]), Rng(4))
    hits = set()
    for _ in range(100):
        g.grid = _bracket_grid("(")
        g.grid.at(4, 2).tile_type = C.BLUE
        t = GU.tile_for_item_scatter(g, C.BLUE, C.G_BRACKET, open_bracket=True)
        hits.add((t.x, t.y))
    assert hits == {(3, 1), (3, 2), (3, 3)}


def test_glyph_scatter_avoids_lowercase_letters():
    g = _ctx(_player(), Rng(4))
    for _ in range(50):
        g.grid = _letters(3)
        for t in g.grid.tiles[1:]:
            t.set_lowercase("b")
        assert GU.tile_for_item_scatter(g, C.NORMAL, C.G_DICE) is g.grid.tiles[0]
    # A colour without a glyph does not care.
    assert GU.tile_for_item_scatter(_lower(g), C.RED, C.G_NONE) is not None


def _lower(g):
    for t in g.grid.tiles:
        t.set_lowercase("b")
    return g


# ---------------------------------------------------------------- whole runs


@pytest.mark.parametrize("hourglass", [False, True])
def test_generate_grid_with_everything(hourglass):
    """A grid with the bag, Mammoth, an eel and quests on: the same seed gives the same grid."""
    def build():
        stamps = ["AntiqueClock", "Hamburger"] + (["Hourglass"] if hourglass else [])
        p = _player("DLCHumanBoyUnlock", stickers=["Mammoth", "TollingBell", "BoonOfTheMorayEel", "SaguaroSeedling"], stamps=stamps)
        p.run.stage = 3
        p.run.custom_bag_tiles = _bag(12)
        g = _ctx(p, Rng("all"))
        gridgen.generate_grid(g, 5, 5, [BossModifier("PrismaticBeanBoss")])
        return [(t.x, t.y, t.glyph, t.letter, t.tile_type, t.forever, t.custom_bag, t.required, t.cactus_bonus)
                for t in g.grid.tiles]

    a, b = build(), build()
    assert a == b
    assert sum(r[7] for r in a) == 3
    assert any(r[6] for r in a)


def test_glyph_tables_match_the_decompile():
    """Faces and pools of the pickers against the decompiled tables."""
    import re
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "docs/game-research/_decompiled/dlc"
    if not src.exists():
        pytest.skip("no decompile here")

    def strings(text):
        return [s.encode("utf-16", "surrogatepass").decode("utf-16") if "\\u" not in s
                else re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), s).encode("utf-16", "surrogatepass").decode("utf-16")
                for s in re.findall(r'"([^"]*)"', text)]

    def block(name, start, end="};"):
        text = (src / name).read_text(encoding="utf-8-sig")
        i = text.index(start)
        return text[i:text.index(end, i)]

    assert tuple(strings(block("Dice.cs", "DiceCharacters ="))) == glyphs.DICE
    assert tuple(strings(block("HyperCurse.cs", "SelectedHyperCurseSymbols"))) == glyphs.HYPER_CURSE_SYMBOLS
    assert tuple(strings(block("Zodiac.cs", "OrderedZodiacSymbols"))) == glyphs.ZODIAC_SIGNS
    assert tuple(strings(block("Zodiac.cs", "AnimalSigns"))) == glyphs.ANIMAL_SIGNS
    assert strings(block("Zodiac.cs", "> ElementalSymbols")) == [glyphs.ELEMENT_EMOJI[e] for e in glyphs.ELEMENTS]
    assert tuple(strings(block("Wires.cs", "WireConnections"))) == glyphs.WIRES
    assert tuple(strings(block("Dominoes.cs", "NonBlankDominoStrings"))) == glyphs.NON_BLANK_DOMINOES
    for e, signs in glyphs.ZODIAC_ELEMENTS.items():
        text = block("Zodiac.cs", "> ZodiacElements")
        row = re.search(rf"Element\.{e.capitalize()},\s*new List<string> {{([^}}]*)}}", text)
        assert strings(row[1]) == list(signs)
    text = block("Dominoes.cs", " BlankDominoStrings")
    blanks = re.findall(r"new List<int> { (\d), (\d) },\s*new List<string> {([^}]*)}", text)
    assert [(int(a), int(b)) for a, b, _ in blanks] == list(glyphs._BLANK)
    assert [tuple(strings(s)) for _, _, s in blanks] == list(glyphs._BLANK.values())
