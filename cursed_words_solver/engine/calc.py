"""``ScoreCalculation.CalculateOverallScore`` + ``GetScoreFromScoreCalcInfo`` port.

``EnginePlan.build`` resolves a loadout into live item instances once per solve;
``EnginePlan.score`` then scores any path on that board. The flow mirrors
``EncounterController.SubmitWord``:

1. Cable Car upgrades on-path scattered stickers.
2. Glitch settle (random → flagged nondeterministic), initial ``GetValue`` scores.
3. Boss modifiers (unless an odd number of Hourglasses reverses the order).
4. Bones Round poker hand, currency money, pink piggy-bank money.
5. Scattered path items then ``GetAllItems`` (pin, stickers, stamps), with RAM /
   Frankenstein / Snapshot / Overhand / Human Boy replays.
6. Reversed bosses (Hourglass), Lexographer, green poison.
7. Final fold: sum last step's tile scores, then apply word bonuses in order.

``EnginePlan.score`` is the plan-cached fast path (``_score_fast``, bottom of this
module); ``_score_ref`` is the straight port it must match bit for bit (full
``EngineResult``). ``CWS_NO_FASTCALC=1`` at import, or ``use_fastcalc(False)``, makes
the reference the live one (tests/engine/test_fastcalc_parity.py compares both).
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from cursed_words_solver.engine import items as _items
from cursed_words_solver.engine import packet as P
from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, ITEMS, POOLS
from cursed_words_solver.engine import dlc_rules as _dlc
from cursed_words_solver.engine.items import (
    LOCAL_TILE_HOOKS,
    SUBMISSION_HOOKS,
    TILE_HOOKS,
    WORD_HOOKS,
    scissors_steps,
)
from cursed_words_solver.engine.model import DICE_NUMBER, G_BRACKET, domino_values  # noqa: E402
from cursed_words_solver.engine import dlc_items as _dlc_items  # noqa: F401  (registers DLC hooks)
from cursed_words_solver.engine.model import (
    DLC_GLYPHS,
    G_ARROW,
    G_BLANK,
    G_CARD,
    G_CHESS,
    G_CURRENCY,
    G_ITEM,
    G_LETTER,
    G_NUMBER,
    G_FRACTION,
    GLITCH,
    GREEN,
    LETTER_VALUES,
    NORMAL,
    PINK,
    SEL_EN_PASSANT,
    SEL_TAKE,
    SUIT_JOKER,
    SUIT_NONE,
    WHITE,
    EGrid,
    ETile,
    ItemInst,
    Selection,
    make_item,
)
from cursed_words_solver.engine.state import Ctx, HistWord, Step, WordBonus
from cursed_words_solver.models import Board, Loadout

_COLOUR_POOLS = {"red": "RedBuildItems", "blue": "BlueBuildItems", "void": "VoidBuildItems"}


def _scatter_pool(inst: ItemInst) -> tuple[str, ...] | None:
    """Pool an upgrading scatterer draws from (GetRandomColourBuildItem etc.)."""
    if inst.cls in ("RetroRaider", "Toolbox"):
        colour = inst.colours[0] if inst.colours else ("void" if inst.cls == "RetroRaider" else "")
        return POOLS.get(_COLOUR_POOLS.get(colour, ""), ())
    if inst.cls == "CursedVHS":
        return POOLS.get("CursedBuildItems", ())
    if inst.cls == "Radio":
        return POOLS.get("ColourlessBuildItems", ())
    return None

# Boss slugs (melmod boss_id) -> BossModifier class acted on in ApplyBossModifier.
_BOSS_CLASS = {
    "salamander": "ReducedLetterValue",
    "fox": "StealsMoney",
    "robo_monkey": "NegativeMoney",
}


@dataclass
class EngineResult:
    score: int | float
    steps: list[Step]
    nondeterministic: bool = False
    # Inventory item counters after this submit (slug -> state), e.g. Ruler distance.
    final_states: dict[str, dict[str, Any]] = field(default_factory=dict)
    # The same for items held inside RAM / Snapshot / Frankenstein / Ice Cube: the holder's
    # slug -> [(class, state) per nested item].
    final_nested: dict[str, list[tuple[str, dict[str, Any]]]] = field(default_factory=dict)

    @property
    def int_score(self) -> int:
        return P.to_int(self.score)

    def trace(self) -> list[dict[str, Any]]:
        """Per-step trace (same step granularity as melmod's actual_trace)."""
        out: list[dict[str, Any]] = []
        running: int | float = 0
        for i, st in enumerate(self.steps):
            row: dict[str, Any] = {
                "phase": "init" if i == 0 else ("item" if st.item else (st.note or "step")),
                "rule_id": st.item,
                "tile_scores": [P.to_int(v) for v in st.ts],
                "money": st.money,
            }
            if st.wb is not None:
                row["word_bonus"] = P.to_int(st.wb.value)
                row["word_bonus_multiplicative"] = st.wb.mult
                row["word_bonus_poison"] = st.wb.poison
            out.append(row)
        running = final_score(self.steps)
        if out:
            out[-1]["final_score"] = P.to_int(running)
        return out


def _extra(extras: dict[str, Any], key: str) -> Any:
    raw = extras.get(key)
    if isinstance(raw, str):
        raw = raw.strip()
        if raw == "":
            return None
    return raw


def _extra_int(extras: dict[str, Any], key: str) -> int | None:
    raw = _extra(extras, key)
    if raw is None:
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def _extra_json(extras: dict[str, Any], key: str) -> Any:
    raw = _extra(extras, key)
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    return raw


def _slug(raw: Any) -> str:
    import re

    return re.sub(r"[^0-9a-z]+", "_", str(raw or "").lower()).strip("_")


def _seed_state(inst: ItemInst, extras: dict[str, Any]) -> None:
    """Load an inventory item's persistent counters from melmod extras."""
    cls = inst.cls
    if cls == "Neapolitan":
        pct = _extra_int(extras, "neapolitan_percent")
        if pct is not None and pct >= 100:
            inst.state["count"] = (pct - 100) // 5
    elif cls == "Ruler":
        dist = _extra_int(extras, "ruler_distance")
        if dist is not None:
            inst.state["distance"] = max(0, dist)
    elif cls == "Bicycle":
        bonus = _extra_int(extras, "bicycle_word_score_bonus")
        if bonus is not None:
            inst.state["bonus"] = bonus
    elif cls == "BirthdayCake":
        raw = _extra(extras, "birthday_cake_bonus")
        if raw is not None:
            try:
                inst.state["bonus"] = float(raw)
            except (TypeError, ValueError):
                pass
    elif cls == "MovieCamera":
        bonus = _extra_int(extras, "movie_camera_word_score_bonus")
        if bonus is not None:
            inst.state["bonus"] = bonus
    elif cls == "MichaelsBook":
        # Count x 30; legacy melmod sometimes exported another int field
        # (WordLength), so only multiples of 30 are trusted.
        bonus = _extra_int(extras, "michael_book_bonus")
        if bonus is not None and bonus > 0 and bonus % 30 == 0:
            inst.state["count"] = bonus // 30
        word = _extra(extras, "michael_book_word")
        if word:
            inst.state["current_word"] = str(word).lower()
    elif cls == "MutatingDNA":
        counts = _extra_json(extras, "mutating_dna_letter_counts")
        if isinstance(counts, dict):
            inst.state["letter_counts"] = {
                (k.lower() if len(str(k)) == 1 and str(k).isalpha() else str(k)): int(v)
                for k, v in counts.items()
            }
    elif cls == "TileNinja":
        used = _extra_int(extras, "tile_ninja_consumables_used")
        if used is None:
            pct = _extra_int(extras, "tile_ninja_word_bonus_percent")
            if pct is not None and pct >= 100:
                used = (pct - 100) // 5
        if used is not None:
            inst.state["used"] = used
    elif cls == "ShavedIce":
        freezes = _extra_int(extras, "shaved_ice_freezes")
        if freezes is None:
            pct = _extra_int(extras, "shaved_ice_word_bonus_percent")
            if pct is not None and pct >= 100:
                freezes = (pct - 100) // 20
        if freezes is not None:
            inst.state["freezes"] = freezes
    elif cls == "LuckyDice":
        target = _extra_int(extras, "target_number")
        if target is not None:
            inst.state["dice_number"] = target
    elif cls == "Avocado":
        inst.state["mushy"] = str(_extra(extras, "avocado_mushy") or "").lower() == "true"
    elif cls == "EightBall":
        piece = _extra(extras, "target_chess_piece")
        if piece:
            inst.state["selected_piece"] = _slug(piece)
    elif cls == "CrystalBall":
        curse = _extra(extras, "target_curse_type")
        if curse:
            names = {"blank": "Blank", "number": "Number", "chess": "Chess", "card": "Card",
                     "wobbly": "Wobbly", "currency": "Currency", "arrow": "Arrow",
                     "scattereditem": "ScatteredItem", "scattered_item": "ScatteredItem"}
            inst.state["chosen_curse"] = names.get(_slug(curse), str(curse))
    # Generic per-item fields (melmod item_state export) override legacy extras.


_ITEM_STATE_FIELDS: dict[str, str] = {
    "MulticolouredWordsSubmitted": "count",
    "Distance": "distance",
    "WordScoreBonus": "bonus",
    "Count": "count",
    "CurrentWord": "current_word",
    "ConsumableTilesUsed": "used",
    "Freezes": "freezes",
    "_diceNumber": "dice_number",
    "_targetNumber": "target_number",
    "_selectedPiece": "selected_piece",
    "ChosenCurseType": "chosen_curse",
    "IsMushy": "mushy",
    "Bonus": "bonus",
    "NumberOfGlitchTilesUsed": "glitch_used",
    "IsBroken": "broken",
    "LetterUseCounts": "letter_counts",
    "RedCount": "red_count",
    "BlueTilesUsed": "blue_used",
}


# ``Tile.GetStringRepresentation`` font-tagged forms (game keys, e.g. Mutating DNA's
# ``LetterUseCounts``) -> ``ETile.srep`` tokens.
_CHESS_FONT_LETTERS = {  # ChessPieces.ChessFontLettersWhite / Black
    "p": ("pawn", True), "h": ("knight", True), "b": ("bishop", True), "r": ("rook", True),
    "q": ("queen", True), "k": ("king", True),
    "o": ("pawn", False), "j": ("knight", False), "n": ("bishop", False), "t": ("rook", False),
    "w": ("queen", False), "l": ("king", False),
}
_FRACTION_GLYPHS = {  # Alphabet.FractionNumbers
    "½": (1, 2), "⅓": (1, 3), "⅔": (2, 3), "¼": (1, 4), "¾": (3, 4),
    "⅕": (1, 5), "⅖": (2, 5), "⅗": (3, 5), "⅘": (4, 5), "⅙": (1, 6),
    "⅚": (5, 6), "⅛": (1, 8), "⅜": (3, 8), "⅝": (5, 8), "⅞": (7, 8),
    "⅐": (1, 7), "⅑": (1, 9), "⅒": (1, 10),
}
# ScatteredItemPools.ScatteredItemEmojis (dlc decompile): emoji -> item slug.
SCATTER_EMOJI_SLUGS: dict[str, str] = {
    '\U0001f309': 'suspension_bridge',
    '\U0001f4a5': 'big_bang',
    '\U0001f352': 'cherries',
    '\U0001f967': 'cherry_pie',
    '\U0001f3b8': 'electric_guitar',
    '\U0001f39f\ufe0f': 'family_ticket',
    '\U0001f9ef': 'fire_extinguisher',
    '\u2764\ufe0f': 'heart_on_fire',
    '\U0001f9e3': 'lucky_scarf',
    '\U0001f341': 'maple_leaf',
    '\U0001f3ee': 'paper_lantern',
    '\U0001f9e7': 'red_envelope',
    '\U0001f336\ufe0f': 'spicy_pepper',
    '\U0001f460': 'stiletto',
    '\U0001f52d': 'telescope',
    '\U0001fad0': 'blueberries',
    '\U0001f458': 'kimono',
    '\U0001f9e6': 'pair_of_socks',
    '\U0001f9c0': 'stilton',
    '\U0001fa9f': 'window',
    '\u26b0\ufe0f': 'dusty_coffin',
    '\U0001f419': 'deep_sea_horror',
    '\U0001f30f': 'down_under',
    '\U0001faa6': 'tombstone',
    '\U0001f365': 'fish_cake',
    '\U0001f9a9': 'flamingo',
    '\U0001f3a8': 'artist_s_palette',
    '\U0001f3aa': 'circus_tent',
    '\U0001f379': 'cocktail',
    '\U0001f361': 'dango',
    '\U0001f3a1': 'ferris_wheel',
    '\U0001fa87': 'maracas',
    '\U0001f5dd\ufe0f': 'ornate_key',
    '\U0001f9c1': 'rainbow_sprinkles',
    '\u2697\ufe0f': 'alembic_flask',
    '\U0001fa83': 'boomerang',
    '\U0001f9e0': 'brain',
    '\U0001f97c': 'lab_coat',
    '\U0001f3b2': 'lucky_dice',
    '\U0001f4c8': 'number_go_up',
    '\U0001f992': 'giraffe',
    '\U0001f9ea': 'test_tube',
    '\U0001f3ac': 'clapper_board',
    '\U0001f5e1\ufe0f': 'dagger',
    '\U0001f54a\ufe0f': 'dove',
    '\U0001f463': 'footprints',
    '\U0001f3f4': 'jolly_roger',
    '\U0001f998': 'kangaroo',
    '\U0001f993': 'zebra',
    '\U0001f315': 'full_moon',
    '\U0001f4c0': 'golden_record',
    '\U0001f40d': 'hungry_snake',
    '\U0001f52c': 'microscope',
    '\U0001f451': 'queenie',
    '\U0001f9df': 'sluggish_zombie',
    '\U0001fabc': 'jellyfish',
    '\U0001f9b4': 'bone',
    '\U0001f359': 'onigiri',
    '\U0001f99c': 'parrot',
    '\U0001f363': 'sushi',
    '\U0001f5de\ufe0f': 'newspaper',
    '\U0001f5ff': 'moai',
    '\U0001fad9': 'empty_jar',
    '\U0001f942': 'yellow_glasses',
    '\U0001f35f': 'chips',
    '\U0001fab4': 'limnophila',
    '\U0001f371': 'bento_box',
    '\U0001f373': 'egg',
    '\U0001f98a': 'wheezy_vixen',
    '\U0001fab1': 'wriggly_worm',
    '\U0001f32f': 'burrito',
    '\U0001f393': 'graduation_cap',
    '\U0001f988': 'card_shark',
    '\U0001fa90': 'celestial_body',
    '\U0001f3b4': 'hanafuda',
    '\U0001f38d': 'kadomatsu',
    '\U0001f306': 'las_vegas',
    '\U0001f378': 'martini',
    '\U0001f99a': 'peacock',
    '\U0001f350': 'pear',
    '\U0001fadb': 'peas_of_a_pod',
    '\U0001f93c': 'wrestlers',
    '\U0001f9f9': 'broom',
    '\U0001fa91': 'creaky_chair',
    '\U0001f47b': 'ghost',
    '\U0001f383': 'jack_o_lantern',
    '\U0001f608': 'mischievous_imp',
    '\U0001f9ff': 'mysterious_amulet',
    '\U0001f362': 'oden',
    '\u26a0\ufe0f': 'error',
    '\U0001f938\U0001f3fb\u200d\u2642\ufe0f': 'cartwheeler',
    '\U0001f987': 'bat',
    '\U0001f6ac': 'cigarette',
    '\u26f8\ufe0f': 'ice_skate',
    '\U0001f428': 'koala',
    '\U0001faa0': 'plunger',
    '\U0001f9a5': 'sloth',
    '\U0001f951': 'avocado',
    '\U0001f413': 'chicken_foot',
    '\U0001faa2': 'figure_eight_knot',
    '\U0001f682': 'mexican_train',
    '\U0001f681': 'helicopter',
    '\U0001f689': 'platform_6',
    '\U0001f3e4': 'post_office',
    '\U0001f6e4\ufe0f': 'railway_track',
    '\U0001f34a': 'tangerine',
    '\U0001f695': 'taxi',
    '\U0001f69c': 'tractor',
    '\U0001f349': 'watermelon_slice',
    '\U0001f3f8': 'badminton_racket',
    '\U0001f3ab': 'betting_slip',
    '\U0001f51e': 'casino',
    '\U0001f3cf': 'cricket_bat',
    '\U0001f440': 'eyes',
    '\U0001f94f': 'frisbee',
    '\u26f3': 'hole_in_one',
    '\u2638\ufe0f': 'wheel_of_fortune',
    '\u26d3\ufe0f': 'chains',
    '\U0001f9c4': 'garlic',
    '\u2620\ufe0f': 'skull_and_crossbones',
    '\U0001f9a8': 'skunk',
    '\U0001f578\ufe0f': 'spider_web',
    '\U0001f9d1\u200d\U0001f3ed': 'electrician',
    '\U0001f526': 'flashlight',
    '\u26fd': 'fuel_pump',
    '\U0001f4e2': 'megaphone',
    '\U0001f529': 'nut_and_bolt',
    '\U0001f680': 'rocket',
    '\U0001f97d': 'safety_goggles',
    '\U0001fa9a': 'saw',
    '\U0001f933\U0001f3fe': 'selfie',
    '\U0001f4f6': 'strong_signal',
    '\u26a1': 'zap',
    '\U0001f9d1\u200d\U0001f680': 'astronaut',
    '\u2604\ufe0f': 'comet',
    '\U0001f3dd\ufe0f': 'desert_island',
    '\U0001f3c5': 'medallion',
    '\U0001f4ff': 'prayer_beads',
    '\U0001f4a0': 'quatrefoil',
    '\U0001f305': 'sunrise',
    '\U0001f304': 'sunset',
    '\U0001f531': 'trident',
    '\u2b50': 'gold_star',
    '\U0001fabb': 'hyacinth',
    '\U0001f9d9': 'witch',
    '\U0001f96f': 'bagel',
    '\U0001f32d': 'hot_dog',
    '\U0001fa9c': 'ladder',
    '\U0001f9a7': 'orangutan',
    '\U0001f37f': 'popcorn',
    '\U0001f968': 'pretzel',
    '\U0001f32e': 'taco',
    '\U0001fab5': 'tree_rings',
    '\U0001f3cb\ufe0f': 'weightlifter',
}


_FONT_TAG = re.compile(r"^(?:<rotate=180>)?<font=([^>]+)>(.*?)</font>(?:</rotate>)?$", re.S)


def game_srep_to_engine(rep: str) -> str:
    """The engine's ``ETile.srep`` for a game ``GetStringRepresentation()`` string. Letters
    and numbers are the same in both; engine tokens pass through unchanged. Inverted chess
    pieces fold into the upright piece (the engine has no inversion)."""
    m = _FONT_TAG.match(rep)
    if not m:
        return rep.lower() if len(rep) == 1 and rep.isalpha() else rep
    font, body = m.group(1), m.group(2)
    if font == "InterBold SDF":
        return f"<cur:{body}>"
    if font == "Borel SDF":
        return f"<arrow:{body.upper()}>"
    if font == "TTNormsPro-Bold SDF" and body in _FRACTION_GLYPHS:
        a, b = _FRACTION_GLYPHS[body]
        return f"<frac:{a}/{b}>"
    if font == "ChessPiece SDF" and body in _CHESS_FONT_LETTERS:
        piece, white = _CHESS_FONT_LETTERS[body]
        return f"<chess:{piece}:{'w' if white else 'b'}>"
    if font.startswith("NotoEmoji"):
        return "<joker>"
    if font == "NotoSansJPBold SDF":  # lowercase l, or a wire
        return "<lower:l>" if body == "l" else f"<wire:{body}>"
    if font == "NotoSansSymbols2-Regular SDF" and body in DICE_NUMBER:
        return f"<dice:{DICE_NUMBER[body]}>"
    if font == "NotoSansSymbols2-Regular Dominoes SDF" and body:
        a, b = domino_values(body)
        return f"<domino:{a}-{b}>"
    if font == "NotoSansSymbols-VariableFont_wght SDF":
        return f"<zodiac:{body}>"
    if font == "NotoSansCuneiform":
        return f"<hyper:{body}>"
    if font == "TwemojiMozillaAll" and body in SCATTER_EMOJI_SLUGS:
        return f"<item:{SCATTER_EMOJI_SLUGS[body]}>"
    return rep


def _apply_item_state(inst: ItemInst, fields: dict[str, Any] | None) -> None:
    """Map raw game field values (melmod ``state`` export) onto engine counters."""
    if not isinstance(fields, dict):
        return
    # Raw game fields, read by the DLC item ports (dlc_rules.item_field); never mutated.
    inst.state["_fields"] = fields
    mapping = _ITEM_STATE_FIELDS
    for key, value in fields.items():
        target = mapping.get(key)
        if target is None:
            continue
        if target == "selected_piece" and isinstance(value, str):
            value = value.lower()
        if target == "chosen_curse" and isinstance(value, str):
            value = value  # CurseType enum name, matches engine C_* constants
        if target == "current_word" and isinstance(value, str):
            value = value.lower()
        if target == "letter_counts" and isinstance(value, dict):
            counts: dict[str, int] = {}
            for k, v in value.items():
                rep = game_srep_to_engine(str(k))
                counts[rep] = counts.get(rep, 0) + int(v)
            value = counts
        inst.state[target] = value
    colours = fields.get("RelevantColours")
    if isinstance(colours, list) and colours:
        inst.colours = [_tile_type_name(c) for c in colours]


def inst_from_state(d: dict[str, Any]) -> ItemInst:
    """ItemInst from melmod ``item_states`` (exact levels / values / counters)."""
    slug = _slug(d.get("id"))
    inst = make_item(slug)
    levels = d.get("levels")
    values = d.get("values")
    if isinstance(levels, list) and levels:
        inst.levels = [int(x) for x in levels]
    if isinstance(values, list) and values:
        inst.variables = [int(x) for x in values]
    colours = d.get("colours")
    if isinstance(colours, list) and colours:
        inst.colours = [_tile_type_name(c) for c in colours]
    _apply_item_state(inst, d.get("fields"))
    if d.get("foil"):
        inst.state["_foil"] = True
    for nested in d.get("nested") or ():
        if isinstance(nested, dict):
            inst.nested.append(inst_from_state(nested))
    return inst


def _tile_type_name(raw: Any) -> str:
    name = str(raw or "").strip().lower()
    return "normal" if name in ("normal", "colourless", "colorless") else name


@dataclass
class EnginePlan:
    """Loadout resolved into live items for one board (build once per solve)."""

    grid: EGrid
    extras: dict[str, Any]
    money: int
    stickers: list[ItemInst | None]
    stamps: list[ItemInst | None]
    character_item: ItemInst | None
    unpacked: list[ItemInst]
    item_classes: set[str]
    colour_lists: dict[str, list[str]]
    boss_mods: list[tuple[str, int]]
    hourglass_odd: bool
    challenge: str
    prev_words: list[HistWord]
    grid_number: int
    cable_cars: int
    favourite_stamps: set[int] = field(default_factory=set)
    overhand: dict[int, int] = field(default_factory=dict)  # stamp slot -> repeats
    martini_all: bool = False
    martini_unpacked: bool = False
    hungry_snake: bool = False
    king_of_bridge: bool = False
    full_moon: bool = False
    kokeshi: bool = False
    cursed_bosses_defeated: int = 0
    sicilian: bool = False
    # InventoryCache.PertinentAccumulatorWords: valid before the dictionary is checked.
    accumulator_words: list[str] = field(default_factory=list)
    # Item classes / colours Player.GetAllItems() exposes to movement and letter
    # rules (InventoryCache, GetValidNextTiles); narrower under Playing Favourites.
    inventory_classes: set[str] | None = None
    inventory_colours: dict[str, list[str]] | None = None
    # DLC: every active challenge (RunProgress.ActiveChallenges).
    challenges: frozenset = frozenset()
    # Player.GetAllItems() (top level) and with RAM / Snapshot / Frankenstein / Ice Cube contents.
    inventory_top: list[ItemInst] = field(default_factory=list)
    inventory_insts: list[ItemInst] = field(default_factory=list)
    # Prismatic Crystal pin: Player.ColourCash wallet (tile types, lowercase).
    colour_cash: list[str] = field(default_factory=list)
    prismatic: bool = False
    # Item accumulator pairs (Honeypot two-word item names).
    accumulator_pairs: list[tuple[str, str]] = field(default_factory=list)
    # Score with the reference port only (DLC items / tiles the fast path does not model).
    dlc_ref: bool = False
    # DLC dice rolls: random.Random to sample each roll; None = expected value.
    rng: Any = None

    # ------------------------------------------------------------------ build

    @classmethod
    def build(cls, board: Board, loadout: Loadout) -> "EnginePlan":
        extras = dict(loadout.extras or {})
        grid = EGrid(board)
        money = int(loadout.money if loadout.money is not None else board.money)
        primary_challenge = str(_extra(extras, "challenge_game_class") or "")
        listed = _extra_json(extras, "challenge_classes")
        challenges = frozenset(
            ([str(c) for c in listed if c] if isinstance(listed, list) else []) + ([primary_challenge] if primary_challenge else [])
        )

        item_states = _extra_json(extras, "item_states") or {}

        def inst_for(slug: str, level: int | None, key: str) -> ItemInst:
            inst = make_item(slug, level)
            _seed_state(inst, extras)
            _apply_item_state(inst, item_states.get(key) if isinstance(item_states, dict) else None)
            return inst

        exact_states = item_states if isinstance(item_states, dict) and "stickers" in item_states else None
        stickers: list[ItemInst | None] = []
        stamps: list[ItemInst | None] = []
        if exact_states is not None:
            # Exact slots (empty slots kept), levels, values and counters.
            for key, out in (("stickers", stickers), ("stamps", stamps)):
                for row in exact_states.get(key) or ():
                    out.append(inst_from_state(row) if isinstance(row, dict) else None)
        else:
            for i, s in enumerate(loadout.stickers):
                stickers.append(inst_for(_slug(s.id), int(s.level or 1), f"sticker:{i}"))
            for i, s in enumerate(loadout.stamps):
                stamps.append(inst_for(_slug(s.id), 1, f"stamp:{i}"))

        pin_slug = _slug(_extra(extras, "pin_effect") or "")
        character_item: ItemInst | None = None
        if exact_states is not None and isinstance(exact_states.get("pin"), dict):
            character_item = inst_from_state(exact_states["pin"])
        elif pin_slug and pin_slug in ITEMS:
            levels = [_extra_int(extras, "pin_left_level") or 1, _extra_int(extras, "pin_right_level") or 1]
            variables = [_extra_int(extras, "pin_left_variable"), _extra_int(extras, "pin_right_variable")]
            character_item = make_item(pin_slug, levels=levels, variables=variables)
            _seed_state(character_item, extras)
            _apply_item_state(character_item, item_states.get("pin") if isinstance(item_states, dict) else None)

        levels_exact = exact_states is not None or extras.get("item_levels_exact") in (True, "true", "1")
        if not levels_exact and character_item is not None and character_item.cls == "HumanHands":
            # Player.RefreshFavouriteSticker: the sticker left of Left Hand gets
            # LeftHandUpgrade (Upgrade(0) x pin left VariableValue), which the
            # legacy TimesUpgraded-based level export never saw.
            for idx in range(1, len(stickers)):
                hand, fav = stickers[idx], stickers[idx - 1]
                if hand is not None and hand.cls == "LeftHumanHand" and fav is not None and fav.levels:
                    for _ in range(character_item.var(0)):
                        fav.upgrade(0)

        # Containers (legacy extras; exact item_states already carry nested items).
        if exact_states is None and character_item is not None and character_item.cls == "RandomAccessMemory":
            memory = _extra_json(extras, "pin_memory")
            if isinstance(memory, list):
                for j, row in enumerate(memory):
                    if not isinstance(row, dict):
                        continue
                    mem = make_item(_slug(row.get("id")), int(row.get("level") or 1))
                    if row.get("birthday_cake_bonus") is not None:
                        mem.state["bonus"] = float(row["birthday_cake_bonus"])
                    _apply_item_state(mem, row.get("state"))
                    character_item.nested.append(mem)
        stitched = _extra_json(extras, "stitched_sticker_ids")
        for s in stickers if exact_states is None else ():
            if s is not None and s.cls == "Frankenstein" and isinstance(stitched, list):
                for row in stitched:
                    if isinstance(row, dict):
                        s.nested.append(make_item(_slug(row.get("id")), int(row.get("level") or 1)))
                    else:
                        s.nested.append(make_item(_slug(row), 1))
        snap_slug = _slug(_extra(extras, "snapshot_copy_slug") or "")
        for s in (stickers + stamps) if exact_states is None else ():
            if s is not None and s.cls == "Snapshot" and snap_slug and snap_slug in ITEMS:
                copy_inst = make_item(snap_slug, _extra_int(extras, "snapshot_copy_level") or 1)
                _seed_state(copy_inst, extras)
                s.nested.append(copy_inst)

        # GetUnpackedItemsOfType universe.
        all_items = ([character_item] if character_item else []) + [i for i in stickers + stamps if i]
        unpacked = list(all_items)
        for it in all_items:
            if it.cls in ("RandomAccessMemory", "Snapshot", "Frankenstein", "IceCube"):
                unpacked.extend(it.nested)
        classes = {i.cls for i in all_items}
        for it in all_items:
            if it.cls in ("RandomAccessMemory", "Snapshot", "IceCube"):
                classes.update(n.cls for n in it.nested)
        colour_lists: dict[str, list[str]] = {}
        for it in all_items + [n for it in all_items if it.cls in ("RandomAccessMemory", "Snapshot", "IceCube") for n in it.nested]:
            if it.cls in ("Flamingo", "RedEnvelope", "SpicyPepper", "Automobile"):
                colour_lists.setdefault(it.cls, []).extend(it.colours)
        for it in all_items:
            if it.cls == "Frankenstein":
                classes.update(n.cls for n in it.nested)

        # GetValidNextTiles / InventoryCache read Player.GetAllItems(), which Playing
        # Favourites limits to the pin, the favourite sticker, Left / Right Hand and
        # the stamp after Right Hand (plus RAM memory / Snapshot copy / stitches).
        inventory_items = all_items
        if "PlayingFavourites" in challenges:
            fav: list[ItemInst] = [character_item] if character_item else []
            for i, st in enumerate(stickers):
                if st is not None and i + 1 < len(stickers) and stickers[i + 1] is not None and stickers[i + 1].cls == "LeftHumanHand":
                    fav.append(st)
            fav += [st for st in stickers if st is not None and st.cls == "LeftHumanHand"][:1]
            right = [i for i, st in enumerate(stamps) if st is not None and st.cls == "RightHumanHand"][:1]
            fav += [stamps[i] for i in right]
            if right and right[0] < 4 and right[0] + 1 < len(stamps) and stamps[right[0] + 1] is not None:
                fav.append(stamps[right[0] + 1])
            inventory_items = fav
        inventory_all = list(inventory_items)
        for it in inventory_items:
            if it.cls in ("RandomAccessMemory", "Snapshot", "Frankenstein", "IceCube"):
                inventory_all.extend(it.nested)
        inventory_classes = {i.cls for i in inventory_all}
        inventory_colours: dict[str, list[str]] = {}
        for it in inventory_all:
            if it.cls in ("Flamingo", "RedEnvelope", "SpicyPepper", "Automobile", "CreepyCrawly"):
                inventory_colours.setdefault(it.cls, []).extend(it.colours)
        playing_favourites = inventory_items is not all_items
        classes_all = classes
        if playing_favourites:
            # GetUnpackedItemsOfType / GetAllItems (forItemComparison=false) are the
            # restricted list too: Hourglass parity, Martini, Cable Car, Kokeshi, Hungry Snake,
            # King of the Bridge, Full Moon and IsDisplayingAsVariableLetter only see favourites.
            unpacked = list(inventory_all)
            classes = {i.cls for i in inventory_items}
            for it in inventory_items:
                if it.cls in ("RandomAccessMemory", "Snapshot", "Frankenstein", "IceCube"):
                    classes.update(n.cls for n in it.nested)
            colour_lists = {}
            for it in inventory_items + [n for it in inventory_items if it.cls in ("RandomAccessMemory", "Snapshot", "IceCube") for n in it.nested]:
                if it.cls in ("Flamingo", "RedEnvelope", "SpicyPepper", "Automobile"):
                    colour_lists.setdefault(it.cls, []).extend(it.colours)

        if "GlobeTrotter" in classes_all:
            # GlobeTrotter: corner tiles become currency with ValueModifier +10;
            # legacy exports clamp the void version (-10) to 0.
            w, h = grid.width, grid.height
            for t in grid.tiles:
                corner = t.x in (0, w - 1) and t.y in (0, h - 1)
                meta = board.tiles[t.row][t.col].metadata or {}
                if corner and t.glyph == G_CURRENCY and t.tile_type == "void" and t.value == 0 and "value_exact" not in meta:
                    t.value = -10

        boss_mods: list[tuple[str, int]] = []
        mods = _extra_json(extras, "boss_modifiers")
        floor_mods = _extra_json(extras, "boss_modifier_floor_mods") or {}
        boss_ids = [str(m) for m in mods] if isinstance(mods, list) else ([loadout.boss_id] if loadout.boss_id else [])
        for bid in boss_ids:
            name = _BOSS_CLASS.get(_slug(bid))
            if name is None:
                continue
            mod = floor_mods.get(bid) if isinstance(floor_mods, dict) else None
            if mod is None:
                mod = _extra_int(extras, "boss_floor_modification") or 0
            boss_mods.append((name, int(mod)))

        hourglasses = sum(1 for i in unpacked if i.cls == "Hourglass")
        if hourglasses == 0 and not playing_favourites:
            hourglasses = _extra_int(extras, "hourglass_count") or 0

        prev_words = _historic_words(extras)

        # Player.IsHumanBoyFavouriteStamp: the stamp right after Right Hand.
        favourite = {
            idx
            for idx in range(1, len(stamps))
            if stamps[idx] is not None and stamps[idx - 1] is not None and stamps[idx - 1].cls == "RightHumanHand"
        }

        overhand: dict[int, int] = {}
        for idx, st in enumerate(stickers):
            if playing_favourites and not any(st is it for it in inventory_items):
                continue  # ScoreCalculation finds the Overhand in GetStickers(): favourites only
            if st is not None and st.cls == "Overhand" and idx < len(stamps) and stamps[idx] is not None:
                overhand[idx] = st.var() or (_extra_int(extras, "overhand_level") or 1)

        # Handbag (IsTileType): a tile of colour[0] also counts as colours[1] and [2].
        for bag in unpacked:
            if bag.cls == "Handbag" and len(bag.colours) >= 3:
                c0, extra = bag.colours[0], frozenset(bag.colours[1:3])
                for t in grid.tiles:
                    if t.tile_type == c0:
                        t.extra_types = t.extra_types | extra

        cash = _extra_json(extras, "colour_cash")
        prismatic = character_item is not None and character_item.cls == "PrismaticCrystal"
        board_classes = {ITEMS[t.item].cls for t in grid.tiles if t.glyph == G_ITEM and t.item in ITEMS}
        every_class = classes_all | inventory_classes | board_classes | {n.cls for i in unpacked for n in i.nested}
        dlc_ref = bool(
            (every_class & _dlc_ref_classes())
            or prismatic
            or any(t.glyph in DLC_GLYPHS or t.lowercase for t in grid.tiles)
            or any(t.extra_types for t in grid.tiles)
            or len(challenges) > 1
        )

        return cls(
            grid=grid,
            extras=extras,
            money=money,
            challenges=challenges,
            inventory_top=list(inventory_items),
            inventory_insts=inventory_all,
            colour_cash=[str(c).lower() for c in cash] if isinstance(cash, list) else [],
            prismatic=prismatic,
            accumulator_pairs=_accumulator_pairs(extras),
            dlc_ref=dlc_ref,
            stickers=stickers,
            stamps=stamps,
            character_item=character_item,
            unpacked=unpacked,
            item_classes=classes,
            colour_lists=colour_lists,
            boss_mods=boss_mods,
            hourglass_odd=hourglasses % 2 == 1,
            challenge=primary_challenge,
            prev_words=prev_words,
            grid_number=_extra_int(extras, "grid_number_exact") or _extra_int(extras, "grid_number") or 1,
            cable_cars=sum(1 for i in unpacked if i.cls == "CableCar"),
            favourite_stamps=favourite,
            overhand=overhand,
            martini_all="Martini" in {i.cls for i in inventory_items},
            martini_unpacked=any(i.cls == "Martini" for i in unpacked),
            hungry_snake=any(i.cls == "HungrySnake" for i in unpacked),
            king_of_bridge="KingOfTheBridge" in classes,
            full_moon="FullMoon" in classes,
            kokeshi=any(i.cls == "KokeshiDolls" for i in unpacked),
            cursed_bosses_defeated=_extra_int(extras, "cursed_bosses_defeated_count") or 0,
            sicilian="SicilianDefense" in challenges,
            accumulator_words=_accumulator_words(extras, inventory_items),
            inventory_classes=inventory_classes,
            inventory_colours=inventory_colours,
        )

    # ------------------------------------------------------------- helpers

    @property
    def rack_count(self) -> int:
        """Occupied ``Player.ConsumableTiles`` slots when scoring starts."""
        count = _extra_int(self.extras, "consumable_rack_count")
        if count is None:
            rack = _extra_json(self.extras, "consumable_rack")
            count = len(rack) if isinstance(rack, list) else 0
        return max(0, min(10, count))

    def scattered_inst(self, t: ETile) -> ItemInst:
        """The tile's live ``ScatteredItem`` (exact exported state when present). Shared and
        read-only: scoring builds its own per-submit copies."""
        cache = self.__dict__.setdefault("_scatter_insts", {})
        inst = cache.get(t.idx)
        if inst is None:
            state = (self.grid.board.tiles[t.row][t.col].metadata or {}).get("scattered_item_state")
            inst = inst_from_state(state) if isinstance(state, dict) else make_item(t.item, self._scatter_level(t))
            cache[t.idx] = inst
        return inst

    def inventory_insts_for(self, tiles: list[ETile]) -> list[ItemInst]:
        """``InventoryCache(currentWordTiles)`` items: GetAllItems, the word's scattered
        items, then RAM memory / Snapshot copy / Frankenstein stitches / Ice Cube contents."""
        items = list(self.inventory_top) + [self.scattered_inst(t) for t in tiles if t.glyph == G_ITEM and t.item]
        out = list(items)
        for it in items:
            if it.cls in _dlc.CONTAINERS:
                out.extend(it.nested)
        return out

    def variable_letter(self, t: ETile, lst: list[ETile] = (), sel: list[ETile] = (), manager: bool = False) -> bool:
        """``Tile.IsDisplayingAsVariableLetter`` (see ``dlc_rules.variable_letter``).

        ``lst`` = the word tiles the call passes (or the passed manager's selection),
        ``sel`` = the live selection, ``manager`` = a TileSelectionManager was passed.
        """
        pathdep = self.__dict__.get("_vl_pathdep")
        if pathdep is None:
            board = {ITEMS[x.item].cls for x in self.grid.tiles if x.glyph == G_ITEM and x.item in ITEMS}
            pathdep = self.__dict__["_vl_pathdep"] = bool(
                ({i.cls for i in self.inventory_insts} | board) & {"EvilMonkey", "Bagel", "MolluscShell"}
            )
        if pathdep:
            return _dlc.variable_letter(self, t, list(lst), list(sel), manager)
        key = (
            t.idx,
            tuple(x.idx for x in lst if x.glyph == G_ITEM and x.item),
            tuple(x.idx for x in sel if x.glyph == G_ITEM and x.item) if manager else (),
        )
        cache = self.__dict__.setdefault("_vl_cache", {})
        hit = cache.get(key)
        if hit is None:
            hit = cache[key] = _dlc.variable_letter(self, t, list(lst), list(sel), manager)
        return hit

    def is_cursed_in(self, t: ETile, lst: list[ETile] = (), sel: list[ETile] = ()) -> bool:
        """``Tile.IsCursed(wordTiles)``."""
        if t.glyph != G_LETTER:
            return True
        if t.suit != SUIT_NONE:
            return True
        return self.variable_letter(t, lst, sel, False)

    def _is_cursed_ref(self, t: ETile) -> bool:
        """``Tile.IsCursed(new List<Tile>())`` (no live selection)."""
        return self.is_cursed_in(t)

    def _game_y(self, t: ETile) -> int:
        return self.grid.height - 1 - t.y

    def selections(self, tiles: list[ETile], path_classes: set[str]) -> list[Selection]:
        """Rebuild ``TileSelection`` methods along a path (GetValidNextTiles)."""
        sels: list[Selection] = []
        for i, cur in enumerate(tiles):
            sel = Selection(wobbly=self.variable_letter(cur, tiles, tiles, True))
            if i > 0:
                prev = tiles[i - 1]
                if prev.glyph == G_CHESS:
                    if cur.glyph == G_CHESS and (cur.white != prev.white or self.king_of_bridge):
                        sel.method = SEL_TAKE
                    elif not self.sicilian and self._chess_moves_generated(prev, tiles[:i]):
                        ep = self._en_passant(prev, cur)
                        if ep is not None:
                            sel.method = SEL_EN_PASSANT
                            sel.en_passant = ep
                    if not self.sicilian and prev.piece in ("rook", "bishop", "queen") and self._chess_moves_generated(prev, tiles[:i]):
                        sel.move_distance = self._slide_distance(prev, cur)
            sels.append(sel)
        return sels

    def _chess_moves_generated(self, prev: ETile, prefix: list[ETile]) -> bool:
        """Chess moves are skipped when portal / Full Moon selections already exist."""
        if prev.tile_type == WHITE:
            return False
        if self.full_moon:
            used = {t.idx for t in prefix}
            for t in self.grid.available:
                if t.idx not in used and t.moon_key == prev.moon_key:
                    return False
        return True

    def _en_passant(self, pawn: ETile, cur: ETile) -> ETile | None:
        if pawn.piece != "pawn" or cur.glyph == G_CHESS:
            return None
        h = self.grid.height
        py = self._game_y(pawn)
        on_rank = (pawn.white and py == h - 4) or (not pawn.white and py == 3)
        if not on_rank:
            return None
        dy = 1 if pawn.white else -1
        cy = self._game_y(cur)
        dx = cur.x - pawn.x
        if self.hungry_snake:
            w = self.grid.width
            dx = ((cur.x - pawn.x + 1) % w) - 1
        if cy - py != dy or dx not in (-1, 1):
            return None
        behind_y = cy - dy
        behind = self.grid.at(cur.x, h - 1 - behind_y)
        if behind is None or behind.glyph != G_CHESS or behind.piece != "pawn" or behind.white == pawn.white:
            return None
        return behind

    def _slide_distance(self, piece: ETile, cur: ETile) -> int:
        dirs: list[tuple[int, int]] = []
        if piece.piece in ("rook", "queen"):
            dirs += [(0, 1), (1, 0), (0, -1), (-1, 0)]
        if piece.piece in ("bishop", "queen"):
            dirs += [(1, 1), (1, -1), (-1, 1), (-1, -1)]
        w, h = self.grid.width, self.grid.height
        best = 0
        for dx, dy in dirs:
            x, gy = piece.x, self._game_y(piece)
            for n in range(1, 100):
                x += dx
                gy += dy
                if self.hungry_snake:
                    x %= w
                if not (0 <= x < w and 0 <= gy < h) or (x == piece.x and gy == self._game_y(piece)):
                    break
                t = self.grid.at(x, h - 1 - gy)
                if t is None:
                    break
                if t is cur:
                    best = max(best, n)
                if t.glyph == G_CHESS:
                    break
        return best

    # ------------------------------------------------------------- scoring

    def __getstate__(self) -> dict[str, Any]:
        # The fast-path cache is identity-keyed: never copy or pickle it.
        state = dict(self.__dict__)
        state.pop("_fastcalc", None)
        return state

    def score_fast_value(self, path, word: str = "") -> tuple:
        """``(score, nondeterministic)`` of ``self.score(path, word)`` for callers that read
        nothing else: the native scorer (``engine.native``) when it covers the plan and the
        call, else the active Python scorer.  Identical values and types either way."""
        if _NATIVE_ON and EnginePlan.score is _score_fast:
            r = _native.score_value_unchecked(self, path, word)
            if r is not None:
                return r
        res = self.score(list(path), word)
        return (res.score, res.nondeterministic)

    def score_fast_values(self, paths: list, words: list[str] | None = None) -> list[tuple]:
        """``[score_fast_value(p, w) for p, w in zip(paths, words)]`` (``words`` None = all
        ``""``), scored in one native batch with the GIL released where possible."""
        if _NATIVE_ON and EnginePlan.score is _score_fast:
            return _native.score_paths(self, paths, words)
        out = []
        for k, p in enumerate(paths):
            res = self.score(list(p), words[k] if words is not None else "")
            out.append((res.score, res.nondeterministic))
        return out

    def invalidate_score_cache(self) -> None:
        """Drop the fast-path cache; call after mutating anything ``score`` reads (see ``_PlanCache``)."""
        self.__dict__.pop("_fastcalc", None)

    def _score_ref(self, path: list[int], word: str = "", *, words: list[str] | None = None,
                   groups: list[list[int]] | None = None, sels_in: list[Selection] | None = None) -> EngineResult:
        """``groups``: SubmittedWords word tiles (uppercase words, then lowercase words) as
        grid indices; default one word = the whole path. ``sels_in``: the path's
        TileSelections when the caller already rebuilt them (DLC movement)."""
        grid = self.grid
        tiles = [grid.tiles[i] for i in path]
        path_items = [t for t in tiles if t.glyph == G_ITEM and t.item]
        path_classes = {ITEMS[t.item].cls for t in path_items if t.item in ITEMS}
        sels = self.selections(tiles, path_classes) if sels_in is None else list(sels_in)
        # Honeypot submits are two words, passed space-separated.
        word_list = words if words is not None else (word.lower().split() if word else [])

        # Per-submit item copies so persistent counters never leak between paths.
        stickers = [_fresh(s) for s in self.stickers]
        stamps = [_fresh(s) for s in self.stamps]
        character_item = _fresh(self.character_item)

        ctx = Ctx(
            grid=grid,
            tiles=tiles,
            sels=sels,
            words=word_list,
            grid_number=self.grid_number,
            prev_words=self.prev_words,
            stickers=stickers,
            stamps=stamps,
            character_item=character_item,
            unpacked=self.unpacked,
            hungry_snake=self.hungry_snake,
            martini=self.martini_all,
            cursed_bosses_defeated=self.cursed_bosses_defeated,
            challenge=self.challenge,
        )
        if str(self.extras.get("michael_summoned_bosses_defeated") or "").lower() == "true":
            ctx.grid_data_number = 0
        else:
            ctx.grid_data_number = self.grid_number
        ctx.variable_letter = [self.variable_letter(t, (), tiles) for t in tiles]
        ctx.cursed = [self._is_cursed_ref(t) for t in tiles]
        # Word groups (SubmittedWords.WordTiles then LowercaseWordTiles), as path positions.
        pos_of = {gi: k for k, gi in enumerate(path)}
        if not groups:
            groups = self._default_groups(path, tiles, word_list)
        if groups:
            ctx.groups = [[pos_of[g] for g in grp if g in pos_of] for grp in groups]
            # Each group's TileSelections are the path's, kept in path order.
            ctx.groups = [sorted(grp) for grp in ctx.groups]
        else:
            ctx.groups = [list(range(len(tiles)))]
        ctx.plan = self
        ctx.challenges = self.challenges
        ctx.rng = self.rng

        steps: list[Step] = []
        if any(t.tile_type == GLITCH for t in tiles):
            ctx.nondeterministic = True
        rack = self.rack_count
        first = Step(ts=[t.value for t in tiles], money=self.money, consumables=min(10, rack))
        steps.append(first)

        if not self.hourglass_odd:
            for name, mod in self.boss_mods:
                steps.append(self._boss_step(steps[-1], name, mod, tiles))

        if "TheBonesRound" in self.challenges and any(t.suit != SUIT_NONE for t in tiles):
            from cursed_words_solver.engine.poker import HAND_POINTS, poker_hand

            step = steps[-1].next()
            hand, kind = poker_hand(tiles, 3 if self.martini_all else 5)
            if hand is not None and kind in HAND_POINTS:
                step.wb = WordBonus(HAND_POINTS[kind], False)
                step.note = kind
            steps.append(step)

        currency = [t for t in tiles if t.glyph == G_CURRENCY]
        if currency:
            step = steps[-1].next()
            for t in currency:
                step.money += LETTER_VALUES.get(t.letter, 1) if self.kokeshi else 1
            steps.append(step)
        if self.prismatic:
            _emit_wallet_add(steps[-1], tiles)
        pinks = [t for t in tiles if t.tile_type == PINK]
        if pinks:
            step = steps[-1].next()
            for _ in pinks:
                if step.money > 0:
                    step.money -= 1
            steps.append(step)

        # Item order: scattered items on the path, then GetAllItems().
        order: list[tuple[ItemInst, str, int]] = []
        for t in path_items:
            state = (self.grid.board.tiles[t.row][t.col].metadata or {}).get("scattered_item_state")
            inst = inst_from_state(state) if isinstance(state, dict) else make_item(t.item, self._scatter_level(t))
            inst.is_scattered = True
            inst.scatter_idx = t.idx
            for _ in range(self.cable_cars):
                if inst.is_sticker:
                    inst.upgrade(0)
            order.append((inst, "scattered", -1))
        if character_item is not None:
            order.append((character_item, "pin", -1))
        if "PlayingFavourites" in self.challenges:
            # Player.GetAllItems under Playing Favourites: pin, favourite stickers,
            # Left Hand, Right Hand, and the stamp after Right Hand.
            fav = [
                (s, "sticker", i)
                for i, s in enumerate(stickers)
                if s is not None and i + 1 < len(stickers) and stickers[i + 1] is not None
                and stickers[i + 1].cls == "LeftHumanHand"
            ]
            order += fav
            order += [(s, "sticker", i) for i, s in enumerate(stickers) if s is not None and s.cls == "LeftHumanHand"][:1]
            right = [i for i, s in enumerate(stamps) if s is not None and s.cls == "RightHumanHand"][:1]
            order += [(stamps[i], "stamp", i) for i in right]
            if right and right[0] < 4 and right[0] + 1 < len(stamps) and stamps[right[0] + 1] is not None:
                order.append((stamps[right[0] + 1], "stamp", right[0] + 1))
        else:
            order += [(s, "sticker", i) for i, s in enumerate(stickers) if s is not None]
            order += [(s, "stamp", i) for i, s in enumerate(stamps) if s is not None]
        if self.hourglass_odd:
            order.reverse()

        human_boy_repeats = 0
        if self.favourite_stamps and character_item is not None:
            human_boy_repeats = max(0, character_item.var(1) - 1)

        for inst, kind, slot in order:
            if inst.cls == "RandomAccessMemory":
                for mem in inst.nested:
                    self._apply(mem, steps, ctx)
                continue
            if inst.cls == "Frankenstein":
                for part in inst.nested:
                    self._apply(part, steps, ctx)
                continue
            if inst.cls == "IceCube":
                # Ice Cube scores its frozen item: Overhand repeats first, then the item,
                # then the Human Boy favourite-stamp repeats.
                frozen = inst.nested[0] if inst.nested else None
                if kind == "stamp" and slot in self.overhand and frozen is not None:
                    for _ in range(self.overhand[slot]):
                        self._apply(frozen, steps, ctx)
                if frozen is None:
                    continue
                self._apply(frozen, steps, ctx)
                if kind == "stamp" and slot in self.favourite_stamps:
                    for _ in range(human_boy_repeats):
                        self._apply(frozen, steps, ctx)
                continue
            self._apply(inst, steps, ctx)
            if kind == "stamp" and slot in self.favourite_stamps:
                for _ in range(human_boy_repeats):
                    self._apply(inst, steps, ctx)
            if kind == "stamp" and slot in self.overhand:
                for _ in range(self.overhand[slot]):
                    self._apply(inst, steps, ctx)

        if self.hourglass_odd:
            for name, mod in reversed(self.boss_mods):
                steps.append(self._boss_step(steps[-1], name, mod, tiles))

        if "Lexographer" in self.challenges:
            step = steps[-1].next()
            for i, t in enumerate(tiles):
                if sels[i].wobbly or ctx.cursed[i]:
                    step.ts[i] = 0
            steps.append(step)

        factor = self.poison_factor
        for prev in self.prev_words:
            if prev.green_count > 0:
                step = steps[-1].next()
                step.wb = WordBonus(P.mul(prev.green_count, P.scale(prev.score, factor)), False, True)
                step.note = "poison"
                steps.append(step)

        final_states: dict[str, dict[str, Any]] = {}
        for inst in ([character_item] if character_item else []) + [i for i in stickers + stamps if i]:
            final_states.setdefault(inst.slug, inst.state)
        return EngineResult(
            score=final_score(steps),
            steps=steps,
            nondeterministic=ctx.nondeterministic,
            final_states=final_states,
            final_nested=_nested_states(character_item, stickers, stamps),
        )

    def _scatter_level(self, t: ETile) -> int | None:
        """Scattered item level (component 0) before Cable Car.

        Legacy melmod exports read ``TimesUpgraded``, which ``Item.Upgrade`` never
        bumps, so Retro Raider's void-pool scatters (upgraded to its own level in
        ``ApplyStartOfGridEffect``) export as level 1.
        """
        if self.extras.get("item_levels_exact") in (True, "true", "1"):
            return t.item_level
        info = ITEMS.get(t.item)
        if info is None or len(info.components) != 1:
            return t.item_level
        # Only these scatterers Upgrade(0) what they scatter (to their own level);
        # everything else lands at level 1. Legacy melmod level heuristics
        # (equipped-tier bleed, tombstone tier sums) are ignored.
        best = 1
        for s in self.stickers + self.stamps:
            if s is None:
                continue
            pool = _scatter_pool(s)
            if pool is not None and t.item in pool:
                best = max(best, s.var())
            if s.cls == "Stethoscope" and t.item in POOLS.get("NumberBuildStickers", ()):
                return t.item_level
        return best

    def _apply(self, inst: ItemInst, steps: list[Step], ctx: Ctx) -> None:
        cls = inst.cls
        if cls == "Scissors":
            steps.extend(scissors_steps(inst, steps[-1], ctx))
            return
        if cls == "LiterarySaga":
            steps.extend(_dlc_items.literary_saga_steps(inst, steps[-1], ctx))
            return
        target = inst
        if cls == "Snapshot":
            if not inst.nested:
                return
            target = inst.nested[0]
        tile_hook = TILE_HOOKS.get(target.cls)
        word_hook = WORD_HOOKS.get(target.cls)
        sub_hook = SUBMISSION_HOOKS.get(target.cls)
        if tile_hook is None and word_hook is None and sub_hook is None:
            return
        label = inst.slug if target is inst else f"{inst.slug}>{target.slug}"
        groups = getattr(ctx, "groups", None) or [list(range(len(ctx.tiles)))]
        if len(groups) == 1 and groups[0] == list(range(len(ctx.tiles))) and sub_hook is None:
            # One word = the whole path: tile and word bonus on consecutive steps, which
            # score exactly like the pre-DLC single step.
            step = steps[-1].next()
            if tile_hook is not None:
                for i in range(len(ctx.tiles)):
                    tile_hook(target, step, i, ctx)
            if word_hook is not None:
                word_hook(target, step, ctx)
            step.item = label
            steps.append(step)
            return
        with ctx.view_all():
            full = ctx.saved
            # Item.ApplyItemToScore: ApplyTileBonus over every group's tiles concatenated
            # (list4) while TileScores stay in path order -- index i reads list4[i] and
            # writes TileScores[i].
            cat = [k for grp in groups for k in grp]
            step = steps[-1].next()
            if tile_hook is not None:
                ctx.set_view(full, cat)
                for i in range(len(cat)):
                    tile_hook(target, step, i, ctx)
            step.item = label
            steps.append(step)
            if word_hook is not None:
                for grp in groups:
                    if not grp:
                        continue
                    step = steps[-1].next()
                    ctx.set_view(full, grp, all_positions=cat)
                    word_hook(target, step, ctx)
                    step.item = label
                    steps.append(step)
            if sub_hook is not None:
                step = steps[-1].next()
                ctx.set_view(full, list(range(len(full[0]))), all_positions=cat)
                sub_hook(target, step, ctx)
                step.item = label
                steps.append(step)

    def _default_groups(self, path: list[int], tiles: list[ETile], word_list: list[str]) -> list[list[int]] | None:
        """SubmittedWords groups when the caller passed only the word text: lowercase
        letters form the lowercase word (GetValidUpperAndLowerCaseWordsFromTiles);
        a Honeypot "a b" splits where the first word's letters run out."""
        if len(word_list) < 2:
            return None
        lower = [i for i, t in zip(path, tiles) if t.is_lowercase_letter()]
        if lower and not ("Honeypot" in (self.item_classes or set())):
            upper = [i for i, t in zip(path, tiles) if not t.is_lowercase_letter()]
            return [g for g in (upper, lower) if g]
        need = len(word_list[0])
        got = 0
        for k, t in enumerate(tiles):
            if got >= need:
                return [list(path[:k]), list(path[k:])]
            got += max(len(_dlc.word_srep(t)), 0 if t.glyph == G_BRACKET else 1)
        return None

    @property
    def poison_factor(self) -> float:
        """``ApplyPoisonEffect``: 0.1f + (Matcha VariableValue / 2) * 0.05f per Matcha (float32)."""
        import numpy as np

        f = np.float32(0.1)
        for it in self.unpacked:
            if it.cls == "Matcha":
                f = np.float32(f + np.float32(np.float32(it.var(0) // 2) * np.float32(0.05)))
        return float(f)

    def _boss_step(self, prev: Step, name: str, mod: int, tiles: list[ETile]) -> Step:
        step = prev.next()
        if name == "ReducedLetterValue":
            step.ts = [P.sub(v, mod) for v in step.ts]
        elif self.prismatic:
            # Prismatic Crystal: Fox takes a wallet colour (no money); Robo Monkey scales
            # with the colour-cash count.
            if name == "NegativeMoney" and self.colour_cash:
                step.wb = WordBonus(-mod * len(self.colour_cash), False)
            elif name == "StealsMoney":
                step.wallet_remove = 1
        elif name == "StealsMoney" and step.money > 0:
            step.money = max(step.money - mod, 0)
        elif name == "NegativeMoney" and self.money > 0:
            step.wb = WordBonus(-mod * step.money, False)
        step.item = f"boss:{name}"
        return step


def _emit_wallet_add(step: Step, tiles: list[ETile]) -> None:
    """``GetColourCashFromTiles``: the game's own step, carried by the step before it."""
    cash = [t.tile_type for t in tiles if t.tile_type != NORMAL]
    if cash:
        step.wallet_add = cash


def _nested_states(*items) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """``EngineResult.final_nested`` of (pin, stickers, stamps) after a submit."""
    out: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for it in (items[0], *items[1], *items[2]):
        if it is not None and it.nested:
            out.setdefault(it.slug, [(n.cls, n.state) for n in it.nested])
    return out


# Classes whose scoring hooks mutate per-instance counters during a submit.
_STATEFUL = frozenset({
    "Bicycle", "BirthdayCake", "MovieCamera", "Neapolitan", "MichaelsBook",
    "MutatingDNA", "Ruler", "ErrorItem", "MushroomUpgrade", "NestEgg",
    # DLC (dlc_items): counters kept in inst.state["f:<Field>"].
    "Owl", "Gloves", "MagicBeans", "Basket", "FrostBite", "InfiniteLoop", "Stopwatch",
    "LifeBelt", "LucrativeInvestment", "Horoscope", "DeadBattery", "WheelOfFortune",
})


def _fresh(inst: ItemInst | None) -> ItemInst | None:
    """Per-submit instance: clone only when a hook could mutate it."""
    if inst is None:
        return None
    if inst.cls in _STATEFUL or inst.nested:
        return inst.clone()
    return inst


def final_score(steps: list[Step]) -> int | float:
    """``GetScoreFromScoreCalcInfo``."""
    if not steps:
        return 0
    total: int | float = 0
    for v in steps[-1].ts:
        total = P.add(total, v)
    for step in steps:
        wb = step.wb
        if wb is None:
            continue
        if wb.mult:
            total = P.div(P.mul(total, wb.value), 100)
        else:
            total = P.add(total, wb.value)
    return total


# Item.GetAccumulatorWords for items whose list is fixed.
_FIXED_ACCUMULATOR_WORDS = {
    "BarChart": (
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
        "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
        "eighteen", "nineteen", "twenty", "twentyone", "twentytwo", "twentythree",
        "twentyfour", "twentyfive",
    ),
    "ChessStrategyGuide": ("pawn", "knight", "bishop", "rook", "queen", "king"),
    "FlashyFountainPen": (
        "red", "blue", "void", "shiny", "purple", "gold", "white", "green", "pink", "glitch", "cactus",
    ),
}


def _accumulator_words(extras: dict[str, Any], items: list[ItemInst]) -> list[str]:
    """Words ``Vocabulary`` accepts from player items before the dictionary.

    Melmod exports the live list (``accumulator_words``, needed for Microphone,
    whose item names depend on unlocks); older captures derive the fixed lists.
    """
    exported = _extra_json(extras, "accumulator_words")
    if isinstance(exported, list):
        return sorted({str(w).lower() for w in exported if str(w).strip()})
    words: set[str] = set()
    for it in items:
        for inst in [it] + (it.nested if it.cls == "RandomAccessMemory" else []):
            words.update(_FIXED_ACCUMULATOR_WORDS.get(inst.cls, ()))
            if inst.cls == "MichaelsBook" and inst.state.get("current_word"):
                words.add(str(inst.state["current_word"]).lower())
    return sorted(words)


def _dlc_ref_classes() -> frozenset[str]:
    return _dlc.NEW_ITEM_CLASSES


def _accumulator_pairs(extras: dict[str, Any]) -> list[tuple[str, str]]:
    """``InventoryCache.PertinentAccumulatorPairs`` (Honeypot two-word accumulator names)."""
    raw = _extra_json(extras, "accumulator_pairs")
    out: list[tuple[str, str]] = []
    if isinstance(raw, list):
        for p in raw:
            if isinstance(p, list) and len(p) >= 2:
                out.append((str(p[0]).lower(), str(p[1]).lower()))
    return out


def _historic_words(extras: dict[str, Any]) -> list[HistWord]:
    exact = _extra_json(extras, "historic_words_exact")
    rows = exact if isinstance(exact, list) else _extra_json(extras, "historic_words")
    out: list[HistWord] = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            skipped = bool(row.get("skipped") or row.get("is_skipped"))
            try:
                score = int(float(row.get("score") or 0))
            except (TypeError, ValueError):
                score = 0
            hist = HistWord(
                score=score,
                skipped=skipped,
                red_count=int(row.get("red_tile_count") or 0),
                green_count=int(row.get("green_tile_count") or 0),
                tile_types=tuple(str(t) for t in row.get("tile_types") or ()),
            )
            if row.get("first_srep"):
                hist.first_srep = str(row["first_srep"])
                hist.first_is_letter = len(hist.first_srep) == 1 and hist.first_srep.isalpha()
            out.append(hist)
    if isinstance(exact, list):
        return out  # melmod game_state: exactly _previousWords
    # The game's _previousWords for this encounter; stale melmod rows beyond the
    # live count (e.g. from an earlier encounter) are dropped.
    live = _extra_int(extras, "scoring_previous_words_count")
    if live is not None and 0 <= live < len(out):
        out = out[len(out) - live :] if live else []
    first = str(_extra(extras, "previous_word_first_letter") or "").strip().lower()
    if first and not any(w.first_srep for w in out):
        target = next((w for w in reversed(out) if not w.skipped), None)
        if target is None:
            target = HistWord(score=0)
            out.append(target)
        target.first_srep = first
        target.first_is_letter = len(first) == 1 and first.isalpha()
    return out


# --------------------------------------------------------------------- fast path
#
# ``_score_fast`` is ``_score_ref`` with everything that depends only on the plan cached
# on the plan (``_PlanCache``, built on the first score). Invariants it relies on:
#
# * A plan is not mutated after its first score: grid tiles, board metadata (scattered
#   item states), extras, items (levels / variables / colours / state) and the scalar
#   fields. The one exception is ``solver._expected_score`` swapping ``plan.stickers`` /
#   ``plan.stamps`` for Capybara orderings: the slot-order cache is keyed on the identity
#   of those lists and their items, so a swap just selects (or builds) another entry.
#   Anything else that mutates a scored plan must call ``plan.invalidate_score_cache()``.
# * Items outside ``_STATEFUL`` (and without nested items) never mutate themselves in a
#   hook (the reference shares them across submits too), so per-slot resolved hooks and
#   scattered-item templates can be shared; ``_STATEFUL`` / container items are still
#   cloned per call exactly like ``_fresh``.
# * Hooks only read ``ctx.sels`` and curse-type lists, so tiles share ``Selection``
#   objects where they cannot differ and ``items._selection_curse_types`` is memoized.
# * ``items.LOCAL_TILE_HOOKS`` (see there): per (item, grid tile) we probe whether the
#   hook can change the step at all and skip it where it cannot; where it can, the hook
#   itself runs, so the arithmetic is still the game's.
# * Each call's ``Ctx`` is a copy of a per-plan template dict (plan-only fields) with the
#   per-call fields and fresh lists / flags set; the slot-order lookup first checks the
#   last result by the ids of the pin and slot items (references kept alive); shared
#   scattered templates are resolved once per tile like slot items (no-hook items add no
#   step either way).
# * ``items.FAST_HOOKS``: drop-in versions of hot hooks (same arithmetic) that precompute
#   grid-tile facts per plan in ``_PlanCache.hk``; ``_score_ref`` runs the plain ports.


class _TileRec:
    """Per grid tile facts the scorer reads on every call."""

    __slots__ = ("value", "vl", "cursed", "sel", "bits")

    def __init__(self, plan: EnginePlan, t: ETile) -> None:
        self.value = t.value
        self.vl = plan.variable_letter(t)
        self.cursed = True if t.glyph != G_LETTER or t.suit != SUIT_NONE else self.vl
        self.sel = Selection(wobbly=self.vl)  # shared by every path without chess / path items
        item = t.glyph == G_ITEM and bool(t.item)
        self.bits = ((_B_GLITCH if t.tile_type == GLITCH else 0) | (_B_PINK if t.tile_type == PINK else 0)
                     | (_B_ITEM if item else 0) | (_B_CHESS if t.glyph == G_CHESS else 0)
                     | (_B_CURRENCY if t.glyph == G_CURRENCY else 0))


_B_GLITCH, _B_PINK, _B_ITEM, _B_CHESS, _B_CURRENCY = 1, 2, 4, 8, 16
_ORDERS_MAX = 512  # Capybara scores up to 20k orderings on one plan


class _PlanCache:
    __slots__ = ("recs", "rack", "gdn", "scat", "orders", "masks", "vlx", "chess", "ctx0", "last_order",
                 "sel", "scr", "hk", "native")

    def __init__(self, plan: EnginePlan) -> None:
        self.recs = [_TileRec(plan, t) for t in plan.grid.tiles]
        self.rack = min(10, plan.rack_count)
        michael = str(plan.extras.get("michael_summoned_bosses_defeated") or "").lower() == "true"
        self.gdn = 0 if michael else plan.grid_number
        self.scat: dict[int, ItemInst] = {}  # tile idx -> scattered item template
        self.orders: dict[tuple, tuple] = {}  # (id stickers, id stamps, id pin) -> (identity, entries)
        self.masks: dict[int, tuple] = {}  # id(item) -> (item, per grid tile "hook can act")
        self.vlx: dict[tuple, bool] = {}  # (tile idx, path item classes) -> variable letter
        self.chess: dict[tuple, Selection] = {}  # (prev idx, cur idx, wobbly) -> selection
        self.ctx0 = _ctx_template(plan, self.gdn)  # Ctx.__dict__ of the plan-only fields
        # Last _orders result: (ids of pin + slot items, value, pin, sticker items, stamp items);
        # the item references keep the keyed ids from being reused.
        self.last_order: tuple | None = None
        self.sel: dict[tuple, Selection] = {}  # (tile idx, wobbly) -> non-chess selection (path items)
        self.scr: dict[int, Any] = {}  # tile idx -> resolved scattered item (_resolve) or _DYN
        self.hk: dict = {}  # items.FAST_HOOKS per-plan precomputation
        self.native = None  # engine.native compiled plan (NativeHandle) or a falsy failure


def _ctx_template(plan: EnginePlan, gdn: int) -> dict[str, Any]:
    """``Ctx.__dict__`` as ``_score_fast`` builds it, with placeholders for the per-call
    fields (tiles, sels, words, slot lists, pin, plan, flags, cursed, variable_letter,
    nondeterministic), which every call overwrites."""
    c = Ctx(plan.grid, [], [], [], plan.grid_number, plan.prev_words, [], [], None, plan.unpacked,
            plan.hungry_snake, plan.martini_all, plan.cursed_bosses_defeated, plan.challenge)
    c.grid_data_number = gdn
    c.challenges = plan.challenges
    d = dict(c.__dict__)
    d["plan"] = None  # set per call (no plan -> cache -> plan reference cycle)
    return d


_DYN = object()  # _PlanCache.scr: scattered item applied per call (_apply_dyn)
_FAST_HOOKS = _items.FAST_HOOKS
_new_ctx = Ctx.__new__


def _plan_cache(plan: EnginePlan) -> _PlanCache:
    pc = plan.__dict__.get("_fastcalc")
    if pc is None:
        pc = plan.__dict__["_fastcalc"] = _PlanCache(plan)
    return pc


def _is_cursed_fast(self: EnginePlan, t: ETile) -> bool:
    gt = self.grid.tiles
    k = t.idx
    if 0 <= k < len(gt) and gt[k] is t:
        return _plan_cache(self).recs[k].cursed
    return self._is_cursed_ref(t)


def _hook_mask(plan: EnginePlan, pc: _PlanCache, target: ItemInst, hook) -> list[bool]:
    """Per grid tile: can local tile ``hook`` change the step there (probed on 1-tile contexts)."""
    hit = pc.masks.get(id(target))
    if hit is not None and hit[0] is target:
        return hit[1]
    grid = plan.grid
    mask = []
    for t in grid.tiles:
        rec = pc.recs[t.idx]
        ctx = Ctx(grid, [t], [rec.sel], [], plan.grid_number, plan.prev_words, [], [], None, [],
                  plan.hungry_snake, plan.martini_all, 0, plan.challenge)
        ctx.cursed = [rec.cursed]
        ctx.challenges = plan.challenges
        ctx.plan = plan
        ctx.variable_letter = [rec.vl]
        acts = False
        for probe in (7, -3, 1000003):
            s = Step([probe], 5, 1)
            hook(target, s, 0, ctx)
            v = s.ts[0]
            if (type(v) is not int or v != probe or s.wb is not None or s.money != 5 or s.consumables != 1
                    or s.float_mult or s.item or s.note or ctx.nondeterministic or ctx.flags):
                acts = True
                break
        mask.append(acts)
    pc.masks[id(target)] = (target, mask)
    return mask


def _resolve(plan: EnginePlan, pc: _PlanCache, inst: ItemInst):
    """``_apply`` pre-resolved for a shared (uncloned) item: (inst, target, tile hook, word
    hook, label, mask | None); target None = Scissors; None = ``_apply`` is a no-op."""
    if inst.cls == "Scissors":
        return (inst, None, None, None, None, None)
    if inst.cls == "LiterarySaga":
        return None  # the fast path scores one word; Literary Saga needs two or more
    target = inst
    if inst.cls == "Snapshot":
        if not inst.nested:
            return None
        target = inst.nested[0]
    tcls = target.cls
    th = TILE_HOOKS.get(tcls)
    wh = WORD_HOOKS.get(tcls)
    th = _FAST_HOOKS.get(th, th)
    wh = _FAST_HOOKS.get(wh, wh)
    if tcls in SUBMISSION_HOOKS:
        return "dyn"
    if th is None and wh is None:
        return None
    label = inst.slug if target is inst else f"{inst.slug}>{target.slug}"
    mask = None
    if th is not None and tcls in LOCAL_TILE_HOOKS and tcls not in _STATEFUL:
        mask = _hook_mask(plan, pc, target, th)
    return (inst, target, th, wh, label, mask)


def _order_template(plan: EnginePlan) -> list[tuple[str, int]]:
    """GetAllItems slot order of ``_score_ref`` as (kind, slot)."""
    stickers, stamps = plan.stickers, plan.stamps
    out: list[tuple[str, int]] = []
    if plan.character_item is not None:
        out.append(("pin", -1))
    if "PlayingFavourites" in plan.challenges:
        out += [("sticker", i) for i, s in enumerate(stickers)
                if s is not None and i + 1 < len(stickers) and stickers[i + 1] is not None
                and stickers[i + 1].cls == "LeftHumanHand"]
        out += [("sticker", i) for i, s in enumerate(stickers) if s is not None and s.cls == "LeftHumanHand"][:1]
        right = [i for i, s in enumerate(stamps) if s is not None and s.cls == "RightHumanHand"][:1]
        out += [("stamp", i) for i in right]
        if right and right[0] < 4 and right[0] + 1 < len(stamps) and stamps[right[0] + 1] is not None:
            out.append(("stamp", right[0] + 1))
    else:
        out += [("sticker", i) for i, s in enumerate(stickers) if s is not None]
        out += [("stamp", i) for i, s in enumerate(stamps) if s is not None]
    return out


def _needs_clone(inst: ItemInst | None) -> bool:
    return inst is not None and (inst.cls in _STATEFUL or bool(inst.nested))


def _orders(plan: EnginePlan, pc: _PlanCache):
    """(sticker slots to clone, stamp slots to clone, clone pin, entries) for the current
    slots; entries are (kind, slot, repeats, resolved | None = per-call instance)."""
    stickers, stamps, ch = plan.stickers, plan.stamps, plan.character_item
    key = (id(stickers), id(stamps), id(ch))
    hit = pc.orders.get(key)
    if hit is not None:
        ident, val = hit
        if (ident[0] is ch and len(ident[1]) == len(stickers) and len(ident[2]) == len(stamps)
                and all(a is b for a, b in zip(ident[1], stickers))
                and all(a is b for a, b in zip(ident[2], stamps))):
            return val
    clone_st = [i for i, s in enumerate(stickers) if _needs_clone(s)]
    clone_sp = [i for i, s in enumerate(stamps) if _needs_clone(s)]
    clone_ch = _needs_clone(ch)
    human_boy = max(0, ch.var(1) - 1) if plan.favourite_stamps and ch is not None else 0
    entries = []
    for kind, slot in _order_template(plan):
        inst = ch if kind == "pin" else (stickers[slot] if kind == "sticker" else stamps[slot])
        if inst.cls in ("RandomAccessMemory", "Frankenstein"):
            entries.append((kind, slot, -1, None))  # parts applied per call, no repeats
            continue
        reps = 1
        if kind == "stamp" and slot in plan.favourite_stamps:
            reps += human_boy
        if kind == "stamp" and slot in plan.overhand:
            # _score_ref: `for _ in range(overhand)` after the Human Boy repeats, so a
            # negative Overhand adds nothing (it must not cancel the item or Human Boy).
            reps += max(0, plan.overhand[slot])
        cloned = clone_ch if kind == "pin" else (slot in clone_st if kind == "sticker" else slot in clone_sp)
        if cloned:
            entries.append((kind, slot, reps, None))
            continue
        r = _resolve(plan, pc, inst)
        if r == "dyn":
            entries.append((kind, slot, reps, None))
        elif r is not None:
            entries.append((kind, slot, reps, r))
    val = (clone_st, clone_sp, clone_ch, entries)
    if len(pc.orders) >= _ORDERS_MAX:
        pc.orders.clear()
    # The identity entry keeps the keyed lists alive, so their ids cannot be reused.
    pc.orders[key] = ((ch, tuple(stickers), tuple(stamps), stickers, stamps), val)
    return val


def _scattered(plan: EnginePlan, pc: _PlanCache, t: ETile) -> ItemInst:
    """On-path scattered item as ``_score_ref`` builds it; shared unless it needs a clone."""
    tmpl = pc.scat.get(t.idx)
    if tmpl is None:
        state = (plan.grid.board.tiles[t.row][t.col].metadata or {}).get("scattered_item_state")
        tmpl = inst_from_state(state) if isinstance(state, dict) else make_item(t.item, plan._scatter_level(t))
        tmpl.is_scattered = True
        tmpl.scatter_idx = t.idx
        for _ in range(plan.cable_cars):
            if tmpl.is_sticker:
                tmpl.upgrade(0)
        pc.scat[t.idx] = tmpl
    return tmpl.clone() if _needs_clone(tmpl) else tmpl


def _final_score_fast(steps: list[Step]) -> int | float:
    """``final_score``: plain ``sum`` when no partial sum can clamp."""
    ts = steps[-1].ts
    total: int | float = sum(ts) if ts else 0
    # All plain ints (else the sum is a float / numpy scalar) and every partial sum bounded
    # below int64: identical to the clamped ScorePacket fold.
    if not (type(total) is int and (not ts or len(ts) * max(max(ts), -min(ts)) < P.INT64_MAX)):
        total = 0
        for v in ts:
            total = P.add(total, v)
    for step in steps:
        wb = step.wb
        if wb is None:
            continue
        if wb.mult:
            total = P.div(P.mul(total, wb.value), 100)
        else:
            total = P.add(total, wb.value)
    return total


def _chess_selection(plan: EnginePlan, prev: ETile, cur: ETile, tiles: list[ETile], i: int, sel: Selection) -> None:
    """Chess part of ``EnginePlan.selections`` (depends only on (prev, cur) unless Full Moon)."""
    if cur.glyph == G_CHESS and (cur.white != prev.white or plan.king_of_bridge):
        sel.method = SEL_TAKE
    elif not plan.sicilian and plan._chess_moves_generated(prev, tiles[:i]):
        ep = plan._en_passant(prev, cur)
        if ep is not None:
            sel.method = SEL_EN_PASSANT
            sel.en_passant = ep
    if not plan.sicilian and prev.piece in ("rook", "bishop", "queen") and plan._chess_moves_generated(prev, tiles[:i]):
        sel.move_distance = plan._slide_distance(prev, cur)


def _apply_dyn(inst: ItemInst, steps: list[Step], ctx: Ctx, n: int) -> None:
    """``EnginePlan._apply`` for a per-call (cloned or scattered) instance."""
    cls = inst.cls
    if cls == "Scissors":
        steps.extend(scissors_steps(inst, steps[-1], ctx))
        return
    if cls == "LiterarySaga":
        steps.extend(_dlc_items.literary_saga_steps(inst, steps[-1], ctx))
        return
    target = inst
    if cls == "Snapshot":
        if not inst.nested:
            return
        target = inst.nested[0]
    th = TILE_HOOKS.get(target.cls)
    wh = WORD_HOOKS.get(target.cls)
    sh = SUBMISSION_HOOKS.get(target.cls)
    if th is None and wh is None and sh is None:
        return
    th = _FAST_HOOKS.get(th, th)
    wh = _FAST_HOOKS.get(wh, wh)
    label = inst.slug if target is inst else f"{inst.slug}>{target.slug}"
    if th is not None or wh is not None:
        prev = steps[-1]
        step = Step(list(prev.ts), prev.money, prev.consumables)
        if th is not None:
            for i in range(n):
                th(target, step, i, ctx)
        if wh is not None:
            wh(target, step, ctx)
        step.item = label
        steps.append(step)
    if sh is not None:
        prev = steps[-1]
        step = Step(list(prev.ts), prev.money, prev.consumables)
        sh(target, step, ctx)
        step.item = label
        steps.append(step)


def _score_fast(self: EnginePlan, path: list[int], word: str = "", *, words: list[str] | None = None,
                groups: list[list[int]] | None = None, sels_in=None) -> EngineResult:
    if self.dlc_ref or self.rng is not None or groups is not None or sels_in is not None or (words is not None and len(words) > 1) or " " in word.strip():
        return self._score_ref(path, word, words=words, groups=groups, sels_in=sels_in)
    pc = self.__dict__.get("_fastcalc") or _plan_cache(self)
    grid = self.grid
    gt = grid.tiles
    recs = pc.recs
    tiles = [gt[i] for i in path]
    trecs = [recs[i] for i in path]
    n = len(tiles)

    bits = 0
    npink = 0
    for r in trecs:
        b = r.bits
        if b:
            bits |= b
            if b & _B_PINK:
                npink += 1

    # selections(): shared per-tile Selection unless path items or a chess predecessor matter.
    if bits & _B_ITEM:
        path_items = [t for t in tiles if t.glyph == G_ITEM and t.item]
        path_classes = {ITEMS[t.item].cls for t in path_items if t.item in ITEMS}
    else:
        path_items = ()
        path_classes = None
    if not path_classes and not bits & _B_CHESS:
        sels = [r.sel for r in trecs]
    else:
        sels = []
        prev = None
        wkey = frozenset(path_classes) if path_classes else None
        for i, cur in enumerate(tiles):
            if wkey is not None:
                vk = (cur.idx, wkey)
                wob = pc.vlx.get(vk)
                if wob is None:
                    wob = pc.vlx[vk] = self.variable_letter(cur, tiles, tiles, True)
            elif prev is None or prev.glyph != G_CHESS:
                sels.append(trecs[i].sel)
                prev = cur
                continue
            else:
                wob = trecs[i].vl
            if prev is not None and prev.glyph == G_CHESS:
                if self.full_moon:
                    sel = Selection(wobbly=wob)
                    _chess_selection(self, prev, cur, tiles, i, sel)
                else:
                    ck = (prev.idx, cur.idx, wob)
                    sel = pc.chess.get(ck)
                    if sel is None:
                        sel = pc.chess[ck] = Selection(wobbly=wob)
                        _chess_selection(self, prev, cur, tiles, i, sel)
            else:
                # Plain Selection(wobbly=wob): shared per (tile, wobbly) like rec.sel.
                sk = (cur.idx, wob)
                sel = pc.sel.get(sk)
                if sel is None:
                    sel = pc.sel[sk] = Selection(wobbly=wob)
            sels.append(sel)
            prev = cur

    word_list = words if words is not None else (word.lower().split() if word else [])

    st_items, sp_items, character_item = self.stickers, self.stamps, self.character_item
    okey = (id(character_item), *map(id, st_items), -1, *map(id, sp_items))
    lo = pc.last_order
    if lo is not None and lo[0] == okey:
        clone_st, clone_sp, clone_ch, entries = lo[1]
    else:
        val = _orders(self, pc)
        pc.last_order = (okey, val, character_item, tuple(st_items), tuple(sp_items))
        clone_st, clone_sp, clone_ch, entries = val
    stickers = list(st_items)
    for i in clone_st:
        stickers[i] = stickers[i].clone()
    stamps = list(sp_items)
    for i in clone_sp:
        stamps[i] = stamps[i].clone()
    if clone_ch:
        character_item = character_item.clone()

    # Ctx from the per-plan template: same field values as Ctx(...) + the assignments of
    # _score_ref, with fresh per-call lists / flags.
    d = pc.ctx0.copy()
    d["tiles"] = tiles
    d["sels"] = sels
    d["words"] = word_list
    d["stickers"] = stickers
    d["stamps"] = stamps
    d["character_item"] = character_item
    d["plan"] = self
    d["flags"] = {}
    d["variable_letter"] = [r.vl for r in trecs]
    d["cursed"] = [r.cursed for r in trecs]
    if bits & _B_GLITCH:
        d["nondeterministic"] = True
    ctx = _new_ctx(Ctx)
    ctx.__dict__ = d

    steps: list[Step] = [Step([r.value for r in trecs], self.money, pc.rack)]

    hourglass_odd = self.hourglass_odd
    if not hourglass_odd:
        for name, mod in self.boss_mods:
            steps.append(self._boss_step(steps[-1], name, mod, tiles))

    if "TheBonesRound" in self.challenges and any(t.suit != SUIT_NONE for t in tiles):
        from cursed_words_solver.engine.poker import HAND_POINTS, poker_hand

        step = steps[-1].next()
        hand, kind = poker_hand(tiles, 3 if self.martini_all else 5)
        if hand is not None and kind in HAND_POINTS:
            step.wb = WordBonus(HAND_POINTS[kind], False)
            step.note = kind
        steps.append(step)

    if bits & _B_CURRENCY:
        step = steps[-1].next()
        for t in tiles:
            if t.glyph == G_CURRENCY:
                step.money += LETTER_VALUES.get(t.letter, 1) if self.kokeshi else 1
        steps.append(step)
    if self.prismatic:
        _emit_wallet_add(steps[-1], tiles)
    if npink:
        step = steps[-1].next()
        for _ in range(npink):
            if step.money > 0:
                step.money -= 1
        steps.append(step)

    # Item order: scattered path items, then GetAllItems(), as (resolved | None, inst, repeats).
    order: list[tuple] = []
    if path_items:
        scr = pc.scr
        for t in path_items:
            r = scr.get(t.idx)
            if r is None and t.idx not in scr:
                # Shared (never cloned) templates resolve once like slot items; clones,
                # containers and Literary Saga go through _apply_dyn every call.
                tmpl = _scattered(self, pc, t)
                if tmpl is pc.scat[t.idx] and tmpl.cls not in ("LiterarySaga", "RandomAccessMemory", "Frankenstein"):
                    r = _resolve(self, pc, tmpl)
                    if r == "dyn":
                        r = _DYN
                else:
                    r = _DYN
                scr[t.idx] = r
            if r is None:
                continue  # no scoring hook: _apply_dyn adds no step
            if r is _DYN:
                order.append((None, _scattered(self, pc, t), 1))
            else:
                order.append((r, None, 1))
    for kind, slot, reps, r in entries:
        if r is not None:
            order.append((r, None, reps))
        else:
            inst = character_item if kind == "pin" else (stickers[slot] if kind == "sticker" else stamps[slot])
            order.append((None, inst, reps))
    if hourglass_odd:
        order.reverse()

    for r, inst, reps in order:
        if r is None:
            if inst.cls in ("RandomAccessMemory", "Frankenstein"):
                for part in inst.nested:
                    _apply_dyn(part, steps, ctx, n)
            else:
                for _ in range(reps):
                    _apply_dyn(inst, steps, ctx, n)
            continue
        inst, target, th, wh, label, mask = r
        if target is None:  # Scissors
            for _ in range(reps):
                steps.extend(scissors_steps(inst, steps[-1], ctx))
            continue
        for _ in range(reps):
            prev = steps[-1]
            step = Step(list(prev.ts), prev.money, prev.consumables)
            if th is not None:
                if mask is None:
                    for i in range(n):
                        th(target, step, i, ctx)
                else:
                    for i in range(n):
                        if mask[path[i]]:
                            th(target, step, i, ctx)
            if wh is not None:
                wh(target, step, ctx)
            step.item = label
            steps.append(step)

    if hourglass_odd:
        for name, mod in reversed(self.boss_mods):
            steps.append(self._boss_step(steps[-1], name, mod, tiles))

    if "Lexographer" in self.challenges:
        step = steps[-1].next()
        for i in range(n):
            if sels[i].wobbly or ctx.cursed[i]:
                step.ts[i] = 0
        steps.append(step)

    for prev in self.prev_words:
        if prev.green_count > 0:
            step = steps[-1].next()
            step.wb = WordBonus(P.mul(prev.green_count, P.scale(prev.score, 0.1)), False, True)
            step.note = "poison"
            steps.append(step)

    final_states: dict[str, dict[str, Any]] = {}
    if character_item is not None:
        final_states[character_item.slug] = character_item.state
    for it in stickers:
        if it is not None:
            final_states.setdefault(it.slug, it.state)
    for it in stamps:
        if it is not None:
            final_states.setdefault(it.slug, it.state)
    return EngineResult(_final_score_fast(steps), steps, ctx.nondeterministic, final_states,
                        _nested_states(character_item, stickers, stamps))


def use_fastcalc(enabled: bool) -> None:
    """Switch ``EnginePlan.score`` / ``is_cursed`` and the curse-type memo (process-wide)."""
    EnginePlan.score = _score_fast if enabled else EnginePlan._score_ref
    EnginePlan.is_cursed = _is_cursed_fast if enabled else EnginePlan._is_cursed_ref
    _items._selection_curse_types = (
        _items._selection_curse_types_memo if enabled else _items._selection_curse_types_ref
    )


# Reference switch: CWS_NO_FASTCALC=1 scores with the straight port only.
FASTCALC = os.environ.get("CWS_NO_FASTCALC") != "1"
use_fastcalc(FASTCALC)

# Native scorer (cws_native, optional): EnginePlan.score_fast_value only. CWS_NO_NATIVE=1
# (or CWS_NO_FASTCALC=1) keeps everything on Python.
from cursed_words_solver.engine import native as _native  # noqa: E402

_NATIVE_ON = _native.AVAILABLE
