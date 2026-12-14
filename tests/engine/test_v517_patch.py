"""Game patch v5.15 -> v5.17 (decompile diff, 2026-12-13).

Each test pins one rule the patch changed; see docs/game-research/_decompiled/dlc
(v5.17) vs dlc_v5_15.
"""

from __future__ import annotations

from cursed_words_solver.engine.item_data import ITEMS

from tests.engine.test_dlc_items import DIE, _domino, _put, score
from tests.engine.test_dlc_search import _search
from tests.engine.test_engine_item_rules import _loadout, _state, _word_mult, var
from tests.engine.test_engine_units import _board


def test_item_data_reflects_patch() -> None:
    assert ITEMS["honeypot"].rarity == "legendary" and ITEMS["honeypot"].cost == 30
    assert ITEMS["bagel"].food


def test_duck_scores_as_a_word_bonus() -> None:
    # v5.17: ApplyTileBonus -> ApplyWordBonus. Same score for one word; with several
    # word groups (lowercase / brackets) it now checks each group's numbers.
    b = _board(["xxt", "xxx", "xxx"])
    _put(b, 0, 0, "Number", "1", 1, number=1)
    _put(b, 0, 1, "Number", "2", 2, number=2)
    _put(b, 2, 2, "Dice", DIE[3], 3)  # off-path DLC glyph: reference scorer
    path = [0, 1, 2]
    base = score(b, path)
    duck = _loadout([_state("duck", _targetNumber=3)], extras={"target_number": "3"})
    assert score(b, path, duck) == base + var("duck")
    miss = _loadout([_state("duck", _targetNumber=4)], extras={"target_number": "4"})
    assert score(b, path, miss) == base


def test_chicken_foot_triggers_on_two_tile_words() -> None:
    # v5.17: tiles.Count >= 2 (was >= 3).
    b = _board(["xax", "xxx", "xxx"])
    _put(b, 0, 0, "Domino", _domino(1, 2), 3)
    base = score(b, [0, 1])
    assert score(b, [0, 1], _loadout(["chicken_foot"])) == _word_mult(base, var("chicken_foot"))


def test_naughty_list_counts_itself_when_scattered() -> None:
    # v5.17 dropped the `ScatteredItem != this` exclusion: a scattered Naughty List
    # (PeopleCount 1) on the path counts itself -> x125%.
    b = _board(["xzqjx", "xxxxx", "xxxxx"])
    _put(b, 0, 0, "ScatteredItem", "", 0, item={"class": "NaughtyList", "levels": []})
    _put(b, 2, 2, "Dice", DIE[3], 3)
    plain = _board(["xzqjx", "xxxxx", "xxxxx"])
    _put(plain, 0, 0, "ScatteredItem", "", 0, item={"class": "Bagel", "levels": []})
    _put(plain, 2, 2, "Dice", DIE[3], 3)
    base = score(plain, [0, 1, 2, 3])
    assert base >= 8
    assert score(b, [0, 1, 2, 3]) == _word_mult(base, 125)


def test_full_moon_links_lowercase_l_to_uppercase_l() -> None:
    # v5.17: letter tiles also match on Letter, so a lowercase l (font-tagged string
    # representation) now teleports to / from a regular L.
    b = _board(["lzz", "zzz", "zzl"])
    _put(b, 2, 2, "Letter", "l", 1, flags=["lowercase"])
    _put(b, 1, 1, "Dice", DIE[3], 3)
    s = _search(b, ["ll"], _loadout(["full_moon"]))
    from cursed_words_solver.engine.dlc_search import DlcSearch, Sel

    ds = DlcSearch(s)
    assert 8 in {m.idx for m in ds.moves([0], [Sel(0)])}


def test_domino_cannot_exit_diagonally_into_a_wire() -> None:
    from cursed_words_solver.engine.dlc_search import DlcSearch, Sel

    b = _board(["zzz", "zzz", "zzz"])
    _put(b, 0, 0, "Domino", _domino(0, 1), 1)  # blank half: links into anything
    _put(b, 1, 1, "Wire", "╬", 1)  # diagonal from the domino
    _put(b, 0, 1, "Wire", "╬", 1)  # right of the domino
    s = _search(b, ["zz"])
    ds = DlcSearch(s)
    moves = {m.idx: m for m in ds.moves([0], [Sel(0)])}
    assert 4 not in moves
    assert 1 in moves and moves[1].direction != (0, 0)
