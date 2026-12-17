"""DLC items, part A: Dice, Dominoes, Wires, Brackets and Lowercase.

The non-scoring hooks of these five archetypes (``_decompiled/dlc/<Class>.cs``, v5.17), with the
game's RNG call order. Scoring lives in ``engine``; a class without hooks or counters of its own
(Badminton Racket, Taxi, Zap, ...) needs only its catalog row and is not listed here.

Counters use the game's field names, which the engine reads. Those that only change when a word
is scored or a grid is rerolled (Wheel Of Fortune, Life Belt, Dead Battery, Basket, Racehorse,
Yin Yang's pip count) are just declared here.
"""

from __future__ import annotations

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import glyphs, pools
from cursed_words_solver.sim.game.core import Rng, Tile, adjacent_tiles
from cursed_words_solver.sim.game.grid_util import GenCtx, edge_tiles, tile_for_item_scatter
from cursed_words_solver.sim.game.items import Item, _archetype_excluded, make_item, register, scatter_chain


def _pick(rng: Rng, seq: list):
    """``Utilities.GetRandom``."""
    return seq[rng.range(0, len(seq))]


def _with_glyph(g: GenCtx, glyph: str) -> list[Tile]:
    return [t for t in g.grid.available() if t.get_glyph() == glyph]


def _scatter_dice(g: GenCtx, colour: str, face: int) -> None:
    t = tile_for_item_scatter(g, colour, C.G_DICE)
    if t is not None:
        t.set_dice(face)
        t.tile_type = colour


def _scatter_bracket(g: GenCtx, colour: str) -> Tile | None:
    """The bracket is taken (they alternate open / close) even when no tile is left for it."""
    bracket = glyphs.random_bracket(g.rng)
    t = tile_for_item_scatter(g, colour, C.G_BRACKET, open_bracket=glyphs.is_open_bracket(bracket))
    if t is not None:
        t.set_bracket(bracket)
        t.tile_type = colour
    return t


# ---------------------------------------------------------------------------- Dice


@register
class EurekaLemon(Item):
    """Dice and dominoes adding up to exactly ``var`` pips."""

    game_class = "EurekaLemon"

    def start_of_grid(self, g: GenCtx) -> None:
        kinds = [C.G_DOMINO]
        if not _archetype_excluded(g.player, "Dice"):
            kinds.append(C.G_DICE)
        left = self.var(0)
        while left > 0:
            kind = C.G_DICE if left == 1 else _pick(g.rng, kinds)
            if kind == C.G_DICE:
                pips = g.rng.range(1, min(left + 1, 7))
            else:
                # never a domino that leaves a single pip
                pips = left if left < 4 else _pick(g.rng, [p for p in range(2, min(left, 12) + 1) if p != left - 1])
                domino = glyphs.domino_by_pips(g.rng, pips)
            t = tile_for_item_scatter(g, C.NORMAL, kind)
            if t is None:
                break
            if kind == C.G_DICE:
                t.set_dice(pips)
            else:
                t.set_domino(domino)
            left -= pips


@register
class FingersCrossed(Item):
    game_class = "FingersCrossed"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(g.rng.range(1, 7)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is not None:
                t.set_item(pools.random_dice_build_item(g.rng, g.player))


@register
class Football(Item):
    game_class = "Football"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            _scatter_dice(g, self.relevant_colours[0], 1)


@register
class Racehorse(Item):
    game_class = "Racehorse"

    def init_fields(self) -> None:
        self.fields["AccumulatedValue"] = 0
        self.fields["RemainingRerolls"] = 1

    def start_of_encounter(self, player, rng: Rng) -> None:
        self.fields["RemainingRerolls"] = self.var(0)


@register
class RockClimber(Item):
    game_class = "RockClimber"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in _with_glyph(g, C.G_DICE):
            if glyphs.dice_pips(t.letter) == 1:
                t.set_dice(6)


@register
class ScaredToLook(Item):
    """Dice until one shows a 6, at most 25."""

    game_class = "ScaredToLook"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(25):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DICE)
            if t is not None:
                face = g.rng.range(1, 7)
                t.set_dice(face)
                if face == 6:
                    break


@register
class SkiBoots(Item):
    game_class = "SkiBoots"

    def start_of_grid(self, g: GenCtx) -> None:
        for face in range(1, min(self.var(0), 6) + 1):
            _scatter_dice(g, self.relevant_colours[0], face)


@register
class Strawberry(Item):
    """``n`` dice that all show ``n``; from level 6 on, more and more sixes."""

    game_class = "Strawberry"

    def start_of_grid(self, g: GenCtx) -> None:
        var = self.var(0)
        face = g.rng.range(min(var, 6), min(var + 2, 6) + 1)
        for _ in range(var if var >= 6 else face):
            _scatter_dice(g, self.relevant_colours[0], face)


@register
class WheelOfFortune(Item):
    game_class = "WheelOfFortune"

    def init_fields(self) -> None:
        self.fields["BreakChance"] = 1
        self.fields["Broken"] = False


@register
class YinYang(Item):
    """±15 when a reroll brings more / fewer pips than the grid it replaced, whose count the
    reroll stored in ``PreviousPipCount``."""

    game_class = "YinYang"

    def init_fields(self) -> None:
        self.fields["PreviousPipCount"] = 0
        self.fields["Multiplier"] = 100

    def final_start_of_grid(self, g: GenCtx) -> None:
        if not g.is_reroll:
            return
        pips = sum(glyphs.domino_pips(t.letter) for t in _with_glyph(g, C.G_DOMINO))
        pips += sum(glyphs.dice_pips(t.letter) for t in _with_glyph(g, C.G_DICE))
        before = self.fields["PreviousPipCount"]
        if pips != before:
            self.fields["Multiplier"] += 15 if pips > before else -15


# ---------------------------------------------------------------------------- Dominoes


@register
class Bubbles(Item):
    """Dominoes with an empty side, each next to a domino-build item."""

    game_class = "Bubbles"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DOMINO)
            if t is None:
                continue
            t.set_domino(glyphs.random_domino_with_side(g.rng, 0))
            near = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM, adjacent_tiles(g.grid, t.x, t.y, g.player))
            if near is not None:
                near.set_item(pools.random_domino_build_item(g.rng, g.player))


@register
class BulletTrain(Item):
    game_class = "BulletTrain"

    def start_of_grid(self, g: GenCtx) -> None:
        colour = self.relevant_colours[0]
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, colour, C.G_DOMINO)
            if t is not None:
                t.set_domino(glyphs.random_domino_with_side(g.rng, 1))
                t.tile_type = colour


@register
class Cookie(Item):
    game_class = "Cookie"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DOMINO)
            if t is not None:
                t.set_domino(glyphs.random_domino_with_side(g.rng, 0))


@register
class CrossedFlags(Item):
    game_class = "CrossedFlags"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DOMINO)
            if t is not None:
                t.set_domino(glyphs.random_double_domino(g.rng))


@register
class Motorcycle(Item):
    game_class = "Motorcycle"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(3):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_DOMINO)
            if t is not None:
                t.set_domino(glyphs.domino_by_pips(g.rng, g.rng.range(6, 13)))


@register
class RaceCar(Item):
    """Each domino turns a neighbour into a die or a number showing one of its sides."""

    game_class = "RaceCar"

    def start_of_grid(self, g: GenCtx) -> None:
        for domino in _with_glyph(g, C.G_DOMINO):
            near = [t for t in adjacent_tiles(g.grid, domino.x, domino.y, g.player) if t.get_glyph() != C.G_DOMINO]
            if not near:
                continue
            letters = [t for t in near if t.get_glyph() == C.G_LETTER and not t.is_lowercase_letter()]
            t = _pick(g.rng, letters or near)
            as_dice = g.rng.range(0, 2) == 0
            face = g.rng.range(1, 7)
            values = glyphs.domino_values(domino.letter)
            if any(values):
                i = g.rng.range(0, 2)
                face = values[i] or values[1 - i]
            if as_dice:
                t.set_dice(face)
            else:
                t.set_number(face)


@register
class Squid(Item):
    game_class = "Squid"

    def start_of_grid(self, g: GenCtx) -> None:
        for colour in self.relevant_colours[:2]:
            t = tile_for_item_scatter(g, colour, C.G_DOMINO)
            if t is not None:
                t.set_random_domino(g.rng)
                t.tile_type = colour


@register
class TeddyBear(Item):
    """Every domino loses one of its sides."""

    game_class = "TeddyBear"

    def start_of_grid(self, g: GenCtx) -> None:
        left = [t for t in _with_glyph(g, C.G_DOMINO) if 0 not in glyphs.domino_values(t.letter)]
        while left:
            t = left.pop(g.rng.range(0, len(left)))
            t.set_domino(glyphs.domino_by_values(g.rng, 0, _pick(g.rng, glyphs.domino_values(t.letter))))


@register
class Tube(Item):
    """A chain of dominoes whose touching sides match."""

    game_class = "Tube"

    def start_of_grid(self, g: GenCtx) -> None:
        chain = scatter_chain(g, self.var(0))
        if not chain:
            return
        side = g.rng.range(1, 7)
        for t in chain:
            domino = glyphs.random_domino_with_side(g.rng, side)
            low, high = glyphs.domino_values(domino)
            side = high if low == side else low
            t.tile_type = self.relevant_colours[0]
            t.set_domino(domino)


# ---------------------------------------------------------------------------- Wires


@register
class DeadBattery(Item):
    game_class = "DeadBattery"

    def init_fields(self) -> None:
        self.fields["StoredWireCount"] = 0

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.fields["StoredWireCount"]):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_WIRE)
            if t is None:
                return
            t.set_wire(glyphs.random_wire(g.rng))


@register
class ElectricPlug(Item):
    """Wires on the edge of the grid."""

    game_class = "ElectricPlug"

    def start_of_grid(self, g: GenCtx) -> None:
        colour = self.relevant_colours[0]
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, colour, C.G_WIRE, edge_tiles(g.grid))
            if t is not None:
                t.set_wire(glyphs.random_wire(g.rng))
                t.tile_type = colour


@register
class Headphones(Item):
    """Pairs of the same wire-build item."""

    game_class = "Headphones"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            kind = pools.random_wire_build_item(g.rng, g.player).game_class
            for _ in range(2):
                t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
                if t is not None:
                    t.set_item(make_item(kind))


@register
class NatH1(Item):
    game_class = "NatH1"
    WIRES = {"l": glyphs.L_WIRE, "i": glyphs.I_WIRE, "t": glyphs.T_WIRE}

    def start_of_grid(self, g: GenCtx) -> None:
        for t in _with_glyph(g, C.G_LETTER):
            wire = self.WIRES.get(t.srep())
            if wire is not None:
                t.set_wire(wire)


@register
class Satellite(Item):
    game_class = "Satellite"

    def start_of_grid(self, g: GenCtx) -> None:
        colour = self.relevant_colours[0]
        for wire in (glyphs.L_WIRE, glyphs.I_WIRE, glyphs.T_WIRE):
            t = tile_for_item_scatter(g, colour, C.G_WIRE)
            if t is not None:
                t.set_wire(wire)
                t.tile_type = colour


@register
class Screwdriver(Item):
    """A chain of neighbouring wires."""

    game_class = "Screwdriver"

    def start_of_grid(self, g: GenCtx) -> None:
        chain = scatter_chain(g, self.var(0))
        if not chain:
            return
        if len(chain) <= 9:
            g.rng.range(1, 11 - len(chain))  # rolled like Ten-pin Bowling's first number, and unused
        for t in chain:
            t.tile_type = self.relevant_colours[0]
            t.set_wire(glyphs.random_wire(g.rng))


@register
class TrustyWrench(Item):
    game_class = "TrustyWrench"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in _with_glyph(g, C.G_WIRE):
            t.set_wire(glyphs.T_WIRE)


# ---------------------------------------------------------------------------- Brackets


@register
class BactrianCamel(Item):
    """Open brackets down the left edge, close brackets down the right one."""

    game_class = "BactrianCamel"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in g.grid.available():
            if t.x == 0:
                t.set_bracket("(")
            elif t.x == g.grid.width - 1:
                t.set_bracket(")")


@register
class Basket(Item):
    """Every bracket is worth the stored score."""

    game_class = "Basket"

    def init_fields(self) -> None:
        self.fields["Score"] = 0

    def start_of_grid(self, g: GenCtx) -> None:
        score = self.fields["Score"]
        for t in _with_glyph(g, C.G_BRACKET):
            t.value_modifier = 0
            value = t.get_value(g.player)
            t.value_modifier = score + value if t.tile_type == C.VOID else score - value


@register
class Bouquet(Item):
    """Brackets in different colours of the run; a new colour once they run out."""

    game_class = "Bouquet"

    def start_of_grid(self, g: GenCtx) -> None:
        run = g.player.run
        colours = list(run.available_colours)
        for _ in range(self.var(0)):
            colour = _pick(g.rng, colours) if colours else run.get_new_tile_colour(g.rng)
            if _scatter_bracket(g, colour) is not None and colour in colours:
                colours.remove(colour)


@register
class BowlAndSpoon(Item):
    game_class = "BowlAndSpoon"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(len(_with_glyph(g, C.G_BRACKET)) // 2):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_ITEM)
            if t is not None:
                t.set_item(pools.random_brackets_item(g.rng, g.player))


@register
class Dolphin(Item):
    """Brackets, each next to a blank."""

    game_class = "Dolphin"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = _scatter_bracket(g, self.relevant_colours[0])
            if t is None:
                continue
            near = tile_for_item_scatter(g, C.NORMAL, C.G_BLANK, adjacent_tiles(g.grid, t.x, t.y, g.player))
            if near is not None:
                near.set_glyph(C.G_BLANK)


@register
class DoubleVision(Item):
    game_class = "DoubleVision"

    def start_of_grid(self, g: GenCtx) -> None:
        for t in _with_glyph(g, C.G_BRACKET):
            if len(t.letter) == 1:
                t.set_bracket(t.letter * 2)


@register
class LifeBelt(Item):
    game_class = "LifeBelt"

    def init_fields(self) -> None:
        self.fields["EmptyPairsSubmitted"] = 0


@register
class Lotus(Item):
    game_class = "Lotus"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            bracket = glyphs.random_bracket(g.rng)
            t = tile_for_item_scatter(g, C.NORMAL, C.G_BRACKET, open_bracket=glyphs.is_open_bracket(bracket))
            if t is not None:
                t.set_bracket(bracket * 2)  # keeps the tile's colour


@register
class Programmer(Item):
    """A bracket for the consumables rack."""

    game_class = "Programmer"

    def start_of_grid(self, g: GenCtx) -> None:
        t = Tile()
        t.set_bracket(glyphs.random_bracket(g.rng))
        g.add_to_rack(t)


@register
class WiltedFlower(Item):
    game_class = "WiltedFlower"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            _scatter_bracket(g, self.relevant_colours[0])


# ---------------------------------------------------------------------------- Lowercase


@register
class Crayon(Item):
    """A lowercase a, b, c, ..."""

    game_class = "Crayon"

    def start_of_grid(self, g: GenCtx) -> None:
        for letter in "abcdefghijklmnopqrstuvwxyz"[: max(0, self.var(0))]:
            t = tile_for_item_scatter(g, C.NORMAL, C.G_LETTER)
            if t is not None:
                t.set_lowercase(letter)
                t.tile_type = self.relevant_colours[0]


@register
class Juggler(Item):
    """Lowercase copies of the letters on the consumables rack."""

    game_class = "Juggler"

    def start_of_grid(self, g: GenCtx) -> None:
        for src in [t for t in g.rack if t is not None and t.get_glyph() == C.G_LETTER]:
            t = tile_for_item_scatter(g, src.tile_type, C.G_LETTER, None, src.is_suited_card())
            if t is None:
                return
            t.set_as_copy(src, False)
            t.lowercase = True
            t.already_on_rack = False
            t.was_consumable = True


@register
class Peanuts(Item):
    game_class = "Peanuts"

    def start_of_grid(self, g: GenCtx) -> None:
        for _ in range(self.var(0)):
            t = tile_for_item_scatter(g, C.NORMAL, C.G_LETTER)
            if t is not None:
                t.set_lowercase(C.random_letter_weighted(g.rng))


@register
class Surfer(Item):
    """The middle row, when the grid has one."""

    game_class = "Surfer"

    def start_of_grid(self, g: GenCtx) -> None:
        if g.grid.height % 2 == 0:
            return
        for t in g.grid.available():
            if t.y == g.grid.height // 2:
                t.set_lowercase(C.random_letter_weighted(g.rng))
                t.tile_type = self.relevant_colours[0]
