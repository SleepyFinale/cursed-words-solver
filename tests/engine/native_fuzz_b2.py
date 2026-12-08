"""Batch 2 fuzzer field generators (imported by ``native_fuzz``; see CONTRIBUTING_HOOKS.md)."""

from __future__ import annotations

_KEYS = list("aeiouqjkbcdfglmnrstvwxyz") + ["A", "Q", "3", "0", "<cur:$>", "<chess:rook:w>", "zz", ""]


def _dna(rng):
    # items.py:343: LetterUseCounts (game srep -> count); int64 edge: per-call overflow fallback.
    x = rng.random()
    if x < 0.3:
        return {}
    counts = {}
    for _ in range(rng.randint(0, 6)):
        counts[rng.choice(_KEYS)] = rng.choice([0, 1, 2, 3, 7, -2, -9, 2**63 - 3] if rng.random() < 0.2
                                               else [0, 1, 2, 3, 5])
    return {"LetterUseCounts": counts}


def _error(rng):
    # items.py:265/783: NumberOfGlitchTilesUsed / IsBroken.
    out = {}
    if rng.random() < 0.6:
        out["NumberOfGlitchTilesUsed"] = rng.choice([0, 0, 1, 2, 5, -1, True, 2**63 - 1])
    if rng.random() < 0.4:
        out["IsBroken"] = rng.choice([True, False, False, None, 0, 1])
    return out


FIELD_GEN: dict = {
    "MutatingDNA": _dna,
    "ErrorItem": _error,
}
