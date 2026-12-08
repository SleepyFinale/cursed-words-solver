"""Batch 5 fuzzer field generators (imported by ``native_fuzz``; see CONTRIBUTING_HOOKS.md).

Exported item fields the batch-5 hooks read (``calc._ITEM_STATE_FIELDS``): Bicycle's
bonus, BirthdayCake's float bonus, MichaelsBook's current word and count, Neapolitan's
count, Dartboard's target number and LuckyDice's dice number.  Values include the
fallback cases (float targets, non-str words) and int64 edges; a None counter or a
non-number cake bonus is left out (the Python hook itself raises on it; the synthetic
tests check that such plans stay on Python).
"""

from __future__ import annotations

FIELD_GEN: dict = {
    # items.py:552: WordScoreBonus seed (2**63 - 3: per-call int64 overflow fallback).
    "Bicycle": lambda rng: (
        {rng.choice(["WordScoreBonus", "Bonus"]): rng.choice([0, 0, 2, 7, -5, -40, True, 2**63 - 3])}
        if rng.random() < 0.6 else {}),
    # items.py:562: np.float32(bonus), a float state (non-finite / non-number: Python).
    "BirthdayCake": lambda rng: (
        {"Bonus": rng.choice([0, 0.0, -0.0, 1.5, -2.25, 0.1, 3, -7, 1e-3, 12345.678, 1e9, True])}
        if rng.random() < 0.7 else {}),
    # items.py:972: the word fuzz uses "", "cat" and "a dog".
    "MichaelsBook": lambda rng: (
        {"CurrentWord": rng.choice(["cat", "cat", "Cat", "dog", "", 5]),
         **({"Count": rng.choice([0, 1, 4, -3, True])} if rng.random() < 0.6 else {})}
        if rng.random() < 0.8 else {}),
    # items.py:1017
    "Neapolitan": lambda rng: (
        {rng.choice(["Count", "MulticolouredWordsSubmitted"]): rng.choice([0, 1, 3, -25])}
        if rng.random() < 0.6 else {}),
    # items.py:232: target vs the path's t.value sum (fuzz values 0..15, negatives).
    "Dartboard": lambda rng: (
        {"_targetNumber": rng.choice([0, 1, 3, 5, 8, 12, 20, -4, None, 2.0])}
        if rng.random() < 0.8 else {}),
    # items.py:950: number tiles 0..12, -1, -4.
    "LuckyDice": lambda rng: (
        {"_diceNumber": rng.choice([0, 1, 2, 3, 5, 7, -1, 12, None, 3.0])}
        if rng.random() < 0.8 else {}),
}
