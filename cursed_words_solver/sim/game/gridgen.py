"""``GridUtilitySingleton.GenerateGrid`` port.

basic grid → item start-of-grid effects → challenge adjustments → boss adjustments
(reversed with an odd number of Hourglasses), then any non-available colour that
appeared is added to ``RunProgress.AvailableColours``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.core import GridData, Rng, Tile, adjacent_tiles, is_edge
from cursed_words_solver.sim.game.grid_util import GenCtx, knight_tiles, shuffle, tile_for_boss_scatter

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.sim.game.items import Item
    from cursed_words_solver.sim.game.player import BossModifier, HistoricWord, Player


CUSTOM_BAG_BASE_DENOMINATOR = 60  # GameStatics.CustomBagTileBaseDenominatorChance


def active_challenge(run, name: str):
    """``RunProgress.GetActiveChallengeOfType`` (the quest object, for its state)."""
    quests = getattr(run, "active_challenges", None)
    if quests is None:
        quests = [run.challenge] if run.challenge is not None else []
    return next((c for c in quests if c.game_class == name), None)


def custom_bag_slots(g: GenCtx, n: int) -> list[Tile | None]:
    """Copies of forever tiles from the run's bag, one entry per grid slot (None = a letter).

    Slot by slot, a random bag tile comes out with chance ``k / (60 + k)``, ``k`` the tiles
    left in the bag (counted twice with Antique Clock); then the slots are shuffled. With an
    empty bag the game still rolls the shuffle."""
    rng = g.rng
    bag = list(getattr(g.player.run, "custom_bag_tiles", None) or ())
    slots: list[Tile | None] = []
    if bag:
        weight = 2 if g.player.unpacked_of("AntiqueClock") else 1
        while len(slots) < n and bag:
            k = len(bag) * weight
            if rng.range_f(0.0, 1.0) < k / (CUSTOM_BAG_BASE_DENOMINATOR + k):
                slots.append(bag.pop(rng.range(0, len(bag))).get_copy(False))
            else:
                slots.append(None)
    slots += [None] * (n - len(slots))
    return shuffle(rng, slots)


def generate_basic_grid(
    g: GenCtx,
    width: int,
    height: int,
    bosses: list["BossModifier"],
    static_tiles: list[Tile] | None = None,
) -> GridData:
    """``GenerateBasicGridData``."""
    player, rng = g.player, g.rng
    run = player.run
    grid = GridData(width=width, height=height, grid_number=g.grid_number)
    harder = run.asc(5)
    sudoku, void = run.challenge_is("Sudoku"), run.challenge_is("CallOfTheVoid")
    nums = list(range(1, (2 * width + 2 * height - 4 if void else width * height) + 1))
    statics: dict[tuple[int, int], Tile] = {}
    for t in static_tiles or ():
        statics.setdefault((t.x, t.y), t)
    bag = custom_bag_slots(g, width * height)
    for j in range(width * height):
        x, y = j % width, j // width
        if (x, y) in statics:
            grid.tiles.append(statics[(x, y)])
            continue
        t = bag[j]
        if t is not None:
            t.x, t.y = x, y
            grid.tiles.append(t)
            continue
        t = Tile(x=x, y=y)
        grid.tiles.append(t)
        if run.challenge_is("RedLetterDay"):
            t.set_letter(C.random_consonant_weighted(rng))
        elif run.challenge_is("RedPepperDay"):
            t.set_letter(C.random_vowel_weighted(rng))
        elif run.challenge_is("EmptyGrid"):
            t.set_empty(True)
        elif sudoku and (not void or is_edge(t, grid)):
            t.set_number(nums.pop(rng.range(0, len(nums))))
        elif run.challenge_is("CursedClubhouseChallenge"):
            C.randomly_curse_tile(t, rng, player, True)
        else:
            t.set_letter(C.random_letter_weighted(rng, harder))
    C.sync_type_aliases(player, grid.tiles)
    C.sync_type_aliases(player, player.consumables)
    if void:
        for t in grid.tiles:
            if not is_edge(t, grid):
                t.in_void = True
                t.gone = True
    for eel in player.unpacked_of("BoonOfTheMorayEel"):
        _remove_coordinates(grid, eel.fields.get("EatenCoordinates") or ())
    munch = active_challenge(run, "MunchTime")
    if munch is not None:
        if not munch.munched:
            munch.path = generate_path_through_grid(grid, rng, player, run.challenge_is("SicilianDefense"), void)
        _remove_coordinates(grid, munch.munched)
    if run.challenge_is("SupplyAndDemand") and run.stats.words_submitted:
        last = run.stats.words_submitted[-1].tiles
        reps = {lt.srep() for lt in last}
        for t in grid.tiles:
            t.crossed_out = t.srep() in reps
    for boss in bosses:
        if boss.game_class == "DestroyGrid":
            _remove_coordinates(grid, boss.fields["DestroyedCoordinates"])
    from_bag = sum(1 for t in grid.available() if t.custom_bag)
    if from_bag:
        for bell in player.unpacked_of("TollingBell"):  # IncrementBonus per forever tile
            bell.fields["WordScoreBonus"] = int(bell.fields.get("WordScoreBonus") or 0) + from_bag * bell.var(0)
    g.grid = grid
    g.rack = list(player.consumables)
    return grid


def _remove_coordinates(grid: GridData, coords) -> None:
    """Tiles lost on an earlier grid of the encounter / run: destroyed and gone from the start."""
    for x, y in coords:
        t = grid.at(x, y)
        if t is not None:
            t.destroyed = True
            t.gone = True


def _has_cactus_seedling(player: "Player") -> bool:
    return any(i.relevant_colours and i.relevant_colours[0] == C.CACTUS for i in player.unpacked_of("SaguaroSeedling"))


def cactus_check(g: GenCtx, seedling: bool) -> None:
    """``MakeCactusCheck``: every cactus tile without a bonus raises the run's growth level
    (by 2 with a cactus Saguaro Seedling) and takes it as its value."""
    run = g.player.run
    for t in g.grid.available():
        if t.tile_type == C.CACTUS and not t.has_cactus_bonus:
            run.cactus_growth_level += 2 if seedling else 1
            t.cactus_bonus = run.cactus_growth_level
            t.has_cactus_bonus = True


def _face(t: Tile) -> tuple:
    """What Mammoth compares before and after an item (``GetSuitForDisplay`` hides jokers)."""
    return (t.tile_type, t.srep(), t.suit if t.is_suited_card() else "", t.is_lowercase_letter())


def apply_start_of_grid(g: GenCtx, item: "Item") -> None:
    """``GridUtilitySingleton.ApplyStartOfGridEffect``: the item's effect, then each Mammoth may
    turn a tile it changed into a forever tile."""
    mammoths = g.player.unpacked_of("Mammoth")
    if not mammoths:
        item.start_of_grid(g)
        return
    before = [_face(t) for t in g.grid.tiles]
    item.start_of_grid(g)
    for old, t in zip(before, g.grid.tiles):
        if t.forever or _face(t) == old:
            continue
        if any(g.rng.range(0, 100) < m.var(0) for m in mammoths):  # stops at the first success
            t.set_forever(True)


def _apply_items(g: GenCtx, items: list["Item"], final: bool, backwards: bool) -> None:
    """Item loop of ``MakeStartOfGridItemAdjustments`` (one of the two passes), with the cactus
    check after every single application."""
    player = g.player
    seedling = _has_cactus_seedling(player)

    def run(it: "Item", times: int = 1) -> None:
        for _ in range(times):
            if final:
                it.final_start_of_grid(g)
            else:
                apply_start_of_grid(g, it)
            cactus_check(g, seedling)

    def favourite_repeats(it: "Item") -> int:
        """Human Boy's favourite stamp."""
        if player.pin is None or not player.is_hb_favourite_stamp(it):
            return 0
        return max(0, player.pin.var(1) - 1)

    def overhand_repeats(it: "Item") -> int:
        if not player.is_overhand_target(it):
            return 0
        overhand = next((s for s in player.stickers_list() if s.game_class == "Overhand"), None)
        return overhand.var(0) if overhand is not None else 0

    for it in items:
        if it.game_class in ("RandomAccessMemory", "Frankenstein"):
            nested = [n for n in it.nested_items() if n is not None]
            if backwards and it.game_class == "RandomAccessMemory":
                nested.reverse()
            for n in nested:
                run(n)
        elif it.game_class == "IceCube":
            # The frozen sticker acts; the repeats the cube earns come before it.
            frozen = next((n for n in it.nested_items() if n is not None), None)
            if frozen is not None:
                run(frozen, overhand_repeats(it))
                run(frozen, favourite_repeats(it))
                run(frozen)
        else:
            run(it)
            run(it, favourite_repeats(it))
            run(it, overhand_repeats(it))


def item_adjustments(g: GenCtx, backwards: bool = False) -> None:
    """``MakeStartOfGridItemAdjustments``."""
    player = g.player
    items: list["Item"] = []
    last = g.last_word()
    if last is not None:
        items.extend(t.item for t in last.tiles if t.get_glyph() == C.G_ITEM and t.item is not None)
    items.extend(player.all_items())
    if backwards:
        items.reverse()
    _apply_items(g, items, False, backwards)
    finals = list(player.all_items())
    if backwards:
        finals.reverse()
    _apply_items(g, finals, True, backwards)


def challenge_adjustments(g: GenCtx) -> None:
    """``MakeStartOfGridChallengeAdjustments``."""
    run = g.player.run
    ch = active_challenge(run, "MunchTime")
    if ch is not None and not g.is_reroll:
        if ch.path:
            coord = ch.path.pop()
            ch.munched.append(coord)
            if len(ch.path) <= run.remaining_encounters():
                g.grid.has_lost_challenge = True
            t = g.grid.at(*coord)
            if t is not None:
                t.destroyed = True
    elif run.challenge_is("UpAndUp"):
        n = 15 - run.remaining_encounters()
        t = g.grid.at(g.grid.width // 2, g.grid.height // 2)
        if t is not None:
            t.set_empty(False)
            t.set_number(n)
            t.number_go_up_middle = True
    containment = active_challenge(run, "DLCHumanBoyUnlock")
    if containment is not None:  # Containment Protocol: one radioactive tile per floor
        for t in g.grid.tiles:
            t.required = False
        pool = g.grid.available()
        picked = [pool.pop(g.rng.range(0, len(pool))) for _ in range(min(run.stage, len(pool)))]
        for t in picked:
            t.required = True
        containment.required_tiles = picked


def boss_adjustments(g: GenCtx, bosses: list["BossModifier"], backwards: bool = False) -> None:
    """``MakeStartOfGridBossAdjustments``."""
    player, rng, grid = g.player, g.rng, g.grid
    order = list(bosses)
    if backwards:
        order.reverse()
    for boss in order:
        cls, mod = boss.game_class, boss.floor_mod
        if cls == "ExtraQs":
            for _ in range(mod):
                t = tile_for_boss_scatter(g, [x for x in grid.available() if x.srep() == "q"])
                if t is not None:
                    t.set_letter("q")
        elif cls == "ExtraVoids":
            tt = boss.fields.get("TileTypeToScatter", C.VOID)
            for _ in range(mod):
                t = tile_for_boss_scatter(g, [x for x in grid.available() if x.is_type(tt)])
                if t is not None:
                    t.tile_type = tt
        elif cls == "AddNumbers":
            used: list[Tile] = []
            for n in range(7, mod + 1):
                t = tile_for_boss_scatter(g, used)
                if t is not None:
                    t.set_number(n)
                    used.append(t)
        elif cls == "DiscolourTiles":
            for _ in range(mod):
                t = tile_for_boss_scatter(g, [x for x in grid.available() if x.tile_type == C.NORMAL])
                if t is not None:
                    t.tile_type = C.NORMAL
        elif cls == "DestroyGrid" and not g.is_reroll:
            coords = [(t.x, t.y) for t in grid.available() if not t.destroyed]
            n = mod - (1 if len(boss.fields["DestroyedCoordinates"]) > 3 else 0)
            for _ in range(n):
                if len(coords) > 1:
                    c = coords.pop(rng.range(0, len(coords)))
                    boss.fields["DestroyedCoordinates"].append(c)
                    t = grid.at(*c)
                    if t is not None:
                        t.destroyed = True
        elif cls == "SandySaguaroBoss":
            g.rack = sandy_consumables(boss, g)
        elif cls == "HumanBoyBoss" and g.grid_number == 1 and not g.is_reroll:
            steal = human_boy_item_to_steal(player)
            boss.fields["StolenItem"] = steal
            if steal is not None:
                g.items_to_remove.append(steal)
        elif cls == "PrismaticBeanBoss":
            types = [C.RED, C.BLUE, C.GREEN, C.GOLD, C.PURPLE, C.WHITE, C.VOID, C.SHINY, C.PINK, C.CACTUS, C.GLITCH]
            for t in grid.available():
                t.tile_type = types[rng.range(0, len(types))]
        cactus_check(g, _has_cactus_seedling(player))


def human_boy_item_to_steal(player: "Player") -> "Item | None":
    """``HumanBoyBoss.GetItemToSteal``: highest-level sticker (name tiebreak), else first stamp by name."""
    stickers = sorted(player.stickers_list(for_comparison=True), key=lambda i: (i.level(0), i.name))
    if stickers:
        return stickers[-1]
    stamps = sorted(player.stamps_list(for_comparison=True), key=lambda i: i.name)
    return stamps[0] if stamps else None


def sandy_consumables(boss: "BossModifier", g: GenCtx) -> list[Tile | None]:
    """``SandySaguaroBoss.GenerateConsumableTiles``: two cactus letters from a random 5-letter word."""
    word = g.word_source(5) if g.word_source is not None else None
    word = word or "cacti"
    rng = g.rng
    a = rng.range(0, len(word))
    b = (a + rng.range(1, len(word))) % len(word)
    tiles: list[Tile] = []
    for ch in (word[a], word[b]):
        t = Tile()
        t.tile_type = C.CACTUS
        t.set_letter(ch)
        t.selling_prevented = True
        t.sandy_boss_tile = True
        tiles.append(t)
    boss.fields["CurrentlyActiveConsumableTiles"] = tiles
    rack: list[Tile | None] = [None] * 10
    rack[0], rack[1] = tiles[0], tiles[1]
    return rack


def generate_path_through_grid(
    grid: GridData, rng: Rng, player: "Player", knight: bool = False, void: bool = False
) -> list[tuple[int, int]]:
    """``GeneratePathThroughGrid`` (Munch Time; by knight moves together with Knight Time, which
    wrap around in Call Of The Void)."""
    left = grid.available()
    path: list[Tile] = []
    for _ in range(len(left)):
        if not path:
            cands = left
        else:
            seen = {id(t) for t in path}
            cands = []
            for p in path:
                near = knight_tiles(grid, p.x, p.y, void) if knight else adjacent_tiles(grid, p.x, p.y, player)
                for t in near:
                    if id(t) not in seen:
                        seen.add(id(t))
                        cands.append(t)
            if not cands:  # unreachable tiles (the game would throw)
                break
        path.append(cands[rng.range(0, len(cands))])
    return [(t.x, t.y) for t in path]


def generate_grid(
    g: GenCtx,
    width: int,
    height: int,
    bosses: list["BossModifier"],
    static_tiles: list[Tile] | None = None,
) -> GridData:
    """``GridUtilitySingleton.GenerateGrid``."""
    player = g.player
    hourglass_odd = len(player.unpacked_of("Hourglass")) % 2 == 1
    generate_basic_grid(g, width, height, bosses, static_tiles)
    if hourglass_odd:
        boss_adjustments(g, bosses, backwards=True)
        challenge_adjustments(g)
        item_adjustments(g, backwards=True)
    else:
        item_adjustments(g)
        challenge_adjustments(g)
        boss_adjustments(g, bosses)
    avail = player.run.available_colours
    for t in g.grid.available():
        if t.tile_type not in (C.NORMAL, C.GLITCH) and t.tile_type not in avail:
            avail.append(t.tile_type)
    return g.grid
