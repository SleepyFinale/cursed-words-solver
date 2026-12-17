"""DLC tiles: glyphs, values, curses, flags, and the capture round trip (batch B2)."""

from __future__ import annotations

import json
import lzma
import os
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from cursed_words_solver.engine.calc import EnginePlan
from cursed_words_solver.engine.dlc_search import DlcSearch, Sel
from cursed_words_solver.game_state import replay_from_capture
from cursed_words_solver.sim.game import bridge, glyphs, importer
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game import grid_util as GU
from cursed_words_solver.sim.game.core import GridData, Rng, Tile
from cursed_words_solver.sim.game.items import make_item
from cursed_words_solver.sim.game.player import Player

from .dlc_catalog_shim import dlc_catalog

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sim" / "dlc_captures.json.xz"
# All captures of a machine: CWS_DLC_CAPTURES=~/.cursed_words_solver/round_logs
ALL_CAPTURES = os.environ.get("CWS_DLC_CAPTURES")


@pytest.fixture(autouse=True)
def _catalog():
    with dlc_catalog():
        yield


def _player(*items, ascension=0, **kw) -> Player:
    p = Player("WetDennis", ascension)
    p.pin = None
    for i, it in enumerate(items):
        if isinstance(it, str):
            it = make_item(it)
        slots = p.stickers if it.is_sticker else p.stamps
        slots[slots.index(None)] = it
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def _coloured(cls: str, *colours: str):
    it = make_item(cls)
    it.relevant_colours = list(colours)
    return it


def _captures():
    rows = json.loads(lzma.decompress(FIXTURE.read_bytes()).decode("utf-8"))
    if ALL_CAPTURES:
        for f in sorted(Path(ALL_CAPTURES).expanduser().glob("2*.json")):
            d = json.loads(f.read_text(encoding="utf-8"))
            cap = d.get("capture")
            if f.name[:8] >= "20261125" and isinstance(cap, dict) and isinstance(cap.get("pre_submit"), dict):
                rows.append({"name": f.stem, "capture": cap})
    return rows


# ---------------------------------------------------------------- captures

TILE_KEYS = ("glyph", "type", "letter", "number", "fraction", "suit", "piece", "white", "value", "value_modifier",
             "cactus_bonus", "srep_word", "rotation", "available")


def _score(capture):
    replay, _ = replay_from_capture({"capture": capture})
    if replay is None:
        return None
    r = EnginePlan.build(replay.board, replay.loadout).score(replay.path, " ".join(replay.words), words=replay.words)
    return int(r.int_score)


def test_dlc_captures_round_trip():
    """Import -> export gives back every tile (value included) and the same score."""
    bad = []
    glyphs_seen = Counter()
    scored = 0
    for row in _captures():
        gs = row["capture"]["pre_submit"]
        enc = importer.game_from_game_state(gs).encounter
        out = bridge.game_state(enc)
        for raw, new in zip(gs["grid"]["tiles"], out["grid"]["tiles"], strict=True):
            glyphs_seen[raw["glyph"]] += 1
            for k in TILE_KEYS:
                if (raw[k] if raw[k] is not None else "") != (new[k] if new[k] is not None else ""):
                    bad.append((row["name"], k, raw, new))
            if set(raw["flags"]) != set(new["flags"]):
                bad.append((row["name"], "flags", raw["flags"], new["flags"]))
        sub = row["capture"]["submission"]
        path = [enc.grid.at(t["x"], t["y"]) for t in (sub or {}).get("tiles") or ()]
        for raw in gs["grid"]["tiles"]:
            t = enc.grid.at(raw["x"], raw["y"])
            if raw["available"] and raw["cursed"] != (
                t.is_cursed(enc.player, grid=enc.grid) or t.is_variable_letter(enc.player, grid=enc.grid, selection=path)
            ):
                bad.append((row["name"], "cursed", raw, None))
        before = _score(row["capture"])
        scored += before is not None
        if before != _score({**row["capture"], "pre_submit": out}):
            bad.append((row["name"], "score", before, None))
    assert not bad, bad[:3]
    assert scored > 50
    assert {"Wire", "Dice", "Domino", "Zodiac", "Bracket", "HyperCurse"} <= set(glyphs_seen)


def test_second_export_is_identical():
    """The simulator's own additions (bag, archetypes, piggy bank, quests) survive a round trip."""
    gs = _captures()[0]["capture"]["pre_submit"]
    enc = importer.game_from_game_state(gs).encounter
    run = enc.player.run
    run.excluded_archetypes = ["Dice", "Wires"]
    t = Tile(tile_type=C.RED)
    t.set_domino(glyphs.domino_symbol(2, 5))
    t.custom_bag = True
    run.custom_bag_tiles = [t]
    from cursed_words_solver.sim.game.challenges import ChallengeRun

    munch = ChallengeRun(game_class="MunchTime", path=[(0, 1), (1, 1)], munched=[(0, 1)])
    run.challenge = munch
    run.active_challenges = [munch, ChallengeRun(game_class="SicilianDefense")]
    enc.player.colour_cash = [C.RED, C.VOID]
    out = json.loads(json.dumps(bridge.game_state(enc)))
    again = importer.game_from_game_state(out).encounter
    assert bridge.game_state(again)["run"] == bridge.game_state(enc)["run"]
    assert again.player.colour_cash == [C.RED, C.VOID]
    bag = again.player.run.custom_bag_tiles
    assert [(b.glyph, b.letter, b.tile_type, b.custom_bag) for b in bag] == [(C.G_DOMINO, t.letter, C.RED, True)]
    quests = again.player.run.active_challenges
    assert [q.game_class for q in quests] == ["MunchTime", "SicilianDefense"]
    assert quests[0].path == [(0, 1), (1, 1)] and quests[0].munched == [(0, 1)]


def test_visible_bag_counts_submitted_and_drawn_tiles():
    def row(letter, *flags):
        return {"glyph": "Letter", "type": "Normal", "letter": letter, "flags": list(flags)}

    gs = {
        "encounter": {"previous_words": [{"tiles": [row("a", "forever"), row("b", "forever"), row("c", "custom_bag")]}]},
        "grid": {"tiles": [row("a", "custom_bag"), row("d", "custom_bag"), row("d", "custom_bag"), row("e")]},
    }
    bag = importer.visible_bag(gs)
    assert Counter(t.letter for t in bag) == Counter("abcdd")
    assert all(t.custom_bag and not t.forever for t in bag)


# ---------------------------------------------------------------- values


def test_values_of_the_new_glyphs():
    p = _player()
    t = Tile()
    for face in range(1, 7):
        t.set_dice(face)
        assert t.get_value(p) == face == glyphs.dice_pips(t.letter)
    t.set_domino(glyphs.domino_symbol(3, 6))
    assert t.get_value(p) == 9
    for setter, sym in ((t.set_wire, glyphs.WIRES[0]), (t.set_zodiac, glyphs.ZODIAC_SIGNS[0]), (t.set_bracket, "("),
                        (t.set_hyper_curse, glyphs.HYPER_CURSE_SYMBOLS[0])):
        setter(sym)
        assert t.get_value(p) == 0
    t.set_dice(4)
    t.tile_type, t.value_modifier = C.PURPLE, 3
    assert t.get_value(p) == 9
    t.tile_type = C.VOID
    assert t.get_value(p) == -7


def test_cactus_is_worth_its_bonus_only():
    p = _player()
    t = Tile(letter="q", tile_type=C.CACTUS, value_modifier=5)
    assert t.get_value(p) == 0
    t.has_cactus_bonus, t.cactus_bonus = True, 12
    assert t.get_value(p) == 12
    copy = t.get_copy(False)
    assert not copy.has_cactus_bonus and copy.get_value(p) == 0


def test_value_overrides_in_game_order():
    gold = Tile(letter="q", tile_type=C.GOLD)
    red = Tile(letter="q", tile_type=C.RED)
    purple = Tile(letter="q", tile_type=C.PURPLE)
    shield = _coloured("Shield", C.RED)
    p = _player(shield, _coloured("GoldenEagle", C.PURPLE), money=7)
    assert gold.get_value(p) == 7
    assert red.get_value(p) == purple.get_value(_player(shield)) == shield.var(0)
    assert purple.get_value(p) == 7 * (p.unpacked_of("GoldenEagle")[0].var(0) // 2 + 1)  # before Shield
    p = _player("EmptyPlate", money=7)
    assert gold.get_value(p) == red.get_value(p) == 0
    # Beans 2: gold reads the wallet.
    p = _player(money=7)
    p.pin = make_item("PrismaticCrystal")
    p.colour_cash = [C.RED, C.RED, C.VOID]
    assert gold.get_value(p) == 3


def test_handbag_adds_colours():
    p = _player(_coloured("Handbag", C.PINK, C.GREEN, C.VOID))
    t = Tile(letter="a", tile_type=C.PINK)
    assert not t.is_type(C.GREEN)
    C.sync_type_aliases(p, [t])
    assert t.is_type(C.GREEN) and t.is_type(C.VOID) and not t.is_type(C.RED)
    assert t.get_copy(False).is_type(C.GREEN)


# ---------------------------------------------------------------- flags and text


def test_lowercase_letters():
    t = Tile(letter="a")
    t.set_lowercase("L")
    assert t.is_lowercase_letter() and t.srep(True) == "l" and t.srep() != "l"
    t.set_dice(2)
    assert t.lowercase and not t.is_lowercase_letter()
    copy = t.get_copy(False)
    assert copy.lowercase


def test_forever_needs_a_present_tile():
    for attr in ("empty", "in_void", "destroyed"):
        t = Tile(letter="a")
        setattr(t, attr, True)
        t.set_forever(True)
        assert not t.forever
    t = Tile(letter="a")
    t.set_forever(True)
    assert t.forever and t.get_copy(False).forever


def test_word_text_of_the_new_glyphs():
    t = Tile()
    t.set_zodiac(glyphs.ZODIAC_SIGNS[3])
    assert t.srep(True) == "*" and t.srep() == glyphs.ZODIAC_SIGNS[3]
    t.set_domino(glyphs.domino_symbol(1, 2))
    assert t.srep(True) == "*"
    t.set_bracket(")")
    assert t.srep(True) == ""
    t.set_dice(5)
    assert t.srep(True) == t.letter


def test_curse_types_and_wobbly():
    p = _player()
    for glyph, curse in ((C.G_WIRE, C.C_WIRE), (C.G_DICE, C.C_DICE), (C.G_HYPER, C.C_HYPER), (C.G_DOMINO, C.C_DOMINO),
                         (C.G_BRACKET, C.C_BRACKET), (C.G_ZODIAC, C.C_ZODIAC)):
        t = Tile(letter="x", glyph=glyph)
        assert t.curse_types(p) == [curse] and t.is_cursed(p)
    assert Tile(letter="z").curse_types(_player("SluggishZombie")) == [C.C_WOBBLY]
    assert not Tile(letter="z", glyph=C.G_DICE).is_variable_letter(_player("CremeCaramel"))
    assert Tile(letter="$", glyph=C.G_CURRENCY).is_variable_letter(_player("CremeCaramel"))


def test_evil_monkey_marks_the_wild_positions():
    p = _player()
    p.pin = make_item("EvilMonkey")
    first = 6 - p.pin.var(1)
    word = [Tile(letter="a") for _ in range(8)]
    assert [i for i, t in enumerate(word) if t.is_variable_letter(p, word_tiles=word)] == list(range(first, 6))
    outside = Tile(letter="b")
    assert outside.is_variable_letter(p, word_tiles=word[:first])
    assert not outside.is_variable_letter(p, word_tiles=word)


def test_required_tiles_refuse_the_rack():
    from cursed_words_solver.sim.game.challenges import ChallengeRun

    p = _player()
    t = Tile(letter="a", required=True)
    assert t.consumable_replacement_allowed(p)
    p.run.challenge = ChallengeRun(game_class="DLCHumanBoyUnlock")
    if hasattr(p.run, "active_challenges"):
        p.run.active_challenges = [p.run.challenge]
    assert not t.consumable_replacement_allowed(p)


# ---------------------------------------------------------------- random curses

N = 12000


def _curse_counts(p: Player, allow_items: bool = True) -> Counter:
    rng = Rng(5)
    out: Counter = Counter()
    for _ in range(N):
        t = Tile(letter="a")
        C.randomly_curse_tile(t, rng, p, allow_items)
        out[t.glyph] += 1
        out["suited"] += t.suit != C.SUIT_NONE
    return out


def test_random_curse_frequencies():
    """1% joker, else an even draw over the 11 options; one in ten of those is suited."""
    n = _curse_counts(_player())
    assert n[C.G_CARD] == pytest.approx(N * 0.01, abs=45)
    for g in (C.G_BLANK, C.G_CURRENCY, C.G_CHESS, C.G_NUMBER, C.G_FRACTION, C.G_DICE, C.G_DOMINO, C.G_WIRE, C.G_ZODIAC,
              C.G_BRACKET, C.G_ITEM):
        assert n[g] == pytest.approx(N * 0.99 / 11, abs=140), g
    assert n["suited"] > N * 0.08
    assert C.G_ITEM not in _curse_counts(_player(), allow_items=False)


def test_random_curses_skip_excluded_archetypes():
    p = _player()
    p.run.excluded_archetypes = ["Cards", "Numbers", "Wires", "Dice", "Zodiac"]
    n = _curse_counts(p)
    assert n["suited"] == 0
    assert set(n) - {"suited"} == {C.G_BLANK, C.G_CURRENCY, C.G_CHESS, C.G_DOMINO, C.G_BRACKET, C.G_ITEM}
    for g in (C.G_BLANK, C.G_ITEM):
        assert n[g] == pytest.approx(N / 6, abs=170)
    # The card roll is drawn even then: the stream does not shift.
    rng, ref = Rng(1), Rng(1)
    t = Tile(letter="a")
    p.run.excluded_archetypes = ["Cards", "Numbers", "Wires", "Dice", "Zodiac", "Chess", "Brackets", "Dominoes"]
    C.randomly_curse_tile(t, rng, p, False)
    ref.range(0, 10)
    assert t.glyph == (C.G_BLANK, C.G_CURRENCY)[ref.range(0, 2)]


def test_easy_random_curses():
    p = _player()
    p.run.excluded_archetypes = ["Chess"]
    rng = Rng(3)
    seen = set()
    for _ in range(300):
        t = Tile(letter="a")
        C.easy_randomly_curse_tile(t, rng, p)
        seen.add(t.glyph)
    assert seen == {C.G_BLANK, C.G_DICE, C.G_ZODIAC, C.G_ITEM, C.G_CARD}


def test_random_brackets_alternate():
    rng = Rng(9)
    seq = [glyphs.random_bracket(rng) for _ in range(40)]
    assert abs(seq.count("(") - seq.count(")")) <= 2
    twin = rng.fork("x")
    assert twin.next_bracket_open == rng.next_bracket_open


def test_random_dominoes_have_no_blank_side():
    rng = Rng(2)
    counts = Counter(glyphs.random_domino(rng) for _ in range(8400))
    assert len(counts) == 21 and all(0 not in glyphs.domino_values(s) for s in counts)
    doubles = sum(n for s, n in counts.items() if len(set(glyphs.domino_values(s))) == 1)
    assert doubles == pytest.approx(8400 * 6 / 36, abs=150)  # a double is half as likely


# ---------------------------------------------------------------- dominoes against the engine


class _EngineTile:
    """What the engine's domino moves read off a tile."""

    def __init__(self, idx: int, t: Tile, p: Player) -> None:
        self.idx, self.glyph, self.tile_type, self.value = idx, t.glyph, t.tile_type, t.get_value(p)
        self._t, self._p = t, p

    def domino(self):
        return glyphs.domino_values(self._t.letter)

    def domino_link_values(self):
        return GU.domino_link_values(self._t, self._p)


def _random_tile(rng: Rng, p: Player) -> Tile:
    t = Tile(letter="abcdeq"[rng.range(0, 6)])
    k = rng.range(0, 8)
    if k < 5:
        t.set_domino(glyphs.DOMINOES_BY_NUMBER[rng.range(0, 7)][0] if k else glyphs.random_domino(rng))
    elif k == 5:
        t.set_random_dice(rng)
    elif k == 6:
        t.set_number(rng.range(0, 7))
    if rng.range(0, 4) == 0:
        t.value_modifier = rng.range(-6, 3)
    if rng.range(0, 9) == 0:
        t.tile_type = C.WHITE
    return t


def test_domino_moves_match_the_engine():
    rng, p = Rng(11), _player()
    exits = 0
    for _ in range(400):
        tiles = [_random_tile(rng, p) for _ in range(12)]
        eng = SimpleNamespace(tiles=[_EngineTile(i, t, p) for i, t in enumerate(tiles)])
        index = {id(t): i for i, t in enumerate(tiles)}

        def plain(moves):
            def e(d):
                return None if d is None else (d.previous_path, d.flipped)

            return [(index[id(m.tile)], e(m.path1), e(m.path2), m.terminus_flipped) for m in moves]

        def eng_plain(sels):
            return [(s.idx, s.d1, s.d2, s.prior_flip) for s in sels]

        start = tiles[0]
        if start.glyph == C.G_DOMINO:
            moves, sels = [GU.DominoMove(start)], [Sel(0)]
        else:
            moves = GU.valid_domino_entries(start, tiles[1:], p)
            sels = DlcSearch._filter(eng, eng.tiles[0], [Sel(i) for i in range(1, 12)])
            assert plain(moves) == eng_plain(sels)
        used = [0]
        for _ in range(5):  # walk from domino to domino
            pairs = [(m, s) for m, s in zip(moves, sels) if m.tile.glyph == C.G_DOMINO and index[id(m.tile)] not in used[1:]]
            if not pairs:
                break
            m, s = pairs[rng.range(0, len(pairs))]
            used.append(index[id(m.tile)])
            moves = GU.valid_domino_exits(m, tiles, [tiles[i] for i in used], p)
            sels = DlcSearch._domino_exits(eng, eng.tiles, s, set(used))
            assert plain(moves) == eng_plain(sels)
            exits += len(moves)
    assert exits > 1000


def test_lucky_dice_links_its_visible_faces():
    p = _player()
    t = Tile()
    t.set_item(make_item("LuckyDice"))
    t.item.fields["_diceNumber"] = 4
    assert GU.domino_link_values(t, p) >= {1, 4, 5}


# ---------------------------------------------------------------- grid helpers


def test_knight_edge_and_centre_tiles():
    grid = GridData(width=5, height=5, tiles=[Tile(x=x, y=y, letter="a") for y in range(5) for x in range(5)])
    assert {(t.x, t.y) for t in GU.knight_tiles(grid, 0, 0)} == {(1, 2), (2, 1)}
    assert {(t.x, t.y) for t in GU.knight_tiles(grid, 0, 0, True)} == {(1, 2), (4, 2), (2, 1), (3, 1)}
    assert len(GU.edge_tiles(grid)) == 16
    centre = GU.centre_tile(grid)
    assert (centre.x, centre.y) == (2, 2)
    centre.destroyed = True
    assert GU.centre_tile(grid) is None
