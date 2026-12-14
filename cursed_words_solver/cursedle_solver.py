"""Cursedle (daily fairy trial) constraint solver — live board + guess feedback only."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Callable

from cursed_words_solver.dictionary import WordDictionary
from cursed_words_solver.fingerprints import (
    board_fingerprint,
    board_fingerprint_tiles_only_from_fp,
    fingerprints_from_run_state,
)
from cursed_words_solver.engine.board_paths import BoardPaths
from cursed_words_solver.models import Board, CurseType, Loadout
from cursed_words_solver.suggestion import SOLVER_VERSION, _next_f8_sequence
from cursed_words_solver.config import (
    FAIRY_CURATED_WORDLIST_PATH,
    LAST_SUGGESTION_PATH,
    fairy_curated_wordlist_available,
)
from cursed_words_solver.ui.board_geometry import path_from_melmod_indices, path_to_melmod_indices

from datetime import datetime, timezone

CURSEDLE_SOLUTION_MIN_LEN = 4
CURSEDLE_SOLUTION_MAX_LEN = 6
CURSEDLE_PROBE_MIN_LEN = 3
CURSEDLE_SOLUTION_COMMIT_THRESHOLD = 3
CURSEDLE_DICT_FILTER_MAX_CANDIDATES = 10_000
# Pattern resolution may have many fills; cap enumeration for scoring.
CURSEDLE_PATTERN_MATCH_LIMIT = 256

# Backward-compatible aliases for solution-length filtering.
CURSEDLE_MIN_LEN = CURSEDLE_SOLUTION_MIN_LEN
CURSEDLE_MAX_LEN = CURSEDLE_SOLUTION_MAX_LEN


def load_fairy_solution_dictionary(
    *,
    fallback: WordDictionary | None = None,
) -> tuple[WordDictionary, str | None]:
    """Load curated 4–6 letter fairy words for Cursedle *solution* validation.

    Returns ``(dictionary, warning_or_none)``. Probes should keep using the full
    game word list. The fairy file is re-read from disk when present (melmod
    refresh); nothing puzzle-specific is cached.
    """
    if fairy_curated_wordlist_available():
        return (
            WordDictionary(FAIRY_CURATED_WORDLIST_PATH),
            None,
        )
    if fallback is not None:
        return (
            fallback,
            "fairy_curated_words.txt missing — solution narrowing using full dictionary; "
            "rebuild melmod / start a run to export curated fairy words.",
        )
    return (
        WordDictionary(),
        "fairy_curated_words.txt missing — using default wordlist for solutions.",
    )
Feedback = str  # green | yellow | red | grey

_MAX_ENTROPY_CANDIDATES = 2000
_FULL_POOL_CANDIDATE_LIMIT = 5000
_MAX_PROBE_PATHS_COLLECTED = 800
_MAX_PROBE_WORDS = 400
_MAX_PROBE_PATHS_COLLECTED_RELAXED = 800
_MAX_PROBE_WORDS_RELAXED = 400
_MAX_TILE_OVERLAP_FRACTION = 0.5


@dataclass(frozen=True)
class CursedleGuess:
    path: list[int]
    feedback: list[Feedback]
    storage_coords: tuple[tuple[int, int], ...] = ()


@dataclass
class CursedleAdvice:
    word: str
    path: list[int]
    candidates: int
    guesses_used: int
    guesses_remaining: int
    reason: str
    warnings: list[str]


def cursedle_active(loadout: Loadout) -> bool:
    extras = loadout.extras if isinstance(loadout.extras, dict) else {}
    mode = str(extras.get("encounter_mode", "") or "").strip().lower()
    if mode == "cursedle":
        return True
    return str(extras.get("cursedle_active", "") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def parse_cursedle_guesses(extras: dict[str, Any]) -> list[CursedleGuess]:
    raw = extras.get("cursedle_guesses")
    rows: list[Any]
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            rows = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            rows = []
    else:
        rows = []

    out: list[CursedleGuess] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        path_raw = row.get("path")
        if not isinstance(path_raw, list):
            path_raw = []
        path = [int(x) for x in path_raw]
        feedback: list[Feedback] = []
        storage_coords: list[tuple[int, int]] = []
        tiles = row.get("tiles")
        if isinstance(tiles, list) and tiles:
            cols_guess = max(
                (int(t.get("col", 0)) + 1 for t in tiles if isinstance(t, dict)),
                default=6,
            )
            coords_ok = True
            for tile in tiles:
                if not isinstance(tile, dict):
                    feedback.append("grey")
                    continue
                fb = str(tile.get("feedback", "grey") or "grey").strip().lower()
                feedback.append(fb if fb else "grey")
                if not coords_ok:
                    continue
                try:
                    tile_row = int(tile.get("row"))
                    tile_col = int(tile.get("col"))
                except (TypeError, ValueError):
                    # Keep collecting feedback; only the storage coords are unusable.
                    storage_coords = []
                    coords_ok = False
                    continue
                # Legacy exports used Unity y (bottom=0) as row with melmod index.
                try:
                    tile_index = int(tile.get("index"))
                except (TypeError, ValueError):
                    tile_index = None
                unity_idx = tile_row * cols_guess + tile_col
                if (
                    tile_index is not None
                    and tile_index == unity_idx
                    and tile_row < cols_guess // 2
                ):
                    tile_row = cols_guess - 1 - tile_row
                storage_coords.append((tile_row, tile_col))
        elif len(path) > 0:
            feedback = ["grey"] * len(path)
        if path and len(feedback) == len(path):
            coords: tuple[tuple[int, int], ...] = ()
            if len(storage_coords) == len(path):
                coords = tuple(storage_coords)
            out.append(CursedleGuess(path=path, feedback=feedback, storage_coords=coords))
    return out


def cursedle_guess_fingerprint(extras: dict[str, Any]) -> str:
    """Stable suffix for loadout fingerprint when Cursedle is active."""
    guesses = parse_cursedle_guesses(extras)
    parts: list[str] = [str(len(guesses))]
    for guess in guesses:
        seg: list[str] = []
        for idx, fb in zip(guess.path, guess.feedback):
            seg.append(f"{idx}:{fb}")
        parts.append(",".join(seg))
    return "|".join(parts)


def _coord_at(board: Board, index: int) -> tuple[int, int]:
    return board.coords_at(index)


def _are_adjacent(board: Board, a: int, b: int) -> bool:
    ra, ca = _coord_at(board, a)
    rb, cb = _coord_at(board, b)
    if (ra, ca) == (rb, cb):
        return False
    return abs(ra - rb) <= 1 and abs(ca - cb) <= 1


def _expected_feedback(
    board: Board,
    solution_path: list[int],
    guess_path: list[int],
    guess_index: int,
    guess_tile: int,
) -> Feedback:
    sol_coords = [_coord_at(board, i) for i in solution_path]
    g_coord = _coord_at(board, guess_tile)
    if g_coord in sol_coords:
        pos = sol_coords.index(g_coord)
        return "green" if pos == guess_index else "yellow"
    if any(_are_adjacent(board, guess_tile, s) for s in solution_path):
        return "red"
    return "grey"


def solution_matches_guess(
    board: Board,
    solution_path: list[int],
    guess: CursedleGuess,
) -> bool:
    if len(guess.path) != len(guess.feedback):
        return False
    guess_path = _guess_storage_path(board, guess.path, guess)
    for i, (tile_idx, fb) in enumerate(zip(guess_path, guess.feedback)):
        expected = _expected_feedback(board, solution_path, guess_path, i, tile_idx)
        if expected != fb:
            return False
    return True


def solution_matches_all_guesses(
    board: Board,
    solution_path: list[int],
    guesses: list[CursedleGuess],
) -> bool:
    return all(solution_matches_guess(board, solution_path, g) for g in guesses)


def _paths(board: Board) -> BoardPaths:
    """Engine movement / word rules for the puzzle grid (PuzzleController uses the
    same ``GetValidNextTiles`` and ``Vocabulary`` as encounters)."""
    return BoardPaths.for_board(board)


def _trie(dictionary: WordDictionary):
    from cursed_words_solver.engine.solver import trie_for

    return trie_for(dictionary)


def _cursedle_path_movement_ok(board: Board, path: list[int]) -> bool:
    """Every step is a legal selection (scattered items on the path included)."""
    if len(path) < 2:
        return True
    return _paths(board).moves_ok(path)


def enumerate_candidate_paths(
    board: Board,
    *,
    min_len: int = CURSEDLE_SOLUTION_MIN_LEN,
    max_len: int = CURSEDLE_SOLUTION_MAX_LEN,
) -> list[list[int]]:
    return list(_paths(board).walk(min_len, max_len))


def filter_candidates(
    board: Board,
    guesses: list[CursedleGuess],
    *,
    min_len: int = CURSEDLE_SOLUTION_MIN_LEN,
    max_len: int = CURSEDLE_SOLUTION_MAX_LEN,
) -> list[list[int]]:
    candidates = enumerate_candidate_paths(board, min_len=min_len, max_len=max_len)
    if not guesses:
        return candidates
    return [
        path
        for path in candidates
        if solution_matches_all_guesses(board, path, guesses)
    ]


def _solution_letter_hints(board: Board, path: list[int]) -> dict[int, str]:
    """Letters the hidden solution must have under theme items on ``path``.

    ``FairyGridGeneration`` puts theme items (Hungry Snake, Card Shark, ...) on
    solution tiles and keeps the solution letter underneath. The game still
    treats the item as a wildcard for validity, but its letter pins the
    solution; items on filler tiles have no letter (emoji face).
    """
    hints: dict[int, str] = {}
    for i, idx in enumerate(path):
        tile = board.get_by_index(idx)
        if tile.curse != CurseType.ITEM:
            continue
        face = (tile.char or "").strip()
        if not face.isalpha():
            continue
        ch = (tile.letter or face).strip()
        if len(ch) == 1 and ch.isalpha():
            hints[i] = ch.lower()
    return hints


def _cursedle_word_from_path(board: Board, path: list[int]) -> str:
    """Face spelling of a path (``?`` for wildcards; theme items show their letter)."""
    spelled = _paths(board).spell(path).lower()
    hints = _solution_letter_hints(board, path)
    if not hints or len(spelled) != len(path):
        return spelled
    return "".join(hints.get(i, ch) for i, ch in enumerate(spelled))


def _pattern_dictionary_matches(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> list[str]:
    """Dictionary words the game accepts on ``path`` that fit the theme-item letters."""
    matches = _paths(board).words(path, _trie(dictionary), limit=CURSEDLE_PATTERN_MATCH_LIMIT)
    hints = _solution_letter_hints(board, path)
    if hints:
        matches = [
            w for w in matches
            if len(w) == len(path) and all(w[pos] == ch for pos, ch in hints.items())
        ]
    return matches


def _wildcard_tile_count(board: Board, path: list[int]) -> int:
    return _paths(board).wildcard_count(path)


def _path_dictionary_word(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> str | None:
    """The word ``path`` spells when it has no wildcard tiles (None otherwise)."""
    if not _cursedle_path_movement_ok(board, path) or _wildcard_tile_count(board, path):
        return None
    matches = _pattern_dictionary_matches(board, path, dictionary)
    return matches[0] if matches else None


def _path_solution_resolution(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> tuple[str, int, int] | None:
    """Resolve a solution path to ``(display_word, match_count, wildcard_count)``.

    ``match_count`` is how many dictionary words the game accepts on the path
    (1 is most specific). Used for ranking — not alphabetical word labels.
    """
    if not _cursedle_path_movement_ok(board, path):
        return None
    matches = _pattern_dictionary_matches(board, path, dictionary)
    if not matches:
        return None
    return matches[0], len(matches), _wildcard_tile_count(board, path)


def _path_dictionary_word_any_resolution(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> str | None:
    resolved = _path_solution_resolution(board, path, dictionary)
    return resolved[0] if resolved else None


def _is_valid_cursedle_solution_path(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> bool:
    if not (CURSEDLE_SOLUTION_MIN_LEN <= len(path) <= CURSEDLE_SOLUTION_MAX_LEN):
        return False
    return _path_solution_resolution(board, path, dictionary) is not None


def _narrow_candidates_to_dictionary(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
) -> list[list[int]]:
    """Drop paths that cannot spell a valid solution word."""
    return [
        path
        for path in candidates
        if _is_valid_cursedle_solution_path(board, path, dictionary)
    ]

def _guess_storage_path(
    board: Board,
    guess_path: list[int],
    guess: CursedleGuess | None = None,
) -> list[int]:
    path = list(guess_path)
    if guess is not None and guess.storage_coords:
        storage_from_tiles = [
            board.index_at(row, col) for row, col in guess.storage_coords
        ]
        if tuple(path) == tuple(storage_from_tiles):
            return storage_from_tiles
    return path_from_melmod_indices(board, path)


def _paths_share_prefix_walk(a: list[int], b: list[int]) -> bool:
    """True when one path is a strict prefix of the other (same tile order)."""
    if not a or not b:
        return False
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    if len(shorter) >= len(longer):
        return False
    return longer[: len(shorter)] == shorter


def _all_green_guesses(guesses: list[CursedleGuess]) -> list[CursedleGuess]:
    """Guesses where every tile received green feedback."""
    out: list[CursedleGuess] = []
    for guess in guesses:
        if not guess.feedback:
            continue
        if all(fb == "green" for fb in guess.feedback):
            out.append(guess)
    return out


def _leading_green_count(feedback: list[Feedback]) -> int:
    """Count consecutive greens from the start of a guess."""
    n = 0
    for fb in feedback:
        if fb != "green":
            break
        n += 1
    return n


def _all_green_prefix_paths(
    board: Board,
    guesses: list[CursedleGuess],
) -> list[list[int]]:
    """Storage paths that were all-green, or a leading-green prefix before a miss.

    Fully green guesses may still be the wrong length (game win requires exact
    path length). Leading greens then a red/yellow/grey mean that prefix is on
    the solution and longer extensions should be preferred.
    """
    out: list[list[int]] = []
    seen: set[tuple[int, ...]] = set()
    for guess in guesses:
        if not guess.feedback:
            continue
        storage = _guess_storage_path(board, guess.path, guess)
        if all(fb == "green" for fb in guess.feedback):
            key = tuple(storage)
            if key not in seen:
                seen.add(key)
                out.append(storage)
            continue
        n_green = _leading_green_count(guess.feedback)
        if n_green < CURSEDLE_SOLUTION_MIN_LEN:
            continue
        prefix = storage[:n_green]
        key = tuple(prefix)
        if key not in seen:
            seen.add(key)
            out.append(prefix)
    return out


def _paths_extending_prefix(
    board: Board,
    prefix: list[int],
    *,
    extra_steps: int = 2,
    min_len: int = CURSEDLE_SOLUTION_MIN_LEN,
    max_len: int = CURSEDLE_SOLUTION_MAX_LEN,
) -> list[list[int]]:
    """Walk extensions that continue a guessed prefix by ``extra_steps`` tiles."""
    if not prefix or extra_steps < 1:
        return []
    lo = max(min_len, len(prefix) + 1)
    hi = min(max_len, len(prefix) + extra_steps)
    if lo > hi:
        return []
    return list(_paths(board).walk(lo, hi, prefix=list(prefix)))


def _path_exactly_guessed(
    board: Board,
    path: list[int],
    *,
    guessed_paths: set[tuple[int, ...]],
    guessed_melmod_paths: set[tuple[int, ...]],
) -> bool:
    path_tuple = tuple(path)
    if path_tuple in guessed_paths:
        return True
    melmod_path = tuple(path_to_melmod_indices(board, path))
    return melmod_path in guessed_melmod_paths


def _filter_final_guess_candidates(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    *,
    excluded_words: set[str],
) -> list[list[int]]:
    """Drop exact repeats; keep strict extensions of failed all-green prefixes."""
    guessed_paths = _guessed_path_keys(board, guesses)
    guessed_melmod_paths = _guessed_melmod_path_keys(board, guesses)
    filtered: list[list[int]] = []
    for path in candidates:
        if _path_exactly_guessed(
            board,
            path,
            guessed_paths=guessed_paths,
            guessed_melmod_paths=guessed_melmod_paths,
        ):
            continue
        word = _path_dictionary_word_any_resolution(board, path, dictionary)
        if word and word.lower() in excluded_words:
            continue
        filtered.append(path)
    return filtered


def _prefer_extension_candidates(
    board: Board,
    candidates: list[list[int]],
    guesses: list[CursedleGuess],
) -> list[list[int]]:
    """Prefer solution paths strictly longer than a failed all-green prefix."""
    prefixes = _all_green_prefix_paths(board, guesses)
    if not prefixes:
        return candidates
    extensions = [
        path
        for path in candidates
        if any(_paths_share_prefix_walk(prefix, path) for prefix in prefixes)
    ]
    return extensions if extensions else candidates


def _should_block_same_length_commit(
    board: Board,
    candidates: list[list[int]],
    guesses: list[CursedleGuess],
) -> bool:
    """Block early commit when a failed all-green guess shares candidate length."""
    prefixes = _all_green_prefix_paths(board, guesses)
    if not prefixes:
        return False
    prefix_lengths = {len(prefix) for prefix in prefixes}
    return any(len(path) in prefix_lengths for path in candidates)


def _word_from_path(
    board: Board,
    path: list[int],
    dictionary: WordDictionary,
) -> str | None:
    word = _path_dictionary_word_any_resolution(board, path, dictionary)
    if word:
        return word.lower()
    raw = _cursedle_word_from_path(board, path)
    if not raw or "?" in raw:
        return None
    if dictionary.contains(raw) or len(raw) >= CURSEDLE_PROBE_MIN_LEN:
        return raw
    return None


def _guessed_path_keys(
    board: Board,
    guesses: list[CursedleGuess],
) -> set[tuple[int, ...]]:
    return {
        tuple(_guess_storage_path(board, g.path, g))
        for g in guesses
    }


def _guessed_melmod_path_keys(
    board: Board,
    guesses: list[CursedleGuess],
) -> set[tuple[int, ...]]:
    keys: set[tuple[int, ...]] = set()
    for guess in guesses:
        storage = _guess_storage_path(board, guess.path, guess)
        keys.add(tuple(path_to_melmod_indices(board, storage)))
        raw = tuple(guess.path)
        if raw != tuple(storage):
            keys.add(raw)
    return keys


def _raw_word_from_path(board: Board, path: list[int]) -> str | None:
    raw = _cursedle_word_from_path(board, path)
    if not raw or "?" in raw:
        return None
    if len(raw) >= CURSEDLE_PROBE_MIN_LEN:
        return raw
    return None


def _guessed_words(
    board: Board,
    guesses: list[CursedleGuess],
    dictionary: WordDictionary,
) -> set[str]:
    words: set[str] = set()
    for guess in guesses:
        if guess.feedback:
            n_green = _leading_green_count(guess.feedback)
            # Near-miss (green prefix then a miss): the spelled word may still
            # be the solution on a different path (e.g. SHADY via another Y).
            if (
                n_green >= CURSEDLE_SOLUTION_MIN_LEN
                and n_green < len(guess.feedback)
            ):
                continue
        path = _guess_storage_path(board, guess.path, guess)
        word = _word_from_path(board, path, dictionary)
        if word:
            words.add(word)
        raw = _raw_word_from_path(board, path)
        if raw:
            words.add(raw)

    return words


def _tested_tile_indices(board: Board, guesses: list[CursedleGuess]) -> set[int]:
    tested: set[int] = set()
    for guess in guesses:
        tested.update(_guess_storage_path(board, guess.path, guess))
    return tested


def _path_tile_overlap_fraction(path: list[int], tested: set[int]) -> float:
    if not path:
        return 0.0
    overlap = sum(1 for tile in path if tile in tested)
    return overlap / len(path)


def _path_tile_novelty(path: list[int], tested: set[int]) -> float:
    return 1.0 - _path_tile_overlap_fraction(path, tested)


# Untested tiles that appear in at least this fraction of remaining candidates are
# "hot": probes should step on them instead of only walking the red adjacency ring.
_HOT_TILE_MIN_FRACTION = 0.45
# When the candidate pool is this small, also score actual solution paths as probes
# so order among a shared tile set can be tested before the final guess.
_CANDIDATE_PATH_PROBE_LIMIT = 400


def _candidate_tile_frequencies(
    candidates: list[list[int]],
) -> dict[int, float]:
    """Fraction of remaining solution paths that include each tile."""
    if not candidates:
        return {}
    counts: dict[int, int] = {}
    for path in candidates:
        for tile in set(path):
            counts[tile] = counts.get(tile, 0) + 1
    total = len(candidates)
    return {tile: count / total for tile, count in counts.items()}


def _untested_hot_tiles(
    candidates: list[list[int]],
    tested: set[int],
    *,
    min_fraction: float = _HOT_TILE_MIN_FRACTION,
) -> set[int]:
    """Untested tiles that still appear in many remaining solution candidates."""
    return {
        tile
        for tile, fraction in _candidate_tile_frequencies(candidates).items()
        if fraction >= min_fraction and tile not in tested
    }


def _probe_hot_tile_hit_score(path: list[int], hot_tiles: set[int]) -> float:
    """How completely a probe covers the untested high-frequency candidate tiles."""
    if not path or not hot_tiles:
        return 0.0
    hits = sum(1 for tile in path if tile in hot_tiles)
    return hits / min(len(path), len(hot_tiles))


def _common_prefix_length(a: str, b: str) -> int:
    count = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        count += 1
    return count


def _is_near_duplicate_word(word: str, excluded: set[str]) -> bool:
    key = word.lower()
    for prior in excluded:
        if key == prior:
            return True
        shorter, longer = (key, prior) if len(key) <= len(prior) else (prior, key)
        if shorter and longer.startswith(shorter) and len(longer) - len(shorter) <= 2:
            return True
        min_len = min(len(key), len(prior))
        if (
            min_len >= 3
            and abs(len(key) - len(prior)) <= 1
            and _common_prefix_length(key, prior) >= min_len - 1
        ):
            return True
    return False


def _load_inflight_suggestion_word(
    tiles_only_fp: str,
    guesses_used: int,
) -> set[str]:
    """Unread suggestion word for the same board when no new guess was submitted."""
    if not LAST_SUGGESTION_PATH.exists():
        return set()
    try:
        data = json.loads(LAST_SUGGESTION_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    if not isinstance(data, dict) or str(data.get("mode") or "").lower() != "cursedle":
        return set()
    saved_tiles = board_fingerprint_tiles_only_from_fp(
        str(data.get("board_fingerprint") or "")
    )
    if saved_tiles != (tiles_only_fp or "").strip():
        return set()
    snapshot = data.get("run_state_snapshot")
    embed_extras: dict[str, Any] = {}
    if isinstance(snapshot, dict):
        raw_extras = snapshot.get("extras")
        if isinstance(raw_extras, dict):
            embed_extras = raw_extras
    try:
        saved_used = int(str(embed_extras.get("cursedle_guesses_used") or "0"))
    except (TypeError, ValueError):
        saved_used = len(parse_cursedle_guesses(embed_extras))
    if saved_used != guesses_used:
        return set()
    word = str(data.get("word") or "").strip().lower()
    return {word} if word else set()


def _probe_excluded_words(
    board: Board,
    guesses: list[CursedleGuess],
    dictionary: WordDictionary,
    *,
    tiles_only_fp: str,
    guesses_used: int,
) -> set[str]:
    excluded = _guessed_words(board, guesses, dictionary)
    excluded |= _load_inflight_suggestion_word(tiles_only_fp, guesses_used)
    return excluded


def _path_not_already_guessed(
    board: Board,
    path: list[int],
    *,
    guessed_paths: set[tuple[int, ...]],
    guessed_melmod_paths: set[tuple[int, ...]],
    excluded_words: set[str],
    dictionary: WordDictionary,
) -> bool:
    path_tuple = tuple(path)
    if path_tuple in guessed_paths:
        return False
    for guessed in guessed_paths:
        if _paths_share_prefix_walk(path, list(guessed)):
            return False
    melmod_path = tuple(path_to_melmod_indices(board, path))
    if melmod_path in guessed_melmod_paths:
        return False
    for guessed in guessed_melmod_paths:
        if _paths_share_prefix_walk(list(melmod_path), list(guessed)):
            return False
    word = _path_dictionary_word_any_resolution(board, path, dictionary)
    if word and _is_near_duplicate_word(word, excluded_words):
        return False
    if word and word.lower() in excluded_words:
        return False
    raw = _cursedle_word_from_path(board, path)
    if raw and "?" not in raw:
        if raw in excluded_words or _is_near_duplicate_word(raw, excluded_words):
            return False
    return True


def _feedback_bucket_for_probe(
    board: Board,
    solution_path: list[int],
    probe_path: list[int],
) -> tuple[str, ...]:
    return tuple(
        _expected_feedback(board, solution_path, probe_path, i, tile)
        for i, tile in enumerate(probe_path)
    )


def _entropy_candidate_pool(candidates: list[list[int]]) -> list[list[int]]:
    if len(candidates) <= _FULL_POOL_CANDIDATE_LIMIT:
        return candidates
    if len(candidates) <= _MAX_ENTROPY_CANDIDATES:
        return candidates
    stride = max(1, len(candidates) // _MAX_ENTROPY_CANDIDATES)
    return candidates[::stride][:_MAX_ENTROPY_CANDIDATES]


def _probe_entropy_score(
    board: Board,
    probe_path: list[int],
    candidates: list[list[int]],
) -> float:
    pool = _entropy_candidate_pool(candidates)
    buckets: dict[tuple[str, ...], int] = {}
    for solution in pool:
        key = _feedback_bucket_for_probe(board, solution, probe_path)
        buckets[key] = buckets.get(key, 0) + 1
    total = len(pool)
    if total <= 1:
        return 0.0
    entropy = 0.0
    for count in buckets.values():
        probability = count / total
        entropy -= probability * math.log2(probability)
    return entropy


def _path_extends_via_plain_letter(
    board: Board,
    shorter: list[int],
    longer: list[int],
) -> bool:
    """True when ``longer`` continues ``shorter`` through at least one LETTER tile."""
    if not _paths_share_prefix_walk(shorter, longer):
        return False
    if len(longer) <= len(shorter):
        return False
    return any(
        board.get_by_index(idx).curse == CurseType.LETTER
        for idx in longer[len(shorter) :]
    )


def _pick_solution_path(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
    *,
    prefer_longer_paths: bool = False,
) -> tuple[list[int], str] | None:
    # (display_word, path, match_count, wildcard_count)
    scored: list[tuple[str, list[int], int, int]] = []
    for path in candidates:
        resolved = _path_solution_resolution(board, path, dictionary)
        if resolved:
            word, match_count, wildcards = resolved
            scored.append((word, path, match_count, wildcards))
    if not scored:
        return None
    if prefer_longer_paths:
        # Failed all-green prefix: must extend beyond that length.
        scored.sort(
            key=lambda row: (-len(row[1]), row[2], row[3], tuple(row[1]))
        )
    else:
        # Drop speculative letter-suffix extensions (e.g. VEINS→VACANT via T).
        # Theme tiles (number/fraction/item) may still extend a shorter path.
        without_letter_ext = [
            row
            for row in scored
            if not any(
                _path_extends_via_plain_letter(board, shorter, row[1])
                for _, shorter, _, _ in scored
            )
        ]
        scored = without_letter_ext or scored
        # Exact-length win: prefer maximal paths over proper prefixes (VAIL⊂VEINS).
        maximal = [
            row
            for row in scored
            if not any(
                len(other) > len(row[1]) and _paths_share_prefix_walk(row[1], other)
                for _, other, _, _ in scored
            )
        ]
        scored = maximal or scored
        # Prefer fewer pattern fills (specificity), then fewer wildcards, then
        # shorter path, then stable path indices — never alphabetical word labels.
        scored.sort(
            key=lambda row: (row[2], row[3], len(row[1]), tuple(row[1]))
        )
    word, path, _match_count, _wildcards = scored[0]
    return path, word


def _pick_best_raw_candidate(
    board: Board,
    candidates: list[list[int]],
) -> tuple[list[int], str] | None:
    scored: list[tuple[str, list[int]]] = []
    for path in candidates:
        if not _cursedle_path_movement_ok(board, path):
            continue
        raw = _raw_word_from_path(board, path)
        if raw:
            scored.append((raw, path))
    if not scored:
        return None
    scored.sort(key=lambda row: (-len(row[0]), row[0]))
    word, path = scored[0]
    return path, word


def _pick_final_guess(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    *,
    tiles_only_fp: str = "",
    guesses_used: int = 0,
) -> tuple[list[int], str] | None:
    excluded_words = _probe_excluded_words(
        board,
        guesses,
        dictionary,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    pool = _filter_final_guess_candidates(
        board,
        candidates,
        dictionary,
        guesses,
        excluded_words=excluded_words,
    )
    pool = _prefer_extension_candidates(board, pool, guesses)
    prefer_longer = bool(_all_green_prefix_paths(board, guesses))

    if not pool and _all_green_prefix_paths(board, guesses):
        extended: list[list[int]] = []
        for prefix in _all_green_prefix_paths(board, guesses):
            for path in _paths_extending_prefix(board, prefix):
                if not solution_matches_all_guesses(board, path, guesses):
                    continue
                if not _is_valid_cursedle_solution_path(board, path, dictionary):
                    continue
                extended.append(path)
        pool = _filter_final_guess_candidates(
            board,
            extended,
            dictionary,
            guesses,
            excluded_words=excluded_words,
        )

    pick = _pick_solution_path(
        board,
        pool,
        dictionary,
        prefer_longer_paths=prefer_longer,
    )
    if pick is not None:
        return pick
    pick = _pick_best_raw_candidate(board, pool)
    if pick is not None:
        return pick
    pick = _pick_probe_path(
        board,
        pool or candidates,
        dictionary,
        guesses,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    if pick is not None:
        return pick
    if pool:
        path = pool[0]
        word = _raw_word_from_path(board, path) or _cursedle_word_from_path(board, path)
        if word:
            return path, word.lower()
        return path, "?"
    return None


def _probe_limits(candidate_count: int) -> tuple[int, int]:
    if candidate_count < _FULL_POOL_CANDIDATE_LIMIT:
        return _MAX_PROBE_PATHS_COLLECTED_RELAXED, _MAX_PROBE_WORDS_RELAXED
    return _MAX_PROBE_PATHS_COLLECTED, _MAX_PROBE_WORDS


def _enumerate_dictionary_probe_paths(
    board: Board,
    dictionary: WordDictionary,
    *,
    max_collected: int = _MAX_PROBE_PATHS_COLLECTED,
) -> list[tuple[str, list[int]]]:
    """Dictionary-valid paths for probe guesses (any length, not just 4-6).

    The engine's exact search over the full dictionary: every path the game
    accepts, longest path kept per word, longest words first.
    """
    from cursed_words_solver.engine.search import ExactSearch

    paths = _paths(board)
    search = ExactSearch(paths.plan, _trie(dictionary))
    search.min_len = max(search.min_len, CURSEDLE_PROBE_MIN_LEN)
    found, needs_check = search._enumerate_all(None, None)
    by_word: dict[str, list[int]] = {}
    for path, word in found.items():
        if path in needs_check:
            word = search.valid_word(path) or ""
        if not word:
            continue
        previous = by_word.get(word)
        if previous is None or len(path) > len(previous):
            by_word[word] = list(path)
    options = sorted(by_word.items(), key=lambda row: (-len(row[0]), row[0]))
    return options[:max_collected]


def _filter_probe_word_pairs(
    board: Board,
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    pairs: list[tuple[str, list[int]]],
    *,
    tiles_only_fp: str,
    guesses_used: int,
) -> list[tuple[str, list[int]]]:
    guessed_paths = _guessed_path_keys(board, guesses)
    guessed_melmod_paths = _guessed_melmod_path_keys(board, guesses)
    excluded_words = _probe_excluded_words(
        board,
        guesses,
        dictionary,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    tested = _tested_tile_indices(board, guesses)
    filtered: list[tuple[str, list[int]]] = []
    for word, path in pairs:
        if not _path_not_already_guessed(
            board,
            path,
            guessed_paths=guessed_paths,
            guessed_melmod_paths=guessed_melmod_paths,
            excluded_words=excluded_words,
            dictionary=dictionary,
        ):
            continue
        if _is_near_duplicate_word(word, excluded_words):
            continue
        filtered.append((word, path))

    return [
        pair
        for pair in filtered
        if _path_tile_overlap_fraction(pair[1], tested) <= _MAX_TILE_OVERLAP_FRACTION
    ]


def _probe_word_options(
    board: Board,
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    *,
    tiles_only_fp: str = "",
    guesses_used: int = 0,
    candidate_count: int = 0,
) -> list[tuple[str, list[int]]]:
    """Dictionary probe words on the board, excluding prior guesses and in-flight F8 pick."""
    max_collected, max_words = _probe_limits(candidate_count)
    pairs = _enumerate_dictionary_probe_paths(
        board, dictionary, max_collected=max_collected
    )
    options = _filter_probe_word_pairs(
        board,
        dictionary,
        guesses,
        pairs,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    return options[:max_words]


def _probe_reason(word: str, solution_candidate_count: int) -> str:
    if len(word) > CURSEDLE_SOLUTION_MAX_LEN:
        return (
            f"Probe ({len(word)} letters) among "
            f"{solution_candidate_count} solution candidates"
        )
    return f"Probe among {solution_candidate_count} solution candidates"


def _candidate_paths_as_probe_pairs(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    *,
    tiles_only_fp: str,
    guesses_used: int,
    limit: int = _CANDIDATE_PATH_PROBE_LIMIT,
) -> list[tuple[str, list[int]]]:
    """Turn remaining solution paths into probe options (tests tile order directly)."""
    if not candidates or limit <= 0:
        return []
    guessed_paths = _guessed_path_keys(board, guesses)
    guessed_melmod_paths = _guessed_melmod_path_keys(board, guesses)
    excluded_words = _probe_excluded_words(
        board,
        guesses,
        dictionary,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    tested = _tested_tile_indices(board, guesses)
    pairs: list[tuple[str, list[int]]] = []
    seen_paths: set[tuple[int, ...]] = set()
    # Prefer paths that still cover untested hot tiles.
    hot = _untested_hot_tiles(candidates, tested)
    ranked = sorted(
        candidates,
        key=lambda path: (
            -_probe_hot_tile_hit_score(path, hot),
            -_path_tile_novelty(path, tested),
            len(path),
            tuple(path),
        ),
    )
    for path in ranked:
        if len(pairs) >= limit:
            break
        key = tuple(path)
        if key in seen_paths:
            continue
        if not path or any(
            idx < 0
            or idx >= board.cell_count
            or not board.is_active_index(idx)
            for idx in path
        ):
            continue
        if not _path_not_already_guessed(
            board,
            path,
            guessed_paths=guessed_paths,
            guessed_melmod_paths=guessed_melmod_paths,
            excluded_words=excluded_words,
            dictionary=dictionary,
        ):
            continue
        word = _path_dictionary_word_any_resolution(board, path, dictionary)
        if not word:
            word = _raw_word_from_path(board, path)
        if not word:
            continue
        if _is_near_duplicate_word(word, excluded_words):
            continue
        # No tested-tile overlap cap here: once feedback pins the solution to a
        # few already-tested tiles, the remaining candidates differ only in
        # tile ORDER, and only a path over those same tiles can split them.
        seen_paths.add(key)
        pairs.append((word.lower(), list(path)))
    return pairs


def _pick_probe_path(
    board: Board,
    candidates: list[list[int]],
    dictionary: WordDictionary,
    guesses: list[CursedleGuess],
    *,
    tiles_only_fp: str = "",
    guesses_used: int = 0,
    solution_dictionary: WordDictionary | None = None,
) -> tuple[list[int], str] | None:
    candidate_count = len(candidates)
    guessed_paths = _guessed_path_keys(board, guesses)
    guessed_melmod_paths = _guessed_melmod_path_keys(board, guesses)
    excluded_words = _probe_excluded_words(
        board,
        guesses,
        dictionary,
        tiles_only_fp=tiles_only_fp,
        guesses_used=guesses_used,
    )
    tested = _tested_tile_indices(board, guesses)
    sol_dict = solution_dictionary or dictionary
    hot_tiles = _untested_hot_tiles(candidates, tested)

    probe_pairs = list(
        _probe_word_options(
            board,
            dictionary,
            guesses,
            tiles_only_fp=tiles_only_fp,
            guesses_used=guesses_used,
            candidate_count=candidate_count,
        )
    )
    # Once feedback concentrates on a small tile set, dictionary periphery walks
    # often score entropy without ever stepping on the solution cells. Inject
    # remaining solution paths so probes can hit those hot tiles / orders.
    if candidate_count <= _CANDIDATE_PATH_PROBE_LIMIT or hot_tiles:
        existing = {tuple(path) for _word, path in probe_pairs}
        for word, path in _candidate_paths_as_probe_pairs(
            board,
            candidates,
            sol_dict,
            guesses,
            tiles_only_fp=tiles_only_fp,
            guesses_used=guesses_used,
        ):
            key = tuple(path)
            if key not in existing:
                existing.add(key)
                probe_pairs.append((word, path))

    candidate_keys = {tuple(path) for path in candidates}
    probe_options: list[
        tuple[float, int, float, float, float, int, str, list[int]]
    ] = []
    for word, path in probe_pairs:
        # Round so float noise never outranks the "could win now" tiebreak.
        entropy = round(_probe_entropy_score(board, path, candidates), 9)
        is_candidate = 1 if tuple(path) in candidate_keys else 0
        hot_hits = _probe_hot_tile_hit_score(path, hot_tiles)
        novelty = _path_tile_novelty(path, tested)
        overlap = _path_tile_overlap_fraction(path, tested)
        probe_options.append(
            (entropy, is_candidate, hot_hits, novelty, -overlap, -len(path), word, path)
        )

    if probe_options:
        # Information gain first: a probe whose feedback is identical for every
        # remaining candidate (0 bits) wastes a guess however many hot tiles it
        # covers. Among equally informative probes prefer a live candidate (it
        # can win outright), then hot-tile coverage, then untested tiles.
        probe_options.sort(
            key=lambda row: (
                -row[0], -row[1], -row[2], -row[3], -row[4], row[5], row[6]
            )
        )
        word, path = probe_options[0][6], probe_options[0][7]
        return path, word

    max_collected, _ = _probe_limits(candidate_count)
    for _word, path in _enumerate_dictionary_probe_paths(
        board, dictionary, max_collected=max_collected
    ):
        if _path_not_already_guessed(
            board,
            path,
            guessed_paths=guessed_paths,
            guessed_melmod_paths=guessed_melmod_paths,
            excluded_words=excluded_words,
            dictionary=dictionary,
        ):
            return path, _word

    if candidates:
        return _pick_solution_path(board, candidates, sol_dict)
    return None


def run_cursedle_solver(
    board: Board,
    loadout: Loadout,
    dictionary: WordDictionary,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> CursedleAdvice:
    extras = loadout.extras if isinstance(loadout.extras, dict) else {}
    guesses = parse_cursedle_guesses(extras)
    try:
        guesses_used = int(extras.get("cursedle_guesses_used") or 0)
    except (TypeError, ValueError):
        guesses_used = len(guesses)
    try:
        guesses_remaining = int(extras.get("cursedle_guesses_remaining") or 0)
    except (TypeError, ValueError):
        guesses_remaining = max(0, 5 - guesses_used)

    warnings: list[str] = []
    if board is None:
        return CursedleAdvice("", [], 0, guesses_used, guesses_remaining, "no board", ["No board in run_state — re-export (F8)."])
    if guesses_used > 0 and len(guesses) < guesses_used:
        warnings.append(
            f"Cursedle guess history incomplete ({len(guesses)}/{guesses_used}) — rebuild melmod."
        )

    # Solutions come from curated 4–6 letter fairy lists; probes use full dictionary.
    solution_dictionary, fairy_warn = load_fairy_solution_dictionary(fallback=dictionary)
    if fairy_warn:
        warnings.append(fairy_warn)

    if on_progress:
        on_progress("Filtering Cursedle candidates…")

    feedback_candidates = filter_candidates(board, guesses)
    if len(feedback_candidates) <= CURSEDLE_DICT_FILTER_MAX_CANDIDATES:
        candidates = _narrow_candidates_to_dictionary(
            board, feedback_candidates, solution_dictionary
        )
    else:
        candidates = feedback_candidates

    if on_progress:
        if (
            len(feedback_candidates) > 0
            and len(candidates) == 0
            and len(feedback_candidates) <= CURSEDLE_DICT_FILTER_MAX_CANDIDATES
        ):
            on_progress(
                f"{len(feedback_candidates)} path(s) match feedback; "
                f"0 spell valid dictionary words"
            )
        else:
            on_progress(f"{len(candidates)} valid word(s) match feedback")

    tiles_only_fp = board_fingerprint(board)
    block_commit = _should_block_same_length_commit(board, candidates, guesses)

    pick: tuple[list[int], str] | None = None
    reason = ""
    if len(candidates) == 1:
        if block_commit:
            if on_progress:
                on_progress("Collecting probe words…")
            pick = _pick_final_guess(
                board,
                candidates,
                solution_dictionary,
                guesses,
                tiles_only_fp=tiles_only_fp,
                guesses_used=guesses_used,
            )
            reason = "All-green prefix failed; seeking longer solution"
        else:
            pick = _pick_final_guess(
                board,
                candidates,
                solution_dictionary,
                guesses,
                tiles_only_fp=tiles_only_fp,
                guesses_used=guesses_used,
            )
            reason = "Unique solution path from feedback"
    elif len(candidates) > 1:
        if guesses_remaining == 1:
            pick = _pick_final_guess(
                board,
                candidates,
                solution_dictionary,
                guesses,
                tiles_only_fp=tiles_only_fp,
                guesses_used=guesses_used,
            )
            reason = (
                f"Final guess; best match among {len(candidates)} candidates"
            )
        elif len(candidates) <= CURSEDLE_SOLUTION_COMMIT_THRESHOLD and not block_commit:
            pick = _pick_final_guess(
                board,
                candidates,
                solution_dictionary,
                guesses,
                tiles_only_fp=tiles_only_fp,
                guesses_used=guesses_used,
            )
            reason = (
                f"Narrowed to {len(candidates)} candidates; committing to solution"
            )
        else:
            if on_progress:
                on_progress("Collecting probe words…")
            if block_commit:
                pick = _pick_final_guess(
                    board,
                    candidates,
                    solution_dictionary,
                    guesses,
                    tiles_only_fp=tiles_only_fp,
                    guesses_used=guesses_used,
                )
                if pick is not None:
                    reason = "All-green prefix failed; seeking longer solution"
            if pick is None:
                pick = _pick_probe_path(
                    board,
                    candidates,
                    dictionary,
                    guesses,
                    tiles_only_fp=tiles_only_fp,
                    guesses_used=guesses_used,
                    solution_dictionary=solution_dictionary,
                )
            if pick is not None and not reason:
                reason = _probe_reason(pick[1], len(candidates))
    else:
        if len(feedback_candidates) > 0:
            warnings.append(
                "Paths match guess feedback but none spell a valid dictionary word "
                "— check theme-tile resolution or Hungry Snake wrap on path."
            )
        else:
            warnings.append("No paths satisfy guess feedback — check export/history.")
        if on_progress:
            on_progress("Collecting probe words…")
        pick = _pick_probe_path(
            board,
            feedback_candidates,
            dictionary,
            guesses,
            tiles_only_fp=tiles_only_fp,
            guesses_used=guesses_used,
            solution_dictionary=solution_dictionary,
        )
        reason = "No consistent solution candidates; suggesting exploratory word"

    if pick is None:
        return CursedleAdvice(
            word="",
            path=[],
            candidates=len(candidates),
            guesses_used=guesses_used,
            guesses_remaining=guesses_remaining,
            reason="No valid dictionary path found",
            warnings=warnings + ["No valid word on board for current constraints."],
        )

    path, word = pick
    if word == "?" or "?" in word:
        warnings.append("Suggested path may not spell a clean dictionary word.")
    elif not dictionary.contains(word.lower()):
        warnings.append("Suggested word is not in the game dictionary.")

    return CursedleAdvice(
        word=word,
        path=path,
        candidates=len(candidates),
        guesses_used=guesses_used,
        guesses_remaining=guesses_remaining,
        reason=reason,
        warnings=warnings,
    )


def format_cursedle_advice_text(advice: CursedleAdvice) -> str:
    lines = [
        f"Cursedle: {advice.word.upper() or '(none)'}",
        f"  Guesses used: {advice.guesses_used}, remaining: {advice.guesses_remaining}",
        f"  Candidates: {advice.candidates}",
        f"  {advice.reason}",
    ]
    if advice.path:
        lines.append(f"  Path: {' → '.join(str(i) for i in advice.path)}")
    for warn in advice.warnings:
        lines.append(f"  Warning: {warn}")
    return "\n".join(lines)


def save_cursedle_suggestion(
    *,
    board: Board,
    loadout: Loadout,
    advice: CursedleAdvice,
    run_state_snapshot: dict[str, Any] | None = None,
    export_diagnostics: dict[str, Any] | None = None,
    export_warnings: list[str] | None = None,
    gather_status: dict[str, Any] | None = None,
) -> None:
    if not advice.path or not advice.word:
        return
    if not _cursedle_path_movement_ok(board, advice.path):
        return

    board_fp = ""
    loadout_fp = ""
    if run_state_snapshot is not None:
        board_fp, loadout_fp = fingerprints_from_run_state(run_state_snapshot)

    payload: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "f8_sequence": _next_f8_sequence(),
        "solver_version": SOLVER_VERSION,
        "mode": "cursedle",
        "word": advice.word,
        "scoring_word": advice.word,
        "path": list(path_to_melmod_indices(board, advice.path)),
        "predicted_score": 0,
        "predicted_score_raw": 0,
        "predicted_trace": [],
        "board_fingerprint": board_fp,
        "loadout_fingerprint": loadout_fp,
        "cursedle_candidates": advice.candidates,
        "cursedle_reason": advice.reason,
    }
    if run_state_snapshot is not None:
        payload["run_state_snapshot"] = run_state_snapshot
    if export_diagnostics:
        payload["export_diagnostics"] = export_diagnostics
    if export_warnings:
        payload["export_warnings"] = list(export_warnings)
    if gather_status:
        payload["gather_status"] = dict(gather_status)

    LAST_SUGGESTION_PATH.parent.mkdir(parents=True, exist_ok=True)
    LAST_SUGGESTION_PATH.write_text(
        json.dumps(payload, indent=2) + "\n",
        encoding="utf-8",
    )
