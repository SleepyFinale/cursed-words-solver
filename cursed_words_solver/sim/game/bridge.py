"""Simulator state → melmod ``game_state/1`` → solver ``Board`` / ``Loadout``.

The engine replays real captures exactly from ``game_state``, so the simulator
speaks the same format: score and search go through ``game_state.board_from_game_state``
/ ``loadout_from_game_state`` with no simulator-specific paths in the engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cursed_words_solver.game_state import board_from_game_state, loadout_from_game_state
from cursed_words_solver.sim.game import core as C
from cursed_words_solver.sim.game.core import Tile, ValueCtx, to_game_state_tile

if TYPE_CHECKING:  # pragma: no cover
    from cursed_words_solver.models import Board, Loadout
    from cursed_words_solver.sim.game.encounter import Encounter
    from cursed_words_solver.sim.game.player import HistoricWord, Player

_ASCENSION_NAMES = (
    "None", "CursedBosses", "UnkindShops", "LowerTileScores", "LockedStampSlots",
    "HarderGridGeneration", "LockedStickerSlots", "OneFewerGrid", "HarderBosses",
)


def _item_rows(items: list, player: "Player") -> list[dict[str, Any] | None]:
    out: list[dict[str, Any] | None] = []
    for slot, it in enumerate(items):
        if it is None:
            out.append(None)
            continue
        row = it.to_state()
        row["slot"] = slot
        out.append(row)
    return out


def _tile_row(t: Tile | None, player: "Player", ctx: ValueCtx | None) -> dict[str, Any] | None:
    return to_game_state_tile(t, player, ctx=ctx) if t is not None else None


def _historic_row(w: "HistoricWord", player: "Player", ctx: ValueCtx) -> dict[str, Any]:
    tiles = []
    for i, t in enumerate(w.tiles):
        row = to_game_state_tile(t, player, ctx=ctx)
        if i < len(w.values):
            row["value"] = w.values[i]
        tiles.append(row)
    return {
        "words": list(w.words),
        "skipped": w.skipped,
        "score": w.score,
        "remainder": w.remainder,
        "round": w.submitted_round,
        "dims": list(w.dims),
        "tiles": tiles,
        "methods": list(w.methods),
        "wobbly": list(w.wobbly),
        # SubmittedWords: the uppercase words (``HistoricWord.Words``) and the lowercase ones.
        "upper_words": list(w.words),
        "lower_words": list(getattr(w, "lower_words", None) or ()),
    }


def player_state(player: "Player", ctx: ValueCtx | None = None) -> dict[str, Any]:
    ctx = ctx or ValueCtx(player)
    return {
        "money": player.money,
        "colour_cash": [C.GAME_TYPE_NAMES.get(c, c) for c in getattr(player, "colour_cash", ())],
        "character": player.character,
        "stickers": _item_rows(player.stickers, player),
        "stamps": _item_rows(player.stamps, player),
        "pin": player.pin.to_state() if player.pin is not None else None,
        "consumables": [_tile_row(t, player, ctx) for t in player.consumables],
        "accumulator_words": player.accumulator_words(),
        "accumulator_pairs": [],
    }


def run_state(player: "Player") -> dict[str, Any]:
    """``run`` block. The archetypes, the forever-tile bag and the piggy bank are the simulator's
    additions (the mod does not export them)."""
    run = player.run
    bag = getattr(run, "custom_bag_tiles", None) or ()
    ctx = ValueCtx(player) if bag else None
    out: dict[str, Any] = {
        "stage": run.stage,
        "node_type": run.node.name.title().replace("_", ""),
        "ascension": _ASCENSION_NAMES[min(run.ascension, 8)],
        "cactus_growth_level": run.cactus_growth_level,
        "cursed_bosses_defeated": list(run.cursed_bosses_defeated),
        "available_colours": [C.GAME_TYPE_NAMES.get(c, c) for c in run.available_colours],
        "embargoed_items": sorted(run.embargoed),
        "excluded_archetypes": [str(a) for a in getattr(run, "excluded_archetypes", None) or ()],
        "custom_bag_tiles": [to_game_state_tile(t, player, ctx=ctx) for t in bag],
        "piggy_bank": int(getattr(run, "piggy_bank", getattr(player, "piggy_bank", 0)) or 0),
        "has_faced_uncursed_boss": bool(player.has_faced_uncursed_boss),
    }
    quests = getattr(run, "active_challenges", None)
    if quests is None:
        quests = [run.challenge] if run.challenge is not None else []
    if quests:
        out["challenges"] = [_challenge_row(q) for q in quests]
        out["challenge"] = out["challenges"][0]
    return out


def _challenge_row(quest) -> dict[str, Any]:
    fields = dict(getattr(quest, "fields", None) or {})
    if quest.game_class == "MunchTime":
        fields["PathThroughGrid"] = [list(c) for c in quest.path]
        fields["MunchedCoordinates"] = [list(c) for c in quest.munched]
    elif quest.game_class == "DLCMegUnlock":
        fields["CurrentPurchasePrice"] = int(getattr(quest, "purchase_price", 0))
    return {"class": quest.game_class, "fields": fields}


def _boss_row(boss) -> dict[str, Any]:
    """``BossModifier.to_state`` plus the state the importer restores."""
    row = boss.to_state()
    fields = row.setdefault("fields", {})
    if boss.fields.get("DestroyedCoordinates"):
        fields["DestroyedCoordinates"] = [list(c) for c in boss.fields["DestroyedCoordinates"]]
    if boss.fields.get("TileTypeToScatter"):
        tt = boss.fields["TileTypeToScatter"]
        fields["TileTypeToScatter"] = C.GAME_TYPE_NAMES.get(tt, tt)
    return row


def game_state(enc: "Encounter") -> dict[str, Any]:
    player = enc.player
    grid = enc.grid
    ctx = ValueCtx(player)
    gs: dict[str, Any] = {
        "schema": "game_state/1",
        "captured_at": "",
        "trigger": "sim",
        "grid": {
            "width": grid.width,
            "height": grid.height,
            "grid_number": grid.grid_number,
            "tiles": [to_game_state_tile(t, player, ctx=ctx) for t in grid.tiles],
        },
        "encounter": {
            "grids_generated": enc.grids_generated,
            "total_target": enc.total_target,
            "remaining_target": enc.remaining_target,
            "remaining_grids": enc.remaining_grids,
            "total_grids": enc.total_grids,
            "rerolls": enc.rerolls,
            "bosses": [_boss_row(b) for b in enc.bosses],
            "previous_words": [_historic_row(w, player, ctx) for w in enc.previous_words],
        },
        "player": player_state(player, ctx),
        "run": run_state(player),
    }
    return gs


def board_and_loadout(enc: "Encounter") -> tuple["Board", "Loadout"]:
    gs = game_state(enc)
    board = board_from_game_state(gs)
    loadout = loadout_from_game_state(gs)
    assert board is not None
    return board, loadout


def storage_size(enc: "Encounter") -> int:
    return 6 if max(enc.grid.width, enc.grid.height) > 5 else 5


def coords_to_index(enc: "Encounter", x: int, y: int) -> int:
    s = storage_size(enc)
    return (s - 1 - y) * s + x


def index_to_coords(enc: "Encounter", idx: int) -> tuple[int, int]:
    s = storage_size(enc)
    row, col = divmod(int(idx), s)
    return col, s - 1 - row
