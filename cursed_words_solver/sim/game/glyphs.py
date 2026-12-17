"""DLC glyph tables and random pickers.

Ported from ``dlc/Dice.cs``, ``Dominoes.cs``, ``Wires.cs``, ``Zodiac.cs``, ``Brackets.cs`` and
``HyperCurse.cs``. A glyph's face is the symbol string the game keeps in ``Tile.Letter``; the
symbols and decoders are the engine's (``engine.model``), so exports decode identically there.

Every picker draws from the RNG exactly as the game does (one ``Range`` per
``Utilities.GetRandom``, over the same list in the same order, duplicates included).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from cursed_words_solver.engine.model import (
    DICE_CHARS,
    DICE_NUMBER,
    DIRECTION_OFFSETS,
    WIRE_CONNECTIONS,
    ZODIAC_ANIMALS,
    ZODIAC_DIRECTION,
    ZODIAC_ELEMENTS,
    ZODIAC_ORDER,
    domino_values,
    zodiac_element,
    zodiac_position,
)

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.core import Rng

__all__ = [
    "ANIMAL_SIGNS", "BRACKETS", "DICE", "DIRECTION_OFFSETS", "DOMINOES_BY_NUMBER", "ELEMENTS", "ELEMENT_EMOJI",
    "HYPER_CURSE_SYMBOLS", "L_WIRE", "I_WIRE", "T_WIRE", "NON_BLANK_DOMINOES", "NON_BLANK_DOUBLES",
    "NON_BLANK_DOMINOES_BY_NUMBER", "WIRES", "WIRE_CONNECTIONS", "ZODIAC_DIRECTION", "ZODIAC_ELEMENTS", "ZODIAC_SIGNS",
    "cycle_animal_sign", "cycle_element", "dice_pips", "domino_by_pips", "domino_by_values", "domino_pips",
    "domino_symbol", "domino_values", "is_animal_sign", "is_close_bracket", "is_open_bracket", "random_bracket",
    "random_dice", "random_domino", "random_domino_with_side", "random_double_domino", "random_element",
    "random_hyper_curse", "random_wire", "random_zodiac", "random_zodiac_from_element", "zodiac_element",
    "zodiac_position",
]


def _pick(rng: "Rng", seq):
    """``Utilities.GetRandom``."""
    return seq[rng.range(0, len(seq))]


# ---------------------------------------------------------------------------- dice

DICE = tuple(DICE_CHARS[i] for i in range(1, 7))


def dice_pips(symbol: str) -> int:
    """``Dice.GetDiceNumberFromCharacter`` (0 when not a die)."""
    return DICE_NUMBER.get(symbol, 0)


def random_dice(rng: "Rng") -> str:
    """The face ``Tile.SetRandomDice`` draws: ``DiceCharacters[Range(1, 7)]``."""
    return DICE_CHARS[rng.range(1, 7)]


# ---------------------------------------------------------------------------- dominoes


def domino_symbol(low: int, high: int) -> str:
    """The horizontal tile (low left, high right): the only orientation the game stores."""
    return chr(0x1F031 + 7 * low + high)


def _strings(low: int, high: int) -> tuple[str, ...]:
    # Doubles are listed once, every other domino twice (so it is twice as likely).
    return (domino_symbol(low, high),) * (1 if low == high else 2)


# NonBlankDominoStrings / BlankDominoStrings in source order.
_NON_BLANK = {(a, b): _strings(a, b) for a in range(1, 7) for b in range(a, 7)}
_BLANK = {(0, b): _strings(0, b) for b in range(7)}

NON_BLANK_DOMINOES = tuple(s for v in _NON_BLANK.values() for s in v)
NON_BLANK_DOUBLES = tuple(s for (a, b), v in _NON_BLANK.items() if a == b for s in v)
NON_BLANK_DOMINOES_BY_NUMBER = {i: tuple(s for k, v in _NON_BLANK.items() if i in k for s in v) for i in range(1, 7)}
DOMINOES_BY_NUMBER = {
    i: NON_BLANK_DOMINOES_BY_NUMBER.get(i, ()) + tuple(s for k, v in _BLANK.items() if i in k for s in v)
    for i in range(7)
}


def domino_pips(symbol: str) -> int:
    """``Dominoes.GetPipCount``."""
    a, b = domino_values(symbol)
    return a + b if a >= 0 else 0


def random_domino(rng: "Rng") -> str:
    """``GetRandomDomino``: never a blank-sided one."""
    return _pick(rng, NON_BLANK_DOMINOES)


def random_domino_with_side(rng: "Rng", side: int) -> str:
    """``GetRandomDominoWithSpecificSide`` (blank halves only when ``side`` is 0)."""
    return _pick(rng, DOMINOES_BY_NUMBER[0] if side == 0 else NON_BLANK_DOMINOES_BY_NUMBER[side])


def random_double_domino(rng: "Rng") -> str:
    """``GetRandomDoubleDomino`` (no double blank)."""
    return _pick(rng, NON_BLANK_DOUBLES)


def domino_by_values(rng: "Rng", low: int, high: int) -> str:
    """``GetDominoByValues`` ("" when no such pair in this order)."""
    strings = _BLANK.get((low, high)) if low == 0 or high == 0 else _NON_BLANK.get((low, high))
    return _pick(rng, strings) if strings else ""


def domino_by_pips(rng: "Rng", pips: int) -> str:
    """``GetDominoBasedOnPipCount``: pair first, then its string; above 12 counts as 12,
    negative gives the double six."""
    if pips <= 1:
        for (a, b), strings in _BLANK.items():
            if a + b == pips:
                return _pick(rng, strings)
        return domino_symbol(6, 6)
    pips = min(pips, 12)
    return _pick(rng, _pick(rng, [v for (a, b), v in _NON_BLANK.items() if a + b == pips]))


# ---------------------------------------------------------------------------- wires

WIRES = tuple(WIRE_CONNECTIONS)  # Dictionary order: L, I, T
L_WIRE, I_WIRE, T_WIRE = WIRES


def random_wire(rng: "Rng") -> str:
    """``Wires.GetRandomWire``."""
    return _pick(rng, WIRES)


# ---------------------------------------------------------------------------- zodiac

ZODIAC_SIGNS = ZODIAC_ORDER  # OrderedZodiacSymbols
ANIMAL_SIGNS = ZODIAC_ANIMALS
ELEMENTS = ("water", "air", "fire", "earth")  # ElementalSymbols.Keys order
ELEMENT_EMOJI = {"water": "\U0001f4a7", "air": "☁️", "fire": "\U0001f525", "earth": "\U0001f30d"}
_CYCLE = {"fire": "water", "water": "air", "air": "earth", "earth": "fire"}


def random_zodiac(rng: "Rng") -> str:
    """``Zodiac.GetRandomSymbol``."""
    return _pick(rng, ZODIAC_SIGNS)


def random_element(rng: "Rng") -> str:
    """``Zodiac.GetRandomElement``."""
    return _pick(rng, ELEMENTS)


def random_zodiac_from_element(rng: "Rng", element: str, existing: Iterable[str] = ()) -> str:
    """``GetRandomSymbolFromElement`` (both overloads): signs in ``existing`` are avoided
    unless that leaves none."""
    signs = list(ZODIAC_ELEMENTS[element])
    for s in existing:
        if s in signs:
            signs.remove(s)
    return _pick(rng, signs or ZODIAC_ELEMENTS[element])


def cycle_element(element: str) -> str:
    """``Zodiac.CycleElement`` ("" = None)."""
    return _CYCLE.get(element, "")


def is_animal_sign(symbol: str) -> bool:
    return symbol in ANIMAL_SIGNS


def cycle_animal_sign(symbol: str) -> str:
    """``Zodiac.CycleAnimalSign``."""
    if symbol not in ANIMAL_SIGNS:
        return ""
    return ANIMAL_SIGNS[(ANIMAL_SIGNS.index(symbol) + 1) % len(ANIMAL_SIGNS)]


# ---------------------------------------------------------------------------- brackets

BRACKETS = ("(", ")")


def is_close_bracket(symbol: str) -> bool:
    """``Brackets.IsCloseBracket`` (first character only)."""
    return bool(symbol) and symbol[0] == ")"


def is_open_bracket(symbol: str) -> bool:
    return bool(symbol) and symbol[0] == "("


def random_bracket(rng: "Rng") -> str:
    """``Brackets.GetRandomBracket`` is not random: it alternates "(" and ")" through the
    process-wide ``NextBracketIsOpen``. The flag lives on the run's ``Rng``
    (``next_bracket_open``), so copies of a game each carry their own. No draw."""
    is_open = getattr(rng, "next_bracket_open", True)
    rng.next_bracket_open = not is_open
    return "(" if is_open else ")"


# ---------------------------------------------------------------------------- hyper-curse

# HyperCurse.SelectedHyperCurseSymbols (cuneiform), in source order.
HYPER_CURSE_SYMBOLS = tuple(chr(0x12000 + o) for o in (
    0x048, 0x09D, 0x199, 0x042, 0x009, 0x017, 0x02E, 0x075, 0x153, 0x35F,
    0x147, 0x028, 0x105, 0x2D8, 0x30E, 0x393, 0x117, 0x387, 0x03F, 0x107,
))


def random_hyper_curse(rng: "Rng") -> str:
    """``HyperCurse.GetRandomHyperCurseSymbol``."""
    return _pick(rng, HYPER_CURSE_SYMBOLS)
