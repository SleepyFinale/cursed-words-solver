"""DLC items, part B: Zodiac, Hypercurse, Numbers, Boons, forever tiles, the rest, and the pins.

The non-scoring hooks of these classes (``_decompiled/dlc/<Class>.cs``, v5.17), with the game's
RNG call order. Scoring lives in ``engine``; a class without hooks or counters of its own (Comet,
Garlic, Bride, Department Store, ...) needs only its catalog row and is not listed here, nor are
the items that only a controller looks for (Antique Clock, Boon Of The Badger, Whiskey, ...).

Counters use the game's field names, which the engine reads. Those that only change when a word
is scored are just declared here. Elements are stored by their game name ("Fire").
"""

from __future__ import annotations

from typing import Iterable

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import glyphs, pools
from cursed_words_solver.sim.game.core import (
    GridData,
    Rng,
    Tile,
    ValueCtx,
    adjacent_tiles,
    easy_randomly_curse_tile,
    randomly_curse_tile,
)
from cursed_words_solver.sim.game.grid_util import GenCtx, shuffle, tile_for_item_scatter
from cursed_words_solver.sim.game.items import (
    Item,
    _add_colour,
    _is_open_bracket,
    _upgrade_scattered,
    adjacent_chain,
    register,
)

ELEMENTS = ("Fire", "Water", "Air", "Earth")  # the order most Zodiac items list them in
_NEGATIVES = (-1, -2, -3, -4, -5, -6, -7, -8, -9)


def _pick(rng: Rng, seq):
    """``Utilities.GetRandom``."""
    return seq[rng.range(0, len(seq))]


def _with_glyph(g: GenCtx, glyph: str) -> list[Tile]:
    return [t for t in g.grid.available() if t.get_glyph() == glyph]


def _is_element(symbol: str, element: str) -> bool:
    """``Zodiac.IsSymbolElement``."""
    return symbol in glyphs.ZODIAC_ELEMENTS.get(element.lower(), ())


def _sign_of(rng: Rng, element: str, existing: Iterable[str] = ()) -> str:
    """``Zodiac.GetRandomSymbolFromElement``."""
    return glyphs.random_zodiac_from_element(rng, element.lower(), existing)


def _scatter_random_negatives(g: GenCtx, count: int) -> None:
    """Negative numbers -1 to -9, all different until they run out."""
    left = list(_NEGATIVES)
    for _ in range(count):
        t = tile_for_item_scatter(g, C.NORMAL, C.G_NUMBER)
        if not left:
            left = list(_NEGATIVES)
        if t is not None:
            t.set_number(left.pop(g.rng.range(0, len(left))))


def _scatter_hyper_curses(g: GenCtx, colour: str, count: int, whitelist: list[Tile] | None = None) -> None:
    for _ in range(count):
        t = tile_for_item_scatter(g, colour, C.G_HYPER, whitelist)
        if t is not None:
            t.set_random_hyper_curse(g.rng)
            if colour != C.NORMAL:
                t.tile_type = colour


def _highest(tiles: list[Tile], ctx: ValueCtx, player) -> list[Tile]:
    """The tiles of ``tiles`` sharing the highest base score, in grid order."""
    values = [t.get_value(player, ctx) for t in tiles]
    top = max(values, default=None)
    return [t for t, v in zip(tiles, values) if v == top]


class _Rolled(Item):
    """An item whose constructor draws a state. ``make_item`` has no RNG, so the draw is
    ``roll_state``, run by whoever creates the item (``pools.create_item``)."""

    ROLLED: tuple[str, ...] = ()

    def roll_state(self, rng: Rng) -> None:
        raise NotImplementedError

    def fresh_copy(self) -> Item:
        """The game's new instance draws again; without an RNG here it keeps this one's draw,
        which is as random."""
        it = super().fresh_copy()
        for key in self.ROLLED:
            it.fields[key] = self.fields[key]
        return it


# ---------------------------------------------------------------------------- Zodiac


class _Element(_Rolled):
    """Man In The Moon and the others that follow one element (Zoologist: one animal sign).

    A frozen offer moves to the next one whenever the shop restocks. ``FOLLOWS``: the stickers
    first copy a held one's (Moon Rock, a stamp, looks for itself among the stickers, so it
    never does)."""

    KEY = "ChosenElement"
    ROLLED = ("ChosenElement",)
    FOLLOWS = False

    def init_fields(self) -> None:
        self.fields[self.KEY] = "None"

    def roll_state(self, rng: Rng) -> None:
        self.fields[self.KEY] = glyphs.random_element(rng).capitalize()

    def cycle(self) -> None:
        self.fields[self.KEY] = glyphs.cycle_element(str(self.fields[self.KEY]).lower()).capitalize() or "None"

    def make_reroll_check(self, player, rng: Rng) -> None:
        if not (self.FOLLOWS and pools.sync_with_held(self, player)):
            self.cycle()

    def chosen(self, rng: Rng) -> str:
        """The element / sign; drawn now if whoever created the item had no RNG to draw it."""
        if self.fields.get(self.KEY) in (None, "", "None"):
            self.roll_state(rng)
        return str(self.fields[self.KEY])


@register
class Compass(Item):
    """For every element, a zodiac-build item in front of one of its signs."""

    game_class = "Compass"

    def start_of_grid(self, g: GenCtx) -> None:
        wrap = bool(g.player.unpacked_of("HungrySnake"))
        for element in ELEMENTS:
            front: list[Tile] = []
            for sign in [t for t in _with_glyph(g, C.G_ZODIAC) if _is_element(t.letter, element)]:
                t = _tile_in_front(g.grid, sign, wrap)
                if t is not None and all(t is not f for f in front):
                    front.append(t)
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM, front)
            if t is not None:
                t.set_item(pools.mixed_zodiac_build_item(g.rng, g.player))


def _tile_in_front(grid: GridData, sign: Tile, wrap: bool) -> Tile | None:
    """``Zodiac.GetTilesInFront`` (it lists the middle tile once per offset)."""
    direction = glyphs.ZODIAC_DIRECTION[glyphs.zodiac_element(sign.letter)]
    dx, dy = glyphs.DIRECTION_OFFSETS[direction][1]
    x, y = sign.x + dx, sign.y + dy
    if wrap:
        x %= grid.width
    return grid.available_at(x, y) if grid.valid(x, y) else None


@register
class DesertIsland(_Rolled):
    game_class = "DesertIsland"
    ROLLED = ("ChosenElement1", "ChosenElement2")

    def init_fields(self) -> None:
        self.fields["ChosenElement1"] = "Air"
        self.fields["ChosenElement2"] = "Water"

    def roll_state(self, rng: Rng) -> None:
        for key in self.ROLLED:
            self.fields[key] = _pick(rng, ("Air", "Earth", "Fire", "Water"))

    def start_of_grid(self, g: GenCtx) -> None:
        self.roll_state(g.rng)


@register
class Horoscope(_Rolled):
    game_class = "Horoscope"
    ROLLED = ("_chosenHoroscope",)
    # _usageEnumValues order: aquarius, aries, cancer, capricorn, gemini, leo, libra, pisces, ...
    SIGNS = tuple(glyphs.ZODIAC_SIGNS[i] for i in (10, 0, 3, 9, 2, 4, 6, 11, 8, 7, 1, 5))

    def init_fields(self) -> None:
        self.fields["_chosenHoroscope"] = glyphs.ZODIAC_SIGNS[0]
        self.fields["AccumulatedValue"] = 0

    def roll_state(self, rng: Rng) -> None:
        self.fields["_chosenHoroscope"] = _pick(rng, self.SIGNS)

    def start_of_grid(self, g: GenCtx) -> None:
        self.roll_state(g.rng)


@register
class HoroscopeWriter(Item):
    """Scatters a sign for every time its name was submitted."""

    game_class = "HoroscopeWriter"
    WORDS = ("aries", "taurus", "gemini", "cancer", "leo", "virgo", "libra", "scorpio", "sagittarius",
             "capricorn", "aquarius", "pisces")

    def init_fields(self) -> None:
        self.fields["ZodiacCounts"] = {s: 0 for s in glyphs.ZODIAC_SIGNS}

    def accumulator_words(self) -> list[str]:
        return list(self.WORDS)

    def count_word(self, word: str | None, times: int = 1) -> None:
        """``ApplyWordBonus`` for a submission of the single word ``word``."""
        if word in self.WORDS:
            sign = glyphs.ZODIAC_SIGNS[self.WORDS.index(word)]
            counts = self.fields["ZodiacCounts"]
            counts[sign] = int(counts.get(sign, 0)) + times

    def start_of_grid(self, g: GenCtx) -> None:
        counts = self.fields["ZodiacCounts"]
        for sign in glyphs.ZODIAC_SIGNS:
            for _ in range(int(counts.get(sign, 0))):
                t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
                if t is not None:
                    t.set_zodiac(sign)


@register
class ManInTheMoon(_Element):
    game_class = "ManInTheMoon"
    FOLLOWS = True

    def start_of_grid(self, g: GenCtx) -> None:
        element = self.chosen(g.rng)
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(_sign_of(g.rng, element))


@register
class Medallion(_Rolled):
    game_class = "Medallion"
    ROLLED = ("_chosenElement",)

    def init_fields(self) -> None:
        self.fields["_chosenElement"] = "Fire"

    def roll_state(self, rng: Rng) -> None:
        self.fields["_chosenElement"] = _pick(rng, ELEMENTS)

    def start_of_grid(self, g: GenCtx) -> None:
        self.roll_state(g.rng)


@register
class MoonRock(_Element):
    game_class = "MoonRock"


@register
class NationalPark(Item):
    """One sign of every element."""

    game_class = "NationalPark"

    def start_of_grid(self, g: GenCtx) -> None:
        for element in ELEMENTS:
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(_sign_of(g.rng, element))


@register
class NightLife(_Element):
    """Signs of its element take the first colour, all others the second."""

    game_class = "NightLife"

    def start_of_grid(self, g: GenCtx) -> None:
        element = self.chosen(g.rng)
        for t in _with_glyph(g, C.G_ZODIAC):
            t.tile_type = self.relevant_colours[0 if _is_element(t.letter, element) else 1]


@register
class NorthWind(_Element):
    """Zodiac-build stickers, a level higher for every sign of its element beyond the first."""

    game_class = "NorthWind"
    FOLLOWS = True

    def start_of_grid(self, g: GenCtx) -> None:
        element = self.chosen(g.rng)
        signs = sum(1 for t in _with_glyph(g, C.G_ZODIAC) if _is_element(t.letter, element))
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is None:
                return  # the game would throw here (no tile left on the grid)
            t.set_item(pools.specific_zodiac_build_item(g.rng, g.player))
            _upgrade_scattered(t.item, max(signs - 1, 0))


@register
class ShootingStar(Item):
    """Two more signs of the most common element (a random one of those tied)."""

    game_class = "ShootingStar"

    def start_of_grid(self, g: GenCtx) -> None:
        counts: dict[str, int] = {}
        for t in _with_glyph(g, C.G_ZODIAC):
            element = glyphs.zodiac_element(t.letter)
            counts[element] = counts.get(element, 0) + 1
        if not counts:
            return
        top = max(counts.values())
        element = _pick(g.rng, [e for e, n in counts.items() if n == top])
        for _ in range(2):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(_sign_of(g.rng, element))


@register
class SnowStorm(Item):
    """Two signs that are not on the grid yet."""

    game_class = "SnowStorm"

    def start_of_grid(self, g: GenCtx) -> None:
        on_grid = {t.letter for t in _with_glyph(g, C.G_ZODIAC)}
        missing = [s for s in glyphs.ZODIAC_SIGNS if s not in on_grid]
        for _ in range(2):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC) if missing else None
            if t is not None:
                t.set_zodiac(missing.pop(g.rng.range(0, len(missing))))


@register
class Stopwatch(Item):
    game_class = "Stopwatch"

    def init_fields(self) -> None:
        self.fields["RequiredSigns"] = list(glyphs.ZODIAC_SIGNS)
        self.fields["Count"] = 0


@register
class Sunshine(Item):
    game_class = "Sunshine"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(glyphs.random_zodiac(g.rng))


@register
class Tsukimi(_Element):
    game_class = "Tsukimi"


@register
class Zoologist(_Element):
    """Copies of one animal sign."""

    game_class = "Zoologist"
    KEY = "ChosenSign"
    ROLLED = ("ChosenSign",)
    FOLLOWS = True
    # _usageEnumValues order: aries, cancer, capricorn, leo, pisces, scorpio, taurus.
    SIGNS = tuple(glyphs.ZODIAC_SIGNS[i] for i in (0, 3, 9, 4, 11, 7, 1))

    def roll_state(self, rng: Rng) -> None:
        self.fields["ChosenSign"] = _pick(rng, self.SIGNS)

    def cycle(self) -> None:
        self.fields["ChosenSign"] = glyphs.cycle_animal_sign(str(self.fields["ChosenSign"]))

    def start_of_grid(self, g: GenCtx) -> None:
        sign = self.chosen(g.rng)
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(sign)


# ---------------------------------------------------------------------------- Hypercurse


@register
class Bin(Item):
    """Random cursed tiles, a third of them hyper-cursed."""

    game_class = "Bin"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            tile = Tile()
            randomly_curse_tile(tile, g.rng, g.player, True)
            if g.rng.range(0, 3) == 0:
                tile = Tile()
                tile.set_random_hyper_curse(g.rng)
            target = tile_for_item_scatter(g, C.NORMAL, tile.get_glyph(), None, tile.is_suited_card(), _is_open_bracket(tile))
            if target is not None:
                tile.tile_type = target.tile_type
                if tile.suit == C.SUIT_NONE:
                    tile.set_suit(target.suit)
                target.set_as_copy(tile, False)


@register
class Clown(Item):
    """Hyper-curses in different colours of the run; a new colour once they run out."""

    game_class = "Clown"

    def start_of_grid(self, g: GenCtx) -> None:
        run = g.player.run
        colours = list(run.available_colours)
        for _ in range(self.var(0)):
            colour = _pick(g.rng, colours) if colours else run.get_new_tile_colour(g.rng)
            t = tile_for_item_scatter(g, colour, C.G_HYPER)
            if t is not None:
                t.tile_type = colour
                if colour in colours:
                    colours.remove(colour)
                t.set_random_hyper_curse(g.rng)


@register
class Dodo(Item):
    """Hyper-curses, then as many currencies (which first become hyper-curses too)."""

    game_class = "Dodo"

    def start_of_grid(self, g: GenCtx) -> None:
        _scatter_hyper_curses(g, C.NORMAL, self.var(0))
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_CURRENCY)
            if t is not None:
                t.set_random_hyper_curse(g.rng)
                t.set_currency(C.random_currency(g.rng))


@register
class Gloves(Item):
    game_class = "Gloves"

    def init_fields(self) -> None:
        self.fields["Count"] = 0


@register
class NoEntrySign(Item):
    """A whole row of hyper-curses (the row of a random tile)."""

    game_class = "NoEntrySign"

    def start_of_grid(self, g: GenCtx) -> None:
        tiles = g.grid.available()
        if not tiles:
            return
        row = _pick(g.rng, tiles).y
        for t in tiles:
            if t.y == row:
                t.set_random_hyper_curse(g.rng)


@register
class Spider(Item):
    """Hypercurse-build items, each with up to three hyper-curses around it."""

    game_class = "Spider"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is None:
                continue
            t.set_item(pools.random_hypercurse_build_item(g.rng, g.player))
            _scatter_hyper_curses(g, C.NORMAL, 3, adjacent_tiles(g.grid, t.x, t.y, g.player))


@register
class TemperTantrum(Item):
    game_class = "TemperTantrum"

    def start_of_grid(self, g: GenCtx) -> None:
        _scatter_hyper_curses(g, self.relevant_colours[0], self.var(0))


# ---------------------------------------------------------------------------- Numbers


@register
class BoonOfTheBison(Item):
    """Neighbouring numbers 6, 7, 8, 9, 10; with Magnet, next to a number if possible."""

    game_class = "BoonOfTheBison"

    def start_of_grid(self, g: GenCtx) -> None:
        tiles = shuffle(g.rng, list(g.grid.available()))
        letters = [t for t in tiles if t.get_glyph() == C.G_LETTER]
        first = letters
        if g.player.unpacked_of("Magnet"):
            near = {
                id(a)
                for n in g.grid.available() if n.get_glyph() in (C.G_NUMBER, C.G_FRACTION)
                for a in adjacent_tiles(g.grid, n.x, n.y, g.player) if a.get_glyph() == C.G_LETTER
            }
            first = [t for t in letters if id(t) in near]
        # The game tries the second and the last list twice over: a dead end rolls new shuffles.
        for pool in (first, letters, tiles, tiles):
            chain = adjacent_chain(g, pool, 5)
            if chain:
                for i, t in enumerate(chain):
                    t.set_number(6 + i)
                return


@register
class Dracula(Item):
    game_class = "Dracula"

    def start_of_grid(self, g: GenCtx) -> None:
        left = [t for t in g.grid.available() if t.is_number()]
        while left:  # one by one in a random order, which only the animation shows
            left.pop(g.rng.range(0, len(left))).tile_type = self.relevant_colours[0]


@register
class DropOfBlood(Item):
    """Every a, b and o turns into a negative number."""

    game_class = "DropOfBlood"

    def start_of_grid(self, g: GenCtx) -> None:
        left = list(_NEGATIVES)
        for t in g.grid.available():
            if not left:
                left = list(_NEGATIVES)
            if t.get_glyph() == C.G_LETTER and t.srep() in ("a", "b", "o"):
                t.set_number(left.pop(g.rng.range(0, len(left))))
                t.tile_type = self.relevant_colours[0]


@register
class Duck(Item):
    game_class = "Duck"

    def init_fields(self) -> None:
        self.fields["_targetNumber"] = 0  # never set in the game: numbers must add to 0


@register
class FrostBite(Item):
    game_class = "FrostBite"

    def init_fields(self) -> None:
        self.fields["Reduction"] = 0


@register
class Placebo(Item):
    """1, -1, 2, -2, ..."""

    game_class = "Placebo"

    def start_of_grid(self, g: GenCtx) -> None:
        for i in range(1, self.var(0) + 1):
            for number in (i, -i):
                t = tile_for_item_scatter(g, C.NORMAL, C.G_NUMBER)
                if t is not None:
                    t.set_number(number)


@register
class PlummetingAnchor(Item):
    """The negative numbers closest to zero that are not on the grid yet."""

    game_class = "PlummetingAnchor"

    def start_of_grid(self, g: GenCtx) -> None:
        on_grid = {t.number for t in _with_glyph(g, C.G_NUMBER)}
        colour = self.relevant_colours[0]
        for _ in range(self.var(0)):
            number = -1
            while number in on_grid:
                number -= 1
            t = tile_for_item_scatter(g, colour, C.G_NUMBER)
            if t is not None:
                t.tile_type = colour
                t.set_number(number)
                on_grid.add(number)


@register
class PolarBear(Item):
    """Tiles lose value for every negative number next to them."""

    game_class = "PolarBear"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in g.grid.available():
            cold = sum(1 for a in adjacent_tiles(g.grid, t.x, t.y, g.player)
                       if a.get_glyph() == C.G_NUMBER and a.number < 0)
            t.value_modifier -= self.var(0) * cold


@register
class Razor(Item):
    game_class = "Razor"

    def start_of_grid(self, g: GenCtx) -> None:
        _scatter_random_negatives(g, self.var(0))


@register
class Scientist(Item):
    """Negative numbers and coloured tiles."""

    game_class = "Scientist"

    def start_of_grid(self, g: GenCtx) -> None:
        _scatter_random_negatives(g, self.var(0))
        colour = self.relevant_colours[0]
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, colour, C.G_NONE)
            if t is not None:
                t.tile_type = colour


@register
class SilverLining(Item):
    game_class = "SilverLining"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in _with_glyph(g, C.G_NUMBER):
            if t.number < 0:
                t.tile_type = self.relevant_colours[0]


@register
class Snowflake(Item):
    """Colours one of the lowest numbers (nothing when they all have the colour)."""

    game_class = "Snowflake"

    def start_of_grid(self, g: GenCtx) -> None:
        low, tiles = 1000.0, []
        for t in g.grid.available():
            glyph = t.get_glyph()
            if glyph == C.G_NUMBER:
                value = float(t.number)
            elif glyph == C.G_FRACTION:
                value = t.fraction[0] / t.fraction[1]
            else:
                continue
            if value < low:
                low, tiles = value, [t]
            elif value == low:
                tiles.append(t)
        tiles = [t for t in tiles if not t.is_type(self.relevant_colours[0])]
        if tiles:
            _pick(g.rng, tiles).tile_type = self.relevant_colours[0]


# ---------------------------------------------------------------------------- Rainbow, Cursed


@register
class PartyTime(Item):
    """A tile of every colour."""

    game_class = "PartyTime"
    COLOURS = (C.BLUE, C.CACTUS, C.GLITCH, C.GOLD, C.GREEN, C.PINK, C.PURPLE, C.RED, C.SHINY, C.VOID, C.WHITE)

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            for colour in self.COLOURS:
                t = tile_for_item_scatter(g, colour, C.G_NONE)
                if t is not None:
                    t.tile_type = colour


@register
class Chopsticks(Item):
    """Pairs of the same easy cursed tile."""

    game_class = "Chopsticks"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            tile = Tile()
            easy_randomly_curse_tile(tile, g.rng, g.player)
            for _ in range(2):
                target = tile_for_item_scatter(g, C.NORMAL, tile.get_glyph(), None, tile.is_suited_card(), _is_open_bracket(tile))
                if target is not None:
                    tile.tile_type = target.tile_type
                    if tile.get_glyph() != C.G_CARD:
                        tile.set_suit(target.suit)
                    target.set_as_copy(tile, False)


# ---------------------------------------------------------------------------- Boons


@register
class BoonOfTheAxolotl(Item):
    """Q tiles, each with a U next to it."""

    game_class = "BoonOfTheAxolotl"

    def start_of_grid(self, g: GenCtx) -> None:
        done: set[int] = set()
        for _ in range(self.var(0)):
            q = tile_for_item_scatter(g, C.NORMAL, C.G_LETTER, [t for t in g.grid.available() if id(t) not in done])
            if q is None:
                continue
            q.set_letter("q")
            done.add(id(q))
            near = [t for t in adjacent_tiles(g.grid, q.x, q.y, g.player) if id(t) not in done]
            u = tile_for_item_scatter(g, C.NORMAL, C.G_BLANK, near)
            if u is not None:
                u.set_letter("u")
                done.add(id(u))


@register
class BoonOfTheBat(Item):
    game_class = "BoonOfTheBat"

    def init_fields(self) -> None:
        self.fields["Active"] = False

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["Active"] = True


@register
class BoonOfTheFox(Item):
    """Steals money at the start of every grid (rerolls included)."""

    game_class = "BoonOfTheFox"

    def init_fields(self) -> None:
        self.fields["MoneyStolen"] = 0

    def start_of_grid(self, g: GenCtx) -> None:
        # The money held before this grid's other gains and losses, which are paid out later.
        if g.player.money < 1:
            return
        stolen = min(g.player.money, self.var(0) // 5)
        g.earnings[self.name] = g.earnings.get(self.name, 0) - stolen
        g.add_money(-stolen)
        self.fields["MoneyStolen"] += stolen


@register
class BoonOfTheHyena(Item):
    game_class = "BoonOfTheHyena"

    def init_fields(self) -> None:
        self.fields["ItemsSold"] = 0


@register
class BoonOfTheMorayEel(Item):
    """Eats tiles, whose squares stay empty for the rest of the encounter."""

    game_class = "BoonOfTheMorayEel"

    def init_fields(self) -> None:
        self.fields["EatenCoordinates"] = []
        self.fields["TilesEaten"] = 0

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["EatenCoordinates"] = []

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            if len(g.grid.available()) < 2:
                break
            t = tile_for_item_scatter(g, C.NORMAL, C.G_BLANK)
            if t is not None:
                t.destroyed = True
                self.fields["EatenCoordinates"].append((t.x, t.y))
                self.fields["TilesEaten"] += 1


@register
class BoonOfTheYetiCrab(Item):
    """Takes the colour off random tiles."""

    game_class = "BoonOfTheYetiCrab"

    def init_fields(self) -> None:
        self.fields["ColoursRemoved"] = 0

    def start_of_grid(self, g: GenCtx) -> None:
        coloured = [t for t in g.grid.available() if not t.is_type(C.NORMAL)]
        for _ in range(min(self.var(0), len(coloured))):
            coloured.pop(g.rng.range(0, len(coloured))).tile_type = C.NORMAL
            self.fields["ColoursRemoved"] += 1


# ---------------------------------------------------------------------------- coloured and forever tiles


class _ColourScatter(Item):
    """Tiles of the item's colour, which joins the run's colours."""

    GLYPH = C.G_NONE

    def start_of_grid(self, g: GenCtx) -> None:
        colour = self.relevant_colours[0]
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, colour, self.GLYPH)
            if t is not None:
                t.tile_type = colour
                self.decorate(t, g)
                _add_colour(g.player, colour)

    def decorate(self, t: Tile, g: GenCtx) -> None:
        """What else the tile gets."""


@register
class Diplodocus(_ColourScatter):
    game_class = "Diplodocus"

    def decorate(self, t: Tile, g: GenCtx) -> None:
        t.set_forever(True)


@register
class GoldenEagle(_ColourScatter):
    game_class = "GoldenEagle"


@register
class Goose(_ColourScatter):
    game_class = "Goose"


@register
class Handbag(_ColourScatter):
    game_class = "Handbag"


@register
class Matcha(_ColourScatter):
    game_class = "Matcha"


@register
class PopStar(_ColourScatter):
    game_class = "PopStar"
    GLYPH = C.G_CURRENCY

    def decorate(self, t: Tile, g: GenCtx) -> None:
        t.set_currency(C.random_currency(g.rng))


@register
class Elephant(Item):
    """On the first grid, the tile with the highest base score becomes a forever tile."""

    game_class = "Elephant"

    def start_of_grid(self, g: GenCtx) -> None:
        if g.grid_number != 1:
            return
        best = _highest([t for t in g.grid.available() if not t.forever], ValueCtx(g.player), g.player)
        if best:
            _pick(g.rng, best).set_forever(True)


@register
class InfiniteLoop(Item):
    game_class = "InfiniteLoop"

    def init_fields(self) -> None:
        self.fields["ForeverTilesUsed"] = 0


@register
class Paintbrush(Item):
    """The first rack tiles placed in an encounter become forever tiles."""

    game_class = "Paintbrush"

    def init_fields(self) -> None:
        self.fields["ConvertedTilesThisEncounter"] = 0

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["ConvertedTilesThisEncounter"] = 0

    def convert(self, tile: Tile) -> bool:
        if int(self.fields["ConvertedTilesThisEncounter"]) >= self.var(0):
            return False
        tile.set_forever(True)
        self.fields["ConvertedTilesThisEncounter"] += 1
        return True


def consumable_placed(player, source: Tile, placed: Tile) -> None:
    """The item part of ``GridLayoutController.ApplyConsumableTile``: ``placed`` is the copy of
    the rack tile ``source`` that goes on the grid. A Paintbrush with uses left makes it a
    forever tile, and a cactus tile grows."""
    if not source.forever:
        for brush in player.unpacked_of("Paintbrush"):
            if brush.convert(placed):
                break
    if source.tile_type == C.CACTUS:
        seedling = any(i.relevant_colours and i.relevant_colours[0] == C.CACTUS for i in player.unpacked_of("SaguaroSeedling"))
        player.run.cactus_growth_level += 2 if seedling else 1
        placed.cactus_bonus = player.run.cactus_growth_level
        placed.has_cactus_bonus = True


@register
class Phoenix(Item):
    """Up to three tiles from the bag become forever tiles again."""

    game_class = "Phoenix"

    def start_of_grid(self, g: GenCtx) -> None:
        left = [t for t in g.grid.available() if t.custom_bag and not t.forever]
        for _ in range(min(3, len(left))):
            left.pop(g.rng.range(0, len(left))).set_forever(True)


@register
class TollingBell(Item):
    """Board generation adds ``var`` for every forever tile that comes out of the bag."""

    game_class = "TollingBell"

    def init_fields(self) -> None:
        self.fields["WordScoreBonus"] = 0


@register
class Turtle(Item):
    """Forever tiles holding a random item."""

    game_class = "Turtle"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is not None:
                t.set_item(pools.random_scattered_item(g.rng, g.player))
                t.set_forever(True)


# ---------------------------------------------------------------------------- the rest


@register
class CremeCaramel(Item):
    """Three letters act as wildcards; new ones every encounter (and first-grid reroll)."""

    game_class = "CremeCaramel"

    def init_fields(self) -> None:
        self.fields["ChosenLetters"] = ["c", "r", "e"]

    def start_of_grid(self, g: GenCtx) -> None:
        if g.grid_number != 1:
            return
        letters = list(C.LETTERS)
        self.fields["ChosenLetters"] = [letters.pop(g.rng.range(0, len(letters))) for _ in range(3)]


@register
class Elevator(Item):
    """Selling it upgrades a random sticker (never the left Human Hand)."""

    game_class = "Elevator"

    def sell_check(self, player, rng: Rng) -> None:
        stickers = [s for s in player.stickers_list(for_comparison=True) if s.game_class != "LeftHumanHand"]
        if stickers:
            pick = _pick(rng, stickers)
            pick.upgrade(0, rng=rng, player=player)
            pick.times_upgraded += 1


@register
class FlipFlop(Item):
    game_class = "FlipFlop"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is not None:
                t.set_item(pools.random_pool_item(g.rng, "ScoreInversionItems", g.player))


@register
class IceCube(Item):
    """Holds a level 3 copy of one of the shop's frozen stickers and acts as it."""

    game_class = "IceCube"

    def init_fields(self) -> None:
        self.frozen_item: Item | None = None

    def nested_items(self) -> list[Item]:
        return [self.frozen_item] if self.frozen_item is not None else []

    def start_of_encounter(self, player, rng: Rng) -> None:
        frozen = [offer.item for offer in player.frozen_stickers if offer is not None]
        if not frozen:
            self.frozen_item = None
            return
        held = self.frozen_item
        if held is not None and any(i.game_class == held.game_class for i in frozen):
            return
        item = _pick(rng, frozen).create_independent_copy()
        item.containing_ice_cube = self
        while item.level(0) < 3:
            item.upgrade(0, rng=rng, player=player)
        while item.level(0) > 3:
            item.downgrade(0)
        self.frozen_item = item


@register
class Karategi(Item):
    """A reroll sets a new multiplier: below or above 100, even odds."""

    game_class = "Karategi"

    def init_fields(self) -> None:
        self.fields["Multiplier"] = 100

    def start_of_grid(self, g: GenCtx) -> None:
        if g.is_reroll:
            low = g.rng.range(0, 2) == 0
            self.fields["Multiplier"] = g.rng.range(50, 100) if low else g.rng.range(100, 201)


@register
class LucrativeInvestment(Item):
    game_class = "LucrativeInvestment"

    def init_fields(self) -> None:
        self.fields["Count"] = 0


@register
class MagicBeans(Item):
    game_class = "MagicBeans"

    def init_fields(self) -> None:
        self.fields["WobblyCount"] = 1


@register
class MoonCake(Item):
    game_class = "MoonCake"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(3):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_CURRENCY)
            if t is not None:
                t.set_currency(C.random_currency(g.rng))


@register
class OilDrum(Item):
    """Copies the three tiles with the highest base scores onto other tiles."""

    game_class = "OilDrum"

    def start_of_grid(self, g: GenCtx) -> None:
        ctx = ValueCtx(g.player)
        left = g.grid.available()
        sources: list[Tile] = []
        while left and len(sources) < 3:
            src = _pick(g.rng, _highest(left, ctx, g.player))
            sources.append(src)
            left = [t for t in left if t is not src]
        for src in sources:
            t = tile_for_item_scatter(g, src.tile_type, src.get_glyph(), left, src.is_suited_card())
            if t is not None:
                t.set_as_copy(src, False)
                left = [o for o in left if o is not t]


@register
class Owl(Item):
    game_class = "Owl"

    def init_fields(self) -> None:
        self.fields["WordsSubmitted"] = 0


@register
class TakeshisCastle(Item):
    """Scattered stickers take the level of the current stage."""

    game_class = "TakeshisCastle"

    def start_of_grid(self, g: GenCtx) -> None:
        stage = g.player.run.stage
        for t in _with_glyph(g, C.G_ITEM):
            it = t.item
            if it is None or not it.is_sticker:
                continue
            while it.level(0) > stage:
                it.downgrade(0)
            while it.level(0) < stage:
                it.upgrade(0, rng=g.rng, player=g.player)


@register
class Yoyo(Item):
    """One more reroll per encounter; a grid reroll may lose all the money."""

    game_class = "Yoyo"

    def init_fields(self) -> None:
        self.fields["_hasGivenReroll"] = False

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["_hasGivenReroll"] = False

    def start_of_grid(self, g: GenCtx) -> None:
        if g.grid_number == 1 and not self.fields["_hasGivenReroll"]:
            g.rerolls_change += 1
            self.fields["_hasGivenReroll"] = True

    def make_reroll_check(self, player, rng: Rng) -> None:
        if rng.range(0, 100) == 0:
            player.change_money(-player.money)


# ---------------------------------------------------------------------------- pins


@register
class Conifer(Item):
    """Sandy Saguaro's DLC pin: forever tiles for the rack on the first grid."""

    game_class = "Conifer"

    def start_of_grid(self, g: GenCtx) -> None:
        if g.grid_number != 1:
            return
        from cursed_words_solver.sim.game.shop import shop_weighted_random_tile

        for _ in range(self.var(0)):
            t = shop_weighted_random_tile(g.rng, g.player)
            t.set_forever(True)
            g.add_to_rack(t)


@register
class EvilMonkey(Item):
    game_class = "EvilMonkey"

    def start_of_grid(self, g: GenCtx) -> None:
        _scatter_hyper_curses(g, C.NORMAL, self.var(0))


@register
class LightBulb(Item):
    """Wires next to the most common tiles of the grid."""

    game_class = "LightBulb"

    def upgrade(self, i=0, both=False, **kw) -> None:
        if both:
            self.upgrade(0)
            self.upgrade(1)
            return
        self._base_upgrade(i)
        if self.level(0) >= 2 and "WireGenerator" not in self.tags:
            self.tags.append("WireGenerator")
            self.function_tags.append("Scatterer")
        if self.level(1) >= 2 and "SpecificAdditive" not in self.function_tags:
            self.function_tags.append("SpecificAdditive")

    def start_of_grid(self, g: GenCtx) -> None:
        if self.var(0) < 1:
            return
        common = self.most_common_tiles(g.grid.available())
        ids = {id(t) for t in common}
        # A tile next to several of them is listed, and drawn, that many times.
        near = [a for t in common for a in adjacent_tiles(g.grid, t.x, t.y, g.player)]
        free = [t for t in near if id(t) not in ids]
        for _ in range(self.var(0)):
            for pool in (free, near):
                t = tile_for_item_scatter(g, C.NORMAL, C.G_WIRE, pool)
                if t is not None:
                    t.set_wire(glyphs.random_wire(g.rng))
                    del pool[next(i for i, p in enumerate(pool) if p is t)]
                    break

    @staticmethod
    def most_common_tiles(tiles: list[Tile]) -> list[Tile]:
        """``GetMostCommonTiles``: every tile whose face is on the grid most often (a face on
        more than 25 tiles does not count)."""
        faces: dict[tuple[str, str], list[Tile]] = {}
        for t in tiles:
            faces.setdefault((t.get_glyph(), t.srep()), []).append(t)
        top = max((len(v) for v in faces.values() if len(v) <= 25), default=0)
        return [t for v in faces.values() if len(v) == top for t in v]


@register
class MagnifyingGlass(Item):
    game_class = "MagnifyingGlass"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_LETTER)
            if t is not None:
                t.set_lowercase(C.random_letter_weighted(g.rng))


@register
class NestingDolls(Item):
    game_class = "NestingDolls"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            bracket = glyphs.random_bracket(g.rng)
            t = tile_for_item_scatter(g, C.NORMAL, C.G_BRACKET, open_bracket=glyphs.is_open_bracket(bracket))
            if t is not None:
                t.set_bracket(bracket)


@register
class PrismaticCrystal(Item):
    """Beans' DLC pin: tiles in different colours."""

    game_class = "PrismaticCrystal"

    def init_fields(self) -> None:
        self.fields["ChosenTileTypes"] = [
            C.RED, C.BLUE, C.VOID, C.SHINY, C.CACTUS, C.GOLD, C.GREEN, C.PINK, C.PURPLE, C.WHITE,
        ]

    def start_of_grid(self, g: GenCtx) -> None:
        colours = list(self.fields["ChosenTileTypes"])
        for _ in range(min(self.var(0), len(colours))):  # the game has no eleventh colour to give
            colour = colours.pop(g.rng.range(0, len(colours)))
            t = tile_for_item_scatter(g, colour, C.G_NONE)
            if t is not None:
                t.tile_type = colour
                _add_colour(g.player, colour)


@register
class Sparkles(Item):
    """Nina Nix's DLC pin: scatters a growing set of signs.

    ``SignsToScatter`` is that set; ``TileToAdd1`` / ``TileToAdd2`` are the signs the next
    upgrade of the first / second component adds. They are kept as exported tile rows."""

    game_class = "Sparkles"

    def init_fields(self) -> None:
        self.fields["SignsToScatter"] = []
        self.fields["TileToAdd1"] = None
        self.fields["TileToAdd2"] = None
        self.fields["MostRecentUpgrade"] = 0

    @property
    def signs(self) -> list[str]:
        return [row["letter"] for row in self.fields["SignsToScatter"]]

    @property
    def next_signs(self) -> tuple[str | None, str | None]:
        """What an upgrade of either component would add."""
        rows = (self.fields.get("TileToAdd1"), self.fields.get("TileToAdd2"))
        return tuple(row["letter"] if row else None for row in rows)

    @staticmethod
    def _row(sign: str) -> dict[str, str]:
        return {"glyph": "Zodiac", "letter": sign, "type": "Normal"}

    def upgrade(self, i=0, both=False, *, rng: Rng | None = None, player=None) -> None:
        for k in (0, 1) if both else (i,):
            self._base_upgrade(k)
            sign = self.next_signs[k]
            if sign is not None:
                self.fields["SignsToScatter"].append(self._row(sign))
        self.fields["MostRecentUpgrade"] = 1 if both else i
        if rng is not None:  # the next encounter draws them in any case
            self.populate_next(rng)

    def start_of_encounter(self, player, rng: Rng) -> None:
        if not self.fields["SignsToScatter"]:
            self.fields["SignsToScatter"].append(self._row(_sign_of(rng, ELEMENTS[rng.range(0, 4)])))
        self.populate_next(rng)

    def start_of_grid(self, g: GenCtx) -> None:
        for sign in self.signs:
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ZODIAC)
            if t is not None:
                t.set_zodiac(sign)

    def populate_next(self, rng: Rng) -> None:
        """``PopulateNextTileDraft``: with one element so far, that element and another one; then
        the missing elements; then any two. Signs the pin has are avoided."""
        signs = self.signs
        have = [glyphs.zodiac_element(s).capitalize() for s in signs]

        def add(slot: int, element: str) -> None:
            self.fields[f"TileToAdd{slot}"] = self._row(_sign_of(rng, element, signs))

        missing = [e for e in ELEMENTS if e not in have]
        if len(missing) in (3, 1):
            first = have[0] if len(missing) == 3 else missing[0]
            add(1, first)
            add(2, _pick(rng, [e for e in ELEMENTS if e != first]))
        elif len(missing) == 2:
            add(1, missing.pop(rng.range(0, 2)))
            add(2, missing.pop(rng.range(0, 1)))
        else:
            left = list(ELEMENTS)
            first, second = left.pop(rng.range(0, 4)), left.pop(rng.range(0, 3))
            add(1, first)
            add(2, second)


@register
class TennisBall(Item):
    """Bones the Dog's DLC pin: dice, and rerolls once per encounter."""

    game_class = "TennisBall"

    def init_fields(self) -> None:
        self.fields["_hasGivenRerolls"] = False

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["_hasGivenRerolls"] = False

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DICE)
            if t is not None:
                t.set_random_dice(g.rng)
        if g.grid_number == 1 and not self.fields["_hasGivenRerolls"]:
            g.rerolls_change += self.var(1)
            self.fields["_hasGivenRerolls"] = True


@register
class Thermometer(Item):
    """Different numbers from -1 to -6."""

    game_class = "Thermometer"

    def start_of_grid(self, g: GenCtx) -> None:
        left = [-1, -2, -3, -4, -5, -6]
        for _ in range(min(self.var(0), 6)):  # the game has no seventh number to give
            t = tile_for_item_scatter(g, C.NORMAL, C.G_NUMBER)
            if t is not None:
                t.set_number(left.pop(g.rng.range(0, len(left))))


@register
class Tram(Item):
    game_class = "Tram"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DOMINO)
            if t is not None:
                t.set_random_domino(g.rng)
