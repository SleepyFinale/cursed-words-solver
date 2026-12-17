"""Game-faithful core types: Unity RNG semantics, ``Tile``, ``GridData``, alphabet tables.

Ported from Assembly-CSharp (``Tile``, ``GridData``, ``Alphabet``/``EnglishDefaultAlphabet``,
``Currency``, ``ChessPieces``, ``PlayingCardUtility``). Names follow the game so the
item / boss / challenge ports read like the decompile.

Tile types and glyphs use the engine's lowercase strings (``engine.model``) so the
scoring bridge can hand tiles straight to the engine.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable

from cursed_words_solver.sim.game import glyphs

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.items import Item
    from cursed_words_solver.sim.game.player import Player

# ---------------------------------------------------------------------------- RNG


class Rng:
    """``UnityEngine.Random`` semantics on a seeded Python RNG."""

    # ``next_bracket_open``: the game's static ``Brackets.NextBracketIsOpen`` (see
    # ``glyphs.random_bracket``); kept with the stream so every copy of a game has its own.
    __slots__ = ("_r", "next_bracket_open")

    def __init__(self, seed: int | str | None = None) -> None:
        self._r = random.Random(seed)
        self.next_bracket_open = True

    def range(self, lo: int, hi: int) -> int:
        """``Random.Range(int, int)``: [lo, hi); returns lo when hi <= lo."""
        if hi <= lo:
            return lo
        return self._r.randrange(lo, hi)

    def range_f(self, lo: float, hi: float) -> float:
        """``Random.Range(float, float)``: inclusive."""
        return self._r.uniform(lo, hi)

    def value(self) -> float:
        """``Random.value``."""
        return self._r.random()

    def choice(self, seq):
        return seq[self.range(0, len(seq))]

    def fork(self, tag: str) -> "Rng":
        r = Rng(f"{self._r.random()}|{tag}")
        r.next_bracket_open = self.next_bracket_open
        return r

    def reseed(self, key: int | str) -> None:
        """Restart the stream from ``key`` in place (every holder of this Rng sees it)."""
        self._r.seed(key)

    def getstate(self):
        return self._r.getstate()

    def setstate(self, state) -> None:
        self._r.setstate(state)

    def mark(self, *where: object) -> None:
        """A point of the run where a new random source starts (node entry, a grid, a shop
        stock). No-op for the game's own stream: real runs draw exactly as the game does."""


class KeyedRng(Rng):
    """A sampled-future stream (``agent.determinize``): every ``mark(*where)`` restarts it from
    ``(key, *where)``, so each source is keyed by its position in the run, not by how much
    randomness earlier choices happened to consume. Two branches of one decision that reach
    the same shop / grid / node see the same stock / tiles (common random numbers that stay
    paired past the first divergent draw)."""

    __slots__ = ("key",)

    def __init__(self, key: str) -> None:
        super().__init__(f"{key}|start")
        self.key = key

    def mark(self, *where: object) -> None:
        self._r.seed("|".join([self.key, *map(str, where)]))


# ---------------------------------------------------------------------------- enums

NORMAL, RED, BLUE, PURPLE, GOLD, SHINY, VOID = "normal", "red", "blue", "purple", "gold", "shiny", "void"
WHITE, PINK, GREEN, CACTUS, GLITCH = "white", "pink", "green", "cactus", "glitch"
ALL_TILE_TYPES = (NORMAL, RED, BLUE, SHINY, VOID, CACTUS, PINK, GOLD, GREEN, PURPLE, WHITE, GLITCH)
GAME_TYPE_NAMES = {
    NORMAL: "Normal", RED: "Red", BLUE: "Blue", PURPLE: "Purple", GOLD: "Gold", SHINY: "Shiny",
    VOID: "Void", WHITE: "White", PINK: "Pink", GREEN: "Green", CACTUS: "Cactus", GLITCH: "Glitch",
}
TYPE_FROM_GAME = {v: k for k, v in GAME_TYPE_NAMES.items()}

G_LETTER, G_BLANK, G_NUMBER, G_FRACTION, G_CHESS = "letter", "blank", "number", "fraction", "chess"
G_CARD, G_CURRENCY, G_ARROW, G_ITEM, G_NONE = "bespoke_card", "currency", "arrow", "scattered_item", "none"
# DLC glyphs: the face is the symbol in ``Tile.letter`` (``glyphs.py``).
G_WIRE, G_DICE, G_HYPER, G_DOMINO, G_ZODIAC, G_BRACKET = "wire", "dice", "hyper_curse", "domino", "zodiac", "bracket"
GAME_GLYPH_NAMES = {
    G_LETTER: "Letter", G_BLANK: "Blank", G_NUMBER: "Number", G_FRACTION: "Fraction", G_CHESS: "Chess",
    G_CARD: "BespokeCard", G_CURRENCY: "Currency", G_ARROW: "Arrow", G_ITEM: "ScatteredItem", G_NONE: "None",
    G_WIRE: "Wire", G_DICE: "Dice", G_HYPER: "HyperCurse", G_DOMINO: "Domino", G_ZODIAC: "Zodiac", G_BRACKET: "Bracket",
}
GLYPH_FROM_GAME = {v: k for k, v in GAME_GLYPH_NAMES.items()}

SUIT_NONE, SUIT_JOKER = "none", "joker"
CLUBS, SPADES, HEARTS, DIAMONDS = "clubs", "spades", "hearts", "diamonds"
CARD_SUITS = (CLUBS, SPADES, HEARTS, DIAMONDS)  # PlayingCardUtility.CardSuits order

PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING = "pawn", "knight", "bishop", "rook", "queen", "king"
ALL_CHESS_PIECES = (PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING)
CHESS_VALUES = {"none": 0, PAWN: 1, KNIGHT: 3, BISHOP: 3, ROOK: 5, QUEEN: 9, KING: 15}

# CurseType
C_BLANK, C_NUMBER, C_CHESS, C_CARD, C_WOBBLY = "Blank", "Number", "Chess", "Card", "Wobbly"
C_CURRENCY, C_ARROW, C_ITEM = "Currency", "Arrow", "ScatteredItem"
C_WIRE, C_DICE, C_HYPER, C_DOMINO, C_BRACKET, C_ZODIAC = "Wire", "Dice", "Hyper", "Domino", "Bracket", "Zodiac"
_GLYPH_CURSE_TYPE = {
    G_CHESS: C_CHESS, G_CURRENCY: C_CURRENCY, G_ARROW: C_ARROW, G_NUMBER: C_NUMBER, G_FRACTION: C_NUMBER,
    G_BLANK: C_BLANK, G_ITEM: C_ITEM, G_DICE: C_DICE, G_WIRE: C_WIRE, G_ZODIAC: C_ZODIAC, G_BRACKET: C_BRACKET,
    G_DOMINO: C_DOMINO, G_HYPER: C_HYPER,
}

# ---------------------------------------------------------------------------- alphabet

# EnglishDefaultAlphabet (dictionary insertion order = a..z).
LETTERS = "abcdefghijklmnopqrstuvwxyz"
VOWELS = "aeiou"
CONSONANTS = "".join(c for c in LETTERS if c not in VOWELS)
LETTER_FREQUENCIES = {
    "a": 9, "b": 2, "c": 2, "d": 4, "e": 12, "f": 2, "g": 3, "h": 2, "i": 9, "j": 1,
    "k": 1, "l": 4, "m": 2, "n": 6, "o": 8, "p": 2, "q": 1, "r": 6, "s": 4, "t": 6,
    "u": 4, "v": 2, "w": 2, "x": 1, "y": 2, "z": 1,
}
ASCENSION_LETTER_FREQUENCIES = {
    "a": 7, "b": 2, "c": 2, "d": 4, "e": 8, "f": 2, "g": 3, "h": 2, "i": 6, "j": 3,
    "k": 3, "l": 4, "m": 2, "n": 6, "o": 6, "p": 2, "q": 2, "r": 6, "s": 4, "t": 6,
    "u": 4, "v": 3, "w": 3, "x": 3, "y": 3, "z": 2,
}
LETTER_VALUES = {
    "a": 1, "b": 3, "c": 3, "d": 2, "e": 1, "f": 4, "g": 2, "h": 4, "i": 1, "j": 8,
    "k": 5, "l": 1, "m": 3, "n": 1, "o": 1, "p": 3, "q": 10, "r": 1, "s": 1, "t": 1,
    "u": 1, "v": 4, "w": 4, "x": 8, "y": 4, "z": 10,
}
ASCENSION_LETTER_VALUES = {
    "a": 1, "b": 3, "c": 2, "d": 1, "e": 0, "f": 3, "g": 1, "h": 3, "i": 1, "j": 6,
    "k": 4, "l": 1, "m": 3, "n": 1, "o": 1, "p": 2, "q": 8, "r": 1, "s": 0, "t": 1,
    "u": 1, "v": 3, "w": 4, "x": 6, "y": 3, "z": 8,
}

FRACTIONS: dict[str, tuple[int, int]] = {
    "⅐": (1, 7), "⅑": (1, 9), "⅒": (1, 10), "½": (1, 2), "⅓": (1, 3), "⅔": (2, 3),
    "¼": (1, 4), "¾": (3, 4), "⅕": (1, 5), "⅖": (2, 5), "⅗": (3, 5), "⅘": (4, 5),
    "⅙": (1, 6), "⅚": (5, 6), "⅛": (1, 8), "⅜": (3, 8), "⅝": (5, 8), "⅞": (7, 8),
}
FRACTION_SYMBOL = {v: k for k, v in FRACTIONS.items()}
FRACTIONS_BY_VALUE: dict[int, tuple[str, ...]] = {
    1: ("⅐", "⅑", "⅒", "⅓", "¼", "⅕", "⅙", "⅛", "½"),
    2: ("½", "⅔", "⅖"),
    3: ("⅓", "⅔", "¾", "⅗", "⅜"),
    4: ("¼", "¾", "⅘"),
    5: ("⅕", "⅖", "⅗", "⅘", "⅝"),
    6: ("⅙", "⅚"),
    7: ("⅐", "⅞"),
    8: ("⅛", "⅜", "⅝", "⅞"),
    9: ("⅑",),
    10: ("⅒",),
}

# Currency.CurrencyLetters (insertion order).
CURRENCY_LETTERS = {
    "฿": "b", "₡": "c", "€": "e", "₣": "f", "₲": "g", "₭": "k", "₦": "n", "₱": "p",
    "$": "s", "₮": "t", "₩": "w", "¥": "y",
}
CURRENCY_FROM_LETTER = {v: k for k, v in CURRENCY_LETTERS.items()}


def weighted_pick(rng: Rng, weights: dict[str, int], keys: Iterable[str] | None = None) -> str:
    """``GetRandom*Weighted``: one ``Range(0, total)`` roll walked in dict order."""
    items = [(k, w) for k, w in weights.items() if keys is None or k in keys]
    total = sum(w for _, w in items)
    roll = rng.range(0, total)
    for k, w in items:
        if roll < w:
            return k
        roll -= w
    raise AssertionError("weights exhausted")


def random_letter_weighted(rng: Rng, ascension: bool = False) -> str:
    return weighted_pick(rng, ASCENSION_LETTER_FREQUENCIES if ascension else LETTER_FREQUENCIES)


def random_consonant_weighted(rng: Rng) -> str:
    return weighted_pick(rng, LETTER_FREQUENCIES, CONSONANTS)


def random_vowel_weighted(rng: Rng) -> str:
    return weighted_pick(rng, LETTER_FREQUENCIES, VOWELS)


def random_fraction(rng: Rng) -> tuple[int, int]:
    keys = list(FRACTIONS)
    return FRACTIONS[keys[rng.range(0, len(keys))]]


def random_currency(rng: Rng) -> str:
    keys = list(CURRENCY_LETTERS)
    return keys[rng.range(0, len(keys))]


def random_chess_piece(rng: Rng) -> tuple[str, bool]:
    piece = ALL_CHESS_PIECES[rng.range(0, len(ALL_CHESS_PIECES))]
    return piece, rng.range(0, 2) == 0


def random_card_suit(rng: Rng) -> str:
    return CARD_SUITS[rng.range(0, len(CARD_SUITS))]


# ---------------------------------------------------------------------------- what tiles read off the player


def handbag_aliases(items: Iterable["Item"]) -> dict[str, frozenset[str]] | None:
    """Handbag (``Tile.IsTileType``): tiles of its first colour also count as its other two."""
    out: dict[str, frozenset[str]] = {}
    for it in items:
        if it.game_class == "Handbag" and len(it.relevant_colours) >= 3:
            c = it.relevant_colours
            out[c[0]] = out.get(c[0], frozenset()) | {c[1], c[2]}
    return out or None


def _counts_as(tile_type: str, tt: str, aliases: dict[str, frozenset[str]] | None) -> bool:
    if tile_type == PURPLE and tt in (RED, BLUE):
        return True
    if aliases and tt in aliases.get(tile_type, ()):
        return True
    return tile_type == tt


class ValueCtx:
    """The player state ``Tile.GetValue`` reads, gathered once for many tiles."""

    __slots__ = ("zero", "eagles", "shields", "gold", "letters", "aliases")

    def __init__(self, player: "Player") -> None:
        run = player.run
        items = player.all_items_unpacked_shallow()
        self.zero = run is not None and run.challenge_is("TheBonesRound")
        self.eagles: dict[str, int] = {}
        self.shields: list[tuple[str, int]] = []
        for it in items:
            cls = it.game_class
            if cls == "EmptyPlate":
                self.zero = True
            elif cls == "GoldenEagle" and it.relevant_colours:
                self.eagles.setdefault(it.relevant_colours[0], it.var(0) // 2 + 1)
            elif cls == "Shield" and it.relevant_colours:
                self.shields.append((it.relevant_colours[0], it.var(0)))
        # Beans 2 (Prismatic Crystal pin): gold counts the wallet's colours, not money.
        crystal = player.pin is not None and player.pin.game_class == "PrismaticCrystal"
        self.gold = len(getattr(player, "colour_cash", ())) if crystal else player.money
        self.letters = ASCENSION_LETTER_VALUES if (run is not None and run.ascension >= 3) else LETTER_VALUES
        self.aliases = handbag_aliases(items)


# Items ``Tile.IsDisplayingAsVariableLetter`` looks for; the first group by their colours.
_WOBBLY_COLOURED = frozenset({"Flamingo", "RedEnvelope", "SpicyPepper", "Automobile", "CreepyCrawly"})
_WOBBLY = _WOBBLY_COLOURED | {
    "EvilMonkey", "Bagel", "MolluscShell", "MoonCake", "ShoshinshaMark", "CremeCaramel", "SluggishZombie", "Jellyfish",
    "CardShark", "Chameleon", "Queen", "Coral", "TestTube", "Syringe", "Microscope", "NumbersBunchOfGrapes",
}
_CHAMELEON = {
    RED: "r", BLUE: "b", VOID: "v", SHINY: "s", GREEN: "g", PINK: "p", GOLD: "g", WHITE: "w", CACTUS: "c",
    PURPLE: "p", GLITCH: "g",
}
_CARD_SHARK = {CLUBS: "c", DIAMONDS: "d", HEARTS: "h", SPADES: "s"}


class WobblyCtx:
    """Item classes and colours ``IsDisplayingAsVariableLetter`` reads, for one word list."""

    __slots__ = ("classes", "colours", "monkey")

    def __init__(self, player: "Player", extra_items: Iterable["Item"] = (), word_tiles: Iterable["Tile"] = ()) -> None:
        base = player.all_items() + [i for i in extra_items if i is not None]
        items = list(base)
        for cls in ("RandomAccessMemory", "Snapshot", "IceCube"):
            holder = next((i for i in base if i.game_class == cls), None)
            if holder is not None:
                items.extend(n for n in holder.nested_items() if n is not None)
        items.extend(t.item for t in word_tiles if t.get_glyph() == G_ITEM and t.item is not None)
        # Colours are collected before Frankenstein's items join the list, so a stitched
        # Flamingo / Red Envelope... contributes its class but not its colours.
        self.colours: dict[str, list[str]] = {}
        for i in items:
            if i.game_class in _WOBBLY_COLOURED:
                self.colours.setdefault(i.game_class, []).extend(i.relevant_colours)
        for fr in base:
            if fr.game_class == "Frankenstein":
                items.extend(n for n in fr.nested_items() if n is not None)
        self.classes = {i.game_class for i in items} & _WOBBLY
        self.monkey = next((i.var(1) for i in items if i.game_class == "EvilMonkey"), 0)


def _index_of(tiles: list["Tile"], tile: "Tile") -> int:
    return next((k for k, t in enumerate(tiles) if t is tile), -1)


def _bracket_depth(tiles: Iterable["Tile"]) -> int:
    """Open brackets left after ``tiles`` (``GetBracketDepth`` / ``InBracket``: stray closers ignored)."""
    depth = 0
    for t in tiles:
        if t.get_glyph() == G_BRACKET:
            for ch in t.letter:
                depth = max(0, depth - 1) if ch == ")" else depth + 1
    return depth


# ---------------------------------------------------------------------------- Tile


@dataclass(eq=False)
class Tile:
    """``Tile`` (game coordinates: x right, y up from the bottom row)."""

    glyph: str = G_LETTER
    letter: str = ""
    number: int = -1000
    fraction: tuple[int, int] | None = None
    suit: str = SUIT_NONE
    piece: str = "none"
    white: bool = False
    item: "Item | None" = None  # ScatteredItem
    tile_type: str = NORMAL
    value_modifier: int = 0
    has_cactus_bonus: bool = False
    cactus_bonus: int = 0  # the whole value of a cactus tile (set by the cactus check)
    empty: bool = False
    x: int = -100
    y: int = -100
    was_consumable: bool = False
    destroyed: bool = False  # HasBeenDestroyed
    crossed_out: bool = False
    in_void: bool = False  # IsInTheVoid
    gone: bool = False
    inverted: bool = False
    selling_prevented: bool = False
    number_go_up_middle: bool = False
    safe_from_destruction: bool = False
    was_glitch: bool = False
    already_on_rack: bool = False
    sandy_boss_tile: bool = False
    lowercase: bool = False  # IsLowerCase (a lowercase *letter* also needs glyph Letter)
    forever: bool = False  # IsForeverTile: joins the custom bag once submitted
    custom_bag: bool = False  # IsCustomBagTile: this tile came out of the bag
    colour_cash: bool = False  # IsColourCash
    required: bool = False  # IsRequiredTile (Containment Protocol)
    rotation: int = 0  # wire Rotation (selection state; 0 on a fresh grid)
    # Handbag colours (``handbag_aliases``) while this tile is in play; see ``sync_type_aliases``.
    type_aliases: dict[str, frozenset[str]] | None = None
    # Arrow glyph direction lives in ``letter`` like the game.

    # -- copies -----------------------------------------------------------------

    def get_copy(self, is_consumable: bool) -> "Tile":
        """``Tile.GetCopy`` (scattered items re-instantiated at component-0 level; the cactus
        bonus, required mark and rotation stay behind)."""
        t = Tile()
        t.letter = self.letter
        t.number = self.number
        t.fraction = self.fraction
        t.tile_type = self.tile_type
        t.x, t.y = self.x, self.y
        if self.piece != "none":
            t.piece, t.white = self.piece, self.white
        if self.item is not None:
            t.item = self.item.fresh_copy()
        t.glyph = self.glyph
        t.suit = self.suit
        t.value_modifier = self.value_modifier
        t.was_consumable = is_consumable
        t.already_on_rack = self.already_on_rack
        t.sandy_boss_tile = self.sandy_boss_tile
        t.lowercase = self.lowercase
        t.custom_bag = self.custom_bag
        t.set_forever(self.forever)
        t.empty = self.empty
        t.type_aliases = self.type_aliases
        return t

    def set_as_copy(self, other: "Tile", change_coords: bool) -> None:
        """``Tile.SetAsCopy``."""
        self.letter = other.letter
        self.number = other.number
        self.fraction = other.fraction
        self.piece, self.white = other.piece, other.white
        self.tile_type = other.tile_type
        self.empty = other.empty or self.empty
        self.set_forever(other.forever)
        self.custom_bag = other.custom_bag
        if other.item is not None:
            self.item = other.item.fresh_copy()
        self.glyph = other.get_glyph()
        if change_coords:
            self.x, self.y = other.x, other.y
        self.set_suit(other.suit)
        self.value_modifier = other.value_modifier
        self.already_on_rack = other.already_on_rack
        self.sandy_boss_tile = other.sandy_boss_tile
        self.lowercase = other.lowercase
        if other.type_aliases is not None:
            self.type_aliases = other.type_aliases

    def is_copy(self, other: "Tile") -> bool:
        return (
            self.glyph == other.get_glyph()
            and self.srep() == other.srep()
            and self.tile_type == other.tile_type
            and self.suit == other.suit
        )

    # -- glyph ------------------------------------------------------------------

    def get_glyph(self) -> str:
        """``GetGlyphType``: gone / void / destroyed tiles report Letter."""
        if self.in_void or self.gone or self.destroyed:
            return G_LETTER
        return self.glyph

    def is_number(self) -> bool:
        return self.glyph in (G_NUMBER, G_FRACTION)

    def is_chess(self) -> bool:
        return self.glyph == G_CHESS

    def is_blank(self) -> bool:
        return self.glyph == G_BLANK

    def is_lowercase_letter(self) -> bool:
        """``IsLowerCaseLetter``."""
        return self.lowercase and self.glyph == G_LETTER

    def set_glyph(self, glyph: str) -> None:
        self.glyph = glyph
        self.value_modifier = 0
        if self.suit == SUIT_JOKER:
            self.suit = SUIT_NONE

    def set_letter(self, letter: str) -> None:
        self.set_glyph(G_LETTER)
        self.letter = letter

    def set_number(self, n: int) -> None:
        self.set_glyph(G_NUMBER)
        self.number = int(n)

    def set_fraction(self, nums: tuple[int, int]) -> None:
        self.set_glyph(G_FRACTION)
        self.fraction = (int(nums[0]), int(nums[1]))

    def set_chess(self, piece: str, white: bool) -> None:
        if piece != "none":
            self.set_glyph(G_CHESS)
            self.piece, self.white = piece, white

    def set_currency(self, symbol: str) -> None:
        self.set_glyph(G_CURRENCY)
        self.letter = symbol

    def set_dice(self, face: str | int) -> None:
        """``SetDice`` (the symbol, or the game's 1-6)."""
        self.set_glyph(G_DICE)
        self.letter = glyphs.DICE[face - 1] if isinstance(face, int) else face

    def set_random_dice(self, rng: Rng) -> None:
        self.set_dice(glyphs.random_dice(rng))

    def set_domino(self, symbol: str) -> None:
        self.set_glyph(G_DOMINO)
        self.letter = symbol

    def set_random_domino(self, rng: Rng) -> None:
        self.set_domino(glyphs.random_domino(rng))

    def set_wire(self, symbol: str) -> None:
        self.set_glyph(G_WIRE)
        self.letter = symbol

    def set_zodiac(self, symbol: str) -> None:
        self.set_glyph(G_ZODIAC)
        self.letter = symbol

    def set_bracket(self, symbol: str) -> None:
        self.set_glyph(G_BRACKET)
        self.letter = symbol

    def set_hyper_curse(self, symbol: str) -> None:
        self.set_glyph(G_HYPER)
        self.letter = symbol

    def set_random_hyper_curse(self, rng: Rng) -> None:
        self.set_hyper_curse(glyphs.random_hyper_curse(rng))

    def set_lowercase(self, letter: str) -> None:
        """``SetToBeLowerCase``. Nothing in the game clears the flag again: a lowercase tile
        that later gets another letter (or glyph) stays flagged."""
        self.set_glyph(G_LETTER)
        self.letter = letter.lower()
        self.lowercase = True

    def set_forever(self, forever: bool) -> None:
        """``SetIsForeverTile``: empty, void and destroyed tiles can't become forever tiles."""
        if not forever or not (self.empty or self.in_void or self.destroyed):
            self.forever = forever

    def set_item(self, item: "Item") -> None:
        self.set_glyph(G_ITEM)
        self.item = item

    def set_suit(self, suit: str) -> None:
        if self.get_glyph() != G_CARD or suit == SUIT_JOKER:
            self.suit = suit

    def set_empty(self, empty: bool) -> None:
        if empty:
            self.letter = ""
        self.empty = empty

    def get_number(self) -> int:
        if self.glyph != G_NUMBER:
            raise ValueError("not a number tile")
        return self.number

    def number_float(self) -> float:
        if self.glyph == G_NUMBER:
            return float(self.number)
        a, b = self.fraction or (0, 1)
        return a / b

    def is_suited_card(self) -> bool:
        return self.suit not in (SUIT_NONE, SUIT_JOKER)

    def is_type(self, tt: str) -> bool:
        """``IsTileType``: purple counts as red and blue; Handbag adds its colours."""
        return _counts_as(self.tile_type, tt, self.type_aliases)

    @property
    def coords(self) -> tuple[int, int]:
        return (self.x, self.y)

    def srep(self, for_word: bool = False) -> str:
        """``GetStringRepresentation`` (display strings simplified to symbols)."""
        g = self.glyph
        if g == G_CARD and self.suit == SUIT_JOKER:
            return "!" if for_word else "🃏"
        if g == G_LETTER:
            if self.lowercase and self.letter == "l" and not for_word:
                return "<lower:l>"  # font-tagged in the game: not the same text as a plain l
            return (self.letter or "").lower()
        if g in (G_WIRE, G_DICE):
            return self.letter
        if g in (G_DOMINO, G_ZODIAC):
            return "*" if for_word else self.letter
        if g == G_HYPER:
            return "#" if for_word else self.letter
        if g == G_BRACKET:
            return "" if for_word else self.letter
        if g in (G_CURRENCY, G_ARROW):
            return (self.letter or "").lower() if for_word else (self.letter or "")
        if g == G_FRACTION:
            return "!" if for_word else FRACTION_SYMBOL.get(self.fraction or (0, 0), "")
        if g == G_NUMBER:
            return "!" if for_word else str(self.number)
        if g == G_CHESS:
            return "!" if for_word else f"{'w' if self.white else 'b'}{self.piece}"
        if g == G_BLANK:
            return "?"
        if g == G_ITEM:
            return "!" if for_word else f"[{self.item.game_class if self.item else ''}]"
        if g == G_NONE:
            return ""
        return (self.letter or "").lower()

    # -- value ------------------------------------------------------------------

    def get_value(self, player: "Player", ctx: ValueCtx | None = None) -> int:
        """``Tile.GetValue`` (ScorePacket as Python int). Valuing many tiles for one player
        state: share one ``ValueCtx(player)``."""
        if ctx is None:
            ctx = ValueCtx(player)
        g, tt = self.glyph, self.tile_type
        if ctx.zero or self.gone or self.in_void or self.destroyed or g == G_ITEM:
            return 0
        if tt in ctx.eagles:
            return ctx.gold * ctx.eagles[tt]
        if tt == SHINY:
            return 50
        if tt == CACTUS:
            return self.cactus_bonus if self.has_cactus_bonus else 0
        for colour, value in ctx.shields:
            if _counts_as(tt, colour, ctx.aliases):
                return value
        if tt == GOLD:
            return ctx.gold
        result = 0
        if g == G_LETTER:
            result = ctx.letters.get(self.srep(True), 0)
        elif g == G_NUMBER:
            result = self.number
        elif g == G_FRACTION:
            result = sum(self.fraction or (0, 0))
        elif g == G_DICE:
            result = glyphs.dice_pips(self.letter)
        elif g == G_CHESS:
            result = CHESS_VALUES.get(self.piece, 0)
        elif g == G_DOMINO:
            result = glyphs.domino_pips(self.letter)
        if tt in (RED, BLUE):
            result += 1
        elif tt == PURPLE:
            result += 2
        result += self.value_modifier
        if tt == VOID:
            result *= -1
        return result

    def change_value_modifier(self, change: int) -> None:
        self.value_modifier += int(change)

    def multiply_tile_value(self, multiplier: int, player: "Player") -> None:
        v = self.get_value(player)
        if self.tile_type == VOID:
            self.value_modifier -= v * (multiplier - 1)
        else:
            self.value_modifier += v * (multiplier - 1)

    # -- curses -----------------------------------------------------------------

    def is_variable_letter(
        self,
        player: "Player",
        extra_items: Iterable["Item"] = (),
        word_tiles: list["Tile"] | None = None,
        grid: "GridData | None" = None,
        selection: list["Tile"] | None = None,
        ctx: WobblyCtx | None = None,
    ) -> bool:
        """``IsDisplayingAsVariableLetter`` (wobbly).

        ``word_tiles``: the word list the caller passes (Evil Monkey and Bagel read positions in
        it, and its scattered items count); ``grid``: the current grid (Shoshinsha Mark);
        ``selection``: the tiles selected on screen (Mollusc Shell). ``ctx`` (built for the same
        player, extra items and word) saves the inventory walk when testing many tiles.
        """
        g = self.glyph
        if self.suit == SUIT_JOKER or g in (
            G_BLANK, G_CHESS, G_ARROW, G_ITEM, G_WIRE, G_DICE, G_ZODIAC, G_BRACKET, G_DOMINO,
        ):
            return False
        word = word_tiles or []
        if ctx is None:
            ctx = WobblyCtx(player, extra_items, word)
        has = ctx.classes
        if not has:
            return False
        rep = self.srep()
        is_letter = g == G_LETTER

        def coloured(cls: str) -> bool:
            return cls in has and any(self.is_type(c) for c in ctx.colours.get(cls, ()))

        def not_number(n: int) -> bool:
            if g == G_NUMBER:
                return self.number != n
            return g != G_FRACTION or n not in (self.fraction or ())

        if "EvilMonkey" in has:
            # The wildcard positions; a tile not in the word yet is about to take the next one.
            pos = _index_of(word, self)
            if 6 - ctx.monkey <= (len(word) if pos < 0 else pos) < 6:
                return True
        if "Bagel" in has and (not is_letter or rep != "a"):
            pos = _index_of(word, self)
            if _bracket_depth(word) > 0 or (pos >= 0 and _bracket_depth(word[:pos]) > 0):
                return True
        if coloured("RedEnvelope") and (not is_letter or rep != "e") and (g != G_CURRENCY or self.letter != "€"):
            return True
        if coloured("CreepyCrawly") and (not is_letter or rep != "o"):
            return True
        if "MolluscShell" in has and selection:
            if len(selection) == 6 and _index_of(selection, self) < 0:
                return True
            if len(selection) >= 7 and selection[6] is self:
                return True
        if "MoonCake" in has and g == G_CURRENCY and player.money > 0:
            return True
        if not is_letter or self.suit != SUIT_NONE:
            if "ShoshinshaMark" in has and grid is not None:
                below = (grid.available_at(self.x, y) for y in range(self.y - 1, -1, -1))
                if any(t is not None and t.get_glyph() == G_LETTER for t in below):
                    return True
            if "CremeCaramel" in has:
                return True
        if coloured("SpicyPepper") and (not is_letter or rep != "s") and (g != G_CURRENCY or self.letter != "$"):
            return True
        if is_letter:
            if coloured("Automobile") or (rep == "z" and "SluggishZombie" in has) or (rep == "j" and "Jellyfish" in has):
                return True
            if rep == "q" and "Queen" in has:
                return True
        if "CardShark" in has and self.suit in _CARD_SHARK and rep != _CARD_SHARK[self.suit]:
            if self.suit != SPADES or self.letter != "$":
                return True
        if "Chameleon" in has and self.tile_type in _CHAMELEON and rep != _CHAMELEON[self.tile_type]:
            if self.tile_type != SHINY or self.letter != "$":
                return True
        if coloured("Flamingo") and not_number(1):
            return True
        if "Coral" in has and not self.is_type(NORMAL) and not_number(-1):
            return True
        if ("TestTube" in has and self.is_number()) or ("Syringe" in has and g == G_NUMBER):
            return True
        if "Microscope" in has:
            v = self.get_value(player)
            if v != 0 and not_number(v):
                return True
        return "NumbersBunchOfGrapes" in has and g == G_NUMBER and self.number in (1, 5, 10)

    def is_cursed(self, player: "Player", word_tiles: list["Tile"] | None = None, grid: "GridData | None" = None) -> bool:
        """``IsCursed(wordTiles)``."""
        if self.glyph != G_LETTER or self.suit != SUIT_NONE:
            return True
        return self.is_variable_letter(player, word_tiles=word_tiles, grid=grid)

    def curse_types(self, player: "Player", grid: "GridData | None" = None) -> list[str]:
        """``GetCurseTypes``."""
        out: list[str] = []
        if self.suit != SUIT_NONE or self.glyph == G_CARD:
            out.append(C_CARD)
        if self.glyph in _GLYPH_CURSE_TYPE:
            out.append(_GLYPH_CURSE_TYPE[self.glyph])
        if self.is_variable_letter(player, grid=grid):
            out.append(C_WOBBLY)
        return out

    def consumable_replacement_allowed(self, player: "Player") -> bool:
        if self.tile_type == CACTUS:
            return False
        run = player.run
        if run is not None and run.challenge_is("UpAndUp") and self.number_go_up_middle:
            return False
        if self.required and run is not None and run.challenge_is("DLCHumanBoyUnlock"):
            return False
        return True

    # -- random faces -------------------------------------------------------------

    def set_to_random_letter(self, rng: Rng) -> None:
        self.set_letter(LETTERS[rng.range(0, len(LETTERS))])

    def set_to_random_currency(self, rng: Rng) -> None:
        self.set_currency(random_currency(rng))

    def set_to_random_fraction(self, rng: Rng) -> None:
        self.set_fraction(random_fraction(rng))

    def set_to_random_number(self, rng: Rng) -> None:
        self.set_number(rng.range(1, 9))

    def set_to_random_chess(self, rng: Rng) -> None:
        self.set_chess(*random_chess_piece(rng))

    def set_to_random_item(self, rng: Rng, player: "Player") -> None:
        from cursed_words_solver.sim.game.items import random_scattered_item

        self.set_item(random_scattered_item(rng, player))

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Tile({self.x},{self.y} {self.tile_type} {self.glyph} {self.srep()!r})"


# Tile.RestrictGlyphTypesToIncludedArchetypes (ArchetypeExclusionTag -> glyphs).
_ARCHETYPE_GLYPHS = {
    "brackets": (G_BRACKET,), "cards": (G_CARD,), "chess": (G_CHESS,), "dice": (G_DICE,), "dominoes": (G_DOMINO,),
    "numbers": (G_NUMBER, G_FRACTION), "wires": (G_WIRE,), "zodiac": (G_ZODIAC,),
}
_CURSE_NUMBERS = (-9, -8, -7, -6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6, 7, 8, 9)


def _excluded_archetypes(player: "Player") -> set[str]:
    run = player.run
    return {str(a).lower() for a in getattr(run, "excluded_archetypes", None) or ()} if run is not None else set()


def restrict_glyphs(player: "Player", options: Iterable[str]) -> list[str]:
    """``RestrictGlyphTypesToIncludedArchetypes``."""
    banned = {g for a in _excluded_archetypes(player) for g in _ARCHETYPE_GLYPHS.get(a, ())}
    return [g for g in options if g not in banned]


def randomly_curse_tile(tile: Tile, rng: Rng, player: "Player", allow_items: bool) -> None:
    """``Tile.RandomlyCurseTile`` (fully unlocked profile)."""
    suited = False
    # The 1-in-10 card roll is drawn even when Cards is excluded (and then ignored).
    if rng.range(0, 10) == 0 and "cards" not in _excluded_archetypes(player):
        if rng.range(0, 10) == 0:
            tile.set_glyph(G_CARD)
            tile.set_suit(SUIT_JOKER)
            return
        suited = True
    options = [G_BLANK, G_CURRENCY, G_CHESS, G_NUMBER, G_FRACTION, G_DICE, G_DOMINO, G_WIRE, G_ZODIAC, G_BRACKET]
    if allow_items:
        options.append(G_ITEM)
    options = restrict_glyphs(player, options)
    pick = options[rng.range(0, len(options))]
    if pick == G_BLANK:
        tile.set_glyph(G_BLANK)
    elif pick == G_NUMBER:
        tile.set_number(_CURSE_NUMBERS[rng.range(0, len(_CURSE_NUMBERS))])
    elif pick == G_FRACTION:
        tile.set_fraction(random_fraction(rng))
    elif pick == G_CHESS:
        tile.set_chess(*random_chess_piece(rng))
    elif pick == G_CURRENCY:
        tile.set_currency(random_currency(rng))
    elif pick == G_ITEM:
        tile.set_to_random_item(rng, player)
    elif pick == G_DICE:
        tile.set_random_dice(rng)
    elif pick == G_WIRE:
        tile.set_wire(glyphs.random_wire(rng))
    elif pick == G_DOMINO:
        tile.set_random_domino(rng)
    elif pick == G_ZODIAC:
        tile.set_zodiac(glyphs.random_zodiac(rng))
    elif pick == G_BRACKET:
        tile.set_bracket(glyphs.random_bracket(rng))
    if suited and tile.suit == SUIT_NONE:
        tile.set_suit(random_card_suit(rng))


def easy_randomly_curse_tile(tile: Tile, rng: Rng, player: "Player") -> None:
    """``Tile.EasyRandomlyCurseTile``: curses that are simple to play."""
    options = restrict_glyphs(player, (G_BLANK, G_CHESS, G_DICE, G_ZODIAC, G_ITEM, G_CARD))
    pick = options[rng.range(0, len(options))]
    if pick == G_BLANK:
        tile.set_glyph(G_BLANK)
    elif pick == G_CHESS:
        tile.set_chess(*random_chess_piece(rng))
    elif pick == G_ITEM:
        tile.set_to_random_item(rng, player)
    elif pick == G_DICE:
        tile.set_random_dice(rng)
    elif pick == G_ZODIAC:
        tile.set_zodiac(glyphs.random_zodiac(rng))
    elif pick == G_CARD:
        tile.set_glyph(G_CARD)
        tile.set_suit(SUIT_JOKER)


# ---------------------------------------------------------------------------- GridData


@dataclass(eq=False)
class GridData:
    tiles: list[Tile] = field(default_factory=list)
    width: int = 5
    height: int = 5
    grid_number: int = 1
    has_lost_challenge: bool = False

    def available(self) -> list[Tile]:
        """``GetAvailableTiles``."""
        return [t for t in self.tiles if not t.in_void and not t.destroyed]

    def at(self, x: int, y: int) -> Tile | None:
        for t in self.tiles:
            if t.x == x and t.y == y:
                return t
        return None

    def available_at(self, x: int, y: int) -> Tile | None:
        t = self.at(x, y)
        if t is not None and not t.in_void and not t.destroyed:
            return t
        return None

    def valid(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def clone(self) -> "GridData":
        g = GridData(width=self.width, height=self.height, grid_number=self.grid_number,
                     has_lost_challenge=self.has_lost_challenge)
        for t in self.tiles:
            c = Tile(**{k: getattr(t, k) for k in t.__dataclass_fields__})
            if t.item is not None:
                c.item = t.item.clone()
            g.tiles.append(c)
        return g


def is_corner(t: Tile, grid: GridData) -> bool:
    mx, my = grid.width - 1, grid.height - 1
    return t.x in (0, mx) and t.y in (0, my)


def is_edge(t: Tile, grid: GridData) -> bool:
    mx, my = grid.width - 1, grid.height - 1
    return t.x in (0, mx) or t.y in (0, my)


def are_adjacent(a: Tile, b: Tile) -> bool:
    return abs(a.x - b.x) <= 1 and abs(a.y - b.y) <= 1 and (a.x, a.y) != (b.x, b.y)


def adjacent_tiles(grid: GridData, x: int, y: int, player: "Player | None", force_wrap: bool = False) -> list[Tile]:
    """``GetTilesAdjacentToCoordinates`` (Hungry Snake wraps left/right edges)."""
    wrap = force_wrap or (player is not None and bool(player.unpacked_of("HungrySnake")))
    out: list[Tile] = []
    seen: set[int] = set()

    def add(t: Tile | None) -> None:
        if t is not None and id(t) not in seen:
            seen.add(id(t))
            out.append(t)

    for i in (-1, 0, 1):
        for j in (-1, 0, 1):
            if i == 0 and j == 0:
                continue
            nx, ny = x + i, y + j
            if grid.valid(nx, ny):
                t = grid.at(nx, ny)
                if t is not None and not t.in_void and not t.destroyed:
                    add(t)
    if wrap:
        if x == 0:
            for k in (-1, 0, 1):
                if grid.valid(grid.width - 1, y + k):
                    add(grid.at(grid.width - 1, y + k))
        elif x == grid.width - 1:
            for k in (-1, 0, 1):
                if grid.valid(0, y + k):
                    add(grid.at(0, y + k))
    return out


def sync_type_aliases(player: "Player", tiles: Iterable[Tile | None]) -> None:
    """Give every tile the colours the player's Handbags add (``Tile.is_type`` takes no player)."""
    aliases = handbag_aliases(player.all_items_unpacked_shallow())
    for t in tiles:
        if t is not None:
            t.type_aliases = aliases


# (melmod tile flag, Tile attribute), in the mod's export order.
TILE_FLAGS = (
    ("empty", "empty"), ("lowercase", "lowercase"), ("forever", "forever"), ("custom_bag", "custom_bag"),
    ("colour_cash", "colour_cash"), ("required", "required"), ("number_go_up_middle", "number_go_up_middle"),
    ("was_consumable", "was_consumable"), ("destroyed", "destroyed"), ("crossed_out", "crossed_out"),
    ("in_void", "in_void"), ("gone", "gone"), ("inverted", "inverted"), ("was_glitch", "was_glitch"),
    ("sandy", "sandy_boss_tile"), ("safe_from_destruction", "safe_from_destruction"), ("on_rack", "already_on_rack"),
)


def to_game_state_tile(t: Tile, player: "Player", *, full: bool = True, ctx: ValueCtx | None = None) -> dict[str, Any]:
    """Serialize like melmod ``GameStateSerializer`` (``game_state/1`` tile). ``srep`` is the
    simulator's plain text (the mod adds font tags)."""
    out: dict[str, Any] = {
        "x": t.x,
        "y": t.y,
        "glyph": GAME_GLYPH_NAMES.get(t.get_glyph(), "Letter"),
        "type": GAME_TYPE_NAMES.get(t.tile_type, "Normal"),
        "letter": t.letter or "",
        "number": t.number,
        "fraction": list(t.fraction) if t.fraction else [],
        "suit": t.suit.capitalize() if t.suit != SUIT_NONE else "None",
        "piece": t.piece.capitalize() if t.piece != "none" else "None",
        "white": bool(t.white),
        "value": t.get_value(player, ctx),
        "value_modifier": t.value_modifier,
        "cactus_bonus": t.cactus_bonus if t.has_cactus_bonus else None,
        "srep": t.srep(),
        "srep_word": t.srep(True),
        "rotation": t.rotation,
        "flags": [name for name, attr in TILE_FLAGS if getattr(t, attr)],
        "available": not (t.in_void or t.destroyed),
    }
    if t.item is not None:
        out["item"] = t.item.to_state()
    return out
