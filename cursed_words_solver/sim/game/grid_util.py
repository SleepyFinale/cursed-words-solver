"""``GridUtilitySingleton`` helpers used by start-of-grid effects, plus the generation context.

``GenCtx`` stands in for the ``vizSteps`` list: the last viz step's
``PlayerConsumableTiles`` (the rack items build on), money / reroll changes and the
item a boss steals. ``EncounterController.ShowGridGenerationViz`` applies them to
the player once generation finishes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, NamedTuple

from cursed_words_solver.sim.game import glyphs
from cursed_words_solver.sim.game.core import (
    BLUE,
    G_BRACKET,
    G_DICE,
    G_DOMINO,
    G_FRACTION,
    G_ITEM,
    G_LETTER,
    G_NONE,
    G_NUMBER,
    NORMAL,
    PURPLE,
    RED,
    SUIT_NONE,
    WHITE,
    GridData,
    Rng,
    Tile,
    adjacent_tiles,
    is_edge,
)

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.items import Item
    from cursed_words_solver.sim.game.player import HistoricWord, Player


@dataclass
class GenCtx:
    player: "Player"
    rng: Rng
    grid: GridData
    grid_number: int  # CurrentGridsGenerated() at generation time
    number_of_grids: int  # _totalGridsPerRound
    previous_words: list["HistoricWord"]
    is_reroll: bool = False
    rack: list[Tile | None] = field(default_factory=lambda: [None] * 10)
    money_changes: list[int] = field(default_factory=list)  # one entry per grid step
    rerolls_change: int = 0
    items_to_remove: list["Item"] = field(default_factory=list)
    earnings: dict[str, int] = field(default_factory=dict)
    # Vocabulary.GetRandomWord(length) (Sandy Saguaro boss, Michael's Book).
    word_source: Callable[[int], str | None] | None = None

    @property
    def money_change(self) -> int:
        return sum(self.money_changes)

    def add_money(self, change: int) -> None:
        if change:
            self.money_changes.append(change)

    # -- rack (ConsumableTileUtility on the viz-step copy) -----------------------

    def add_to_rack(self, tile: Tile) -> None:
        self.rack = add_tile_to_array(self.player, tile, self.rack)

    def last_word(self) -> "HistoricWord | None":
        return self.previous_words[-1] if self.previous_words else None


def rack_count(rack: list[Tile | None]) -> int:
    return sum(1 for t in rack if t is not None)


def add_tile_to_array(player: "Player", tile: Tile, rack: list[Tile | None]) -> list[Tile | None]:
    """``ConsumableTileUtility.AddTileToArray`` (Brick, Luffing Jib Crane, Erupting Volcano)."""
    arr = list(rack)
    tile.was_consumable = True
    full = (not player.unpacked_of("Stadium") and rack_count(arr) >= 5) or rack_count(arr) >= 10
    if full:
        for brick in player.unpacked_of("Brick"):
            for t in arr:
                if t is not None and not t.sandy_boss_tile:
                    t.change_value_modifier(brick.var(0))
        return arr
    for crane in player.unpacked_of("LuffingJibCrane"):
        if not tile.already_on_rack and not tile.sandy_boss_tile:
            tile.change_value_modifier(crane.var(0))
    for volcano in player.unpacked_of("EruptingVolcano"):
        if not tile.sandy_boss_tile and volcano.relevant_colours:
            tile.tile_type = volcano.relevant_colours[0]
    for i, t in enumerate(arr):
        if t is None:
            arr[i] = tile
            break
    tile.already_on_rack = True
    return arr


def remove_tile_from_array(player: "Player", tile: Tile, applied_to_grid: bool, rack: list[Tile | None]) -> list[Tile | None]:
    """``ConsumableTileUtility.RemoveTileFromArray``."""
    arr = list(rack)
    if applied_to_grid:
        player.run.stats_consumables_used += 1
        for ninja in player.unpacked_of("TileNinja"):
            ninja.fields["ConsumableTilesUsed"] = int(ninja.fields.get("ConsumableTilesUsed", 0)) + 1
        if tile.safe_from_destruction:
            return arr
    for i, t in enumerate(rack):
        if t is tile:
            arr[i] = None
            break
    return arr


# ---------------------------------------------------------------------------- scatter


def tile_for_item_scatter(
    g: GenCtx,
    tile_type: str,
    glyph: str,
    whitelist: list[Tile] | None = None,
    suited: bool = False,
    open_bracket: bool = False,
) -> Tile | None:
    """``GridUtilitySingleton.GetTileForItemScatter``.

    Saxophone prefers colourless tiles next to its colour, Magnet letters next to numbers,
    Hamburger letters next to a bracket facing the same way as the one being placed
    (``open_bracket``)."""
    grid, player, rng = g.grid, g.player, g.rng
    if whitelist is not None and len(whitelist) < 1:
        return None
    pool = grid.available() if whitelist is None else list(whitelist)
    if player.run.challenge_is("UpAndUp") and glyph != G_NONE:
        cx, cy = grid.width // 2, grid.height // 2
        pool = [t for t in pool if (t.x, t.y) != (cx, cy)]
    if not pool:
        return None

    sax_colours: list[str] = []
    for sax in player.unpacked_of("Saxophone"):
        sax_colours.extend(sax.relevant_colours)
    flag = tile_type in sax_colours or (RED in sax_colours and tile_type == PURPLE) or (BLUE in sax_colours and tile_type == PURPLE)
    relevant = BLUE
    if flag:
        if tile_type in sax_colours:
            relevant = tile_type
        elif BLUE in sax_colours:
            relevant = BLUE
        else:
            relevant = RED
    adj_blue: list[Tile] = []
    if flag:
        for t in grid.available():
            if t.is_type(relevant):
                adj_blue.extend(a for a in adjacent_tiles(grid, t.x, t.y, player) if a.is_type(NORMAL))
    # Magnet (numbers) and Hamburger (brackets) never apply to the same glyph.
    magnets: list[Tile] = []
    if glyph in (G_NUMBER, G_FRACTION):
        flag2 = bool(player.unpacked_of("Magnet"))
        if flag2:
            magnets = [t for t in grid.available() if t.get_glyph() in (G_NUMBER, G_FRACTION)]
    else:
        flag2 = glyph == G_BRACKET and bool(player.unpacked_of("Hamburger"))
        if flag2:
            magnets = [t for t in grid.available()
                       if t.get_glyph() == G_BRACKET and glyphs.is_close_bracket(t.letter) != open_bracket]
    adj_num: list[Tile] = []
    for t in magnets:
        adj_num.extend(a for a in adjacent_tiles(grid, t.x, t.y, player) if a.get_glyph() == G_LETTER)
    blue_ids = {id(t) for t in adj_blue}
    num_ids = {id(t) for t in adj_num}

    def pick(cands: list[Tile]) -> Tile:
        return cands[rng.range(0, len(cands))]

    def tiered(base: list[Tile], use_blue: bool, use_num: bool) -> Tile | None:
        if use_blue and use_num:
            both = [t for t in base if id(t) in blue_ids and id(t) in num_ids]
            if both:
                return pick(both)
        if use_num:
            nn = [t for t in base if id(t) in num_ids]
            if nn:
                return pick(nn)
        if use_blue:
            bb = [t for t in base if id(t) in blue_ids]
            if bb:
                return pick(bb)
        if base:
            return pick(base)
        return None

    if tile_type != NORMAL and glyph != G_NONE and suited:
        base = [t for t in pool if t.get_glyph() == G_LETTER and t.is_type(NORMAL) and t.suit == SUIT_NONE]
        hit = tiered(base, flag, flag2)
        if hit is not None:
            return hit
    if tile_type != NORMAL and glyph != G_NONE:
        base = [t for t in pool if t.get_glyph() == G_LETTER and t.is_type(NORMAL) and not t.is_lowercase_letter()]
        hit = tiered(base, flag, flag2)
        if hit is not None:
            return hit
    if glyph != G_NONE and suited:
        base = [t for t in pool if t.get_glyph() == G_LETTER and t.suit == SUIT_NONE and not t.is_lowercase_letter()]
        hit = tiered(base, False, flag2)
        if hit is not None:
            return hit
    if tile_type != NORMAL and suited:
        base = [t for t in pool if t.is_type(NORMAL) and t.suit == SUIT_NONE]
        hit = tiered(base, flag, False)
        if hit is not None:
            return hit
    if glyph != G_NONE:
        base = [t for t in pool if t.get_glyph() == G_LETTER and not t.is_lowercase_letter()]
        hit = tiered(base, False, flag2)
        if hit is not None:
            return hit
    if tile_type != NORMAL:
        base = [t for t in pool if t.is_type(NORMAL)]
        hit = tiered(base, flag, False)
        if hit is not None:
            return hit
    if suited:
        base = [t for t in pool if t.suit == SUIT_NONE]
        if base:
            return pick(base)
    if tile_type != NORMAL and glyph == G_NONE:
        base = [t for t in pool if t.tile_type != tile_type]
        hit = tiered(base, flag, False)
        if hit is not None:
            return hit
    return pick(pool)


def tile_for_boss_scatter(g: GenCtx, blacklist: list[Tile]) -> Tile | None:
    """``GetTileForBossScatter``."""
    grid = g.grid
    unusable = {id(t) for t in blacklist}
    if g.player.run.challenge_is("UpAndUp"):
        mid = grid.at(grid.width // 2, grid.height // 2)
        if mid is not None:
            unusable.add(id(mid))
    pool = [t for t in grid.available() if id(t) not in unusable]
    if not pool:
        return None
    return pool[g.rng.range(0, len(pool))]


def contains_2x2(grid: GridData, tiles: list[Tile]) -> bool:
    coords = {(t.x, t.y) for t in tiles}
    for i in range(grid.width - 1):
        for j in range(grid.height - 1):
            if {(i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)} <= coords:
                return True
    return False


def knight_targets(grid: GridData, tile: Tile, player: "Player") -> list[Tile]:
    """Tiles a knight on ``tile`` can move to (``GetValidNextTiles`` for a lone knight)."""
    wrap = bool(player.unpacked_of("HungrySnake"))
    out: list[Tile] = []
    for dx, dy in ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2)):
        x, y = tile.x + dx, tile.y + dy
        if wrap:
            x %= grid.width
        t = grid.available_at(x, y) if grid.valid(x, y) else None
        if t is not None and t is not tile:
            out.append(t)
    return out


_KNIGHT_OFFSETS = ((1, 2), (-1, 2), (1, -2), (-1, -2), (2, 1), (-2, 1), (2, -1), (-2, -1))


def knight_tiles(grid: GridData, x: int, y: int, wrap: bool = False) -> list[Tile]:
    """``GetTilesAtKnightMoves`` (``wrap``: Hungry Snake's left / right edges)."""
    out: list[Tile] = []
    for dx, dy in _KNIGHT_OFFSETS:
        nx = (x + dx) % grid.width if wrap else x + dx
        t = grid.available_at(nx, y + dy) if grid.valid(nx, y + dy) else None
        if t is not None:
            out.append(t)
    return out


def edge_tiles(grid: GridData) -> list[Tile]:
    """``GetEdgeTiles``."""
    return [t for t in grid.available() if is_edge(t, grid)]


def centre_tile(grid: GridData) -> Tile | None:
    """``GetCentreTile`` (None when a side is even or the tile is gone)."""
    if grid.width % 2 == 0 or grid.height % 2 == 0:
        return None
    return grid.available_at(grid.width // 2, grid.height // 2)


# ---------------------------------------------------------------------------- domino moves

_LUCKY_DICE_FACES = {1: (1, 2, 3), 2: (1, 2, 4), 3: (1, 2, 3), 4: (1, 4, 5), 5: (1, 4, 5), 6: (4, 5, 6)}


def domino_link_values(tile: Tile, player: "Player") -> set[int]:
    """``Tile.GetDominoLinkValues``: the numbers a domino half may match on this tile."""
    out = {tile.get_value(player)}
    g = tile.get_glyph()
    if g == G_NUMBER:
        out.add(tile.number)
    elif g == G_FRACTION:
        out.update(tile.fraction or ())
    elif g == G_DICE:
        out.add(glyphs.dice_pips(tile.letter))
    elif g == G_ITEM and tile.item is not None:
        if len(tile.item.components) == 1 and tile.item.level(0) > 1:
            out.add(tile.item.level(0))
        if tile.item.game_class == "LuckyDice":
            out.update(_LUCKY_DICE_FACES.get(int(tile.item.fields.get("_diceNumber", 1)), ()))
    return out


class DominoEntry(NamedTuple):
    """``DominoEntryData``: which entry of the previous domino this one continues (0 = a
    chain start), whether it is turned, whether the chain's first domino is turned too."""

    previous_path: int
    flipped: bool
    terminus_flipped: bool = False


class DominoMove(NamedTuple):
    """The domino part of a ``TileSelection``."""

    tile: Tile
    path1: DominoEntry | None = None
    path2: DominoEntry | None = None
    terminus_flipped: bool = False  # IsPriorDominoTerminusFlipped


def valid_domino_entries(current: Tile, candidates: list[Tile], player: "Player") -> list[DominoMove]:
    """``FilterInvalidDominoEntries``: moves from a non-domino tile. A domino needs a half that
    is blank or matches ``current`` (a white tile accepts any)."""
    if current.tile_type == WHITE:
        return [DominoMove(t) for t in candidates]
    link = domino_link_values(current, player)
    out: list[DominoMove] = []
    for t in candidates:
        if t.get_glyph() != G_DOMINO:
            out.append(DominoMove(t))
            continue
        a, b = glyphs.domino_values(t.letter)
        p1 = DominoEntry(0, False) if a in link or a == 0 else None
        p2 = DominoEntry(0, True) if a != b and (b in link or b == 0) else None
        if p1 is not None or p2 is not None:
            out.append(DominoMove(t, p1, p2))
    return out


def valid_domino_exits(last: DominoMove, candidates: list[Tile], used: list[Tile], player: "Player") -> list[DominoMove]:
    """``GetValidDominoExits``: where a word standing on the domino ``last`` can go among
    ``candidates`` (the caller drops wires that are not connected). ``last`` carries how the
    domino was entered, which decides the half it exposes."""
    v = glyphs.domino_values(last.tile.letter)
    value = last.tile.get_value(player)
    entered = [(k, e) for k, e in ((1, last.path1), (2, last.path2)) if e is not None]
    exposed = [(k, v[0] if e.flipped else v[1]) for k, e in entered]
    used_ids = {id(t) for t in used}
    out: list[DominoMove] = []
    for t in candidates:
        if id(t) in used_ids:
            continue
        if t.get_glyph() != G_DOMINO:
            link = domino_link_values(t, player)
            if not entered:
                if 0 in v:
                    out.append(DominoMove(t, terminus_flipped=v[1] != 0))
                elif v[1] in link:
                    out.append(DominoMove(t))
                elif v[0] in link:
                    out.append(DominoMove(t, terminus_flipped=True))
            elif any(n == 0 or n in link for _, n in exposed):
                out.append(DominoMove(t))
            continue
        w = glyphs.domino_values(t.letter)
        paths: list[DominoEntry | None] = [None, None]
        if not entered:
            # ``last`` starts the chain, so either of its halves may be the open one.
            for side in (0, 1):
                if side == 1 and w[0] == w[1]:
                    continue
                flipped = side == 1
                if 0 in v:
                    paths[side] = DominoEntry(0, flipped, v[1] != 0)
                elif w[side] in v:
                    paths[side] = DominoEntry(0, flipped, v[1] != w[side])
                elif value == w[side] and t.get_value(player) in v:
                    paths[side] = DominoEntry(0, flipped, v[1] != t.get_value(player))
        else:
            blank = False
            for k, n in exposed:
                if n == 0:
                    paths = [DominoEntry(k, False), DominoEntry(k, True)]
                    blank = True
                    break
                # The first entry takes one half only; the second may fill the other.
                if paths[0] is None and n == w[0]:
                    paths[0] = DominoEntry(k, False)
                elif paths[1] is None and n == w[1]:
                    paths[1] = DominoEntry(k, True)
            if not blank:
                side = 0 if paths[0] is None and value == w[0] else 1 if paths[1] is None and value == w[1] else None
                # Base scores match each other: only the first entry that exists is tried.
                if side is not None and exposed[0][1] == t.get_value(player):
                    paths[side] = DominoEntry(exposed[0][0], side == 1)
        if 0 in w:
            turned = w[0] != 0
            if paths[0] is None and paths[1] is None:
                paths[0] = DominoEntry(0, turned)
            elif paths[0] is None:
                if (w[1] if paths[1].flipped else w[0]) != 0:
                    paths[0] = DominoEntry(0, turned)
            elif paths[1] is None and (w[1] if paths[0].flipped else w[0]) != 0:
                paths[1] = DominoEntry(0, turned)
        if paths[0] is not None or paths[1] is not None:
            out.append(DominoMove(t, paths[0], paths[1]))
    return out


# ---------------------------------------------------------------------------- shuffle


def shuffle(rng: Rng, items: list) -> list:
    """``Player.Shuffle``: each element dropped into a random null slot.

    Null elements still roll but leave their slot null (free), like the game.
    """
    arr: list = [None] * len(items)
    for it in items:
        free = [i for i, v in enumerate(arr) if v is None]
        arr[free[rng.range(0, len(free))]] = it
    return arr
