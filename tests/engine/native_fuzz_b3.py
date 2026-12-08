"""Batch 3 fuzzer field generators (imported by ``native_fuzz``; see CONTRIBUTING_HOOKS.md)."""

from __future__ import annotations

_CURSES = ["Card", "Chess", "Currency", "Arrow", "Number", "Blank", "ScatteredItem", "Wobbly"]

FIELD_GEN: dict = {
    # items.py:726: a base curse name, a DLC / unknown name (never matches), or none.
    "CrystalBall": lambda rng: (
        {"ChosenCurseType": rng.choice(_CURSES * 2 + ["Dice", "chess", "", None, 3])}
        if rng.random() < 0.85 else {}),
    # items.py:1001: the exported WordScoreBonus seed (int64 edge: per-call overflow fallback).
    "MovieCamera": lambda rng: (
        {"WordScoreBonus": rng.choice([0, 0, 1, 3, 15, -4, -15, 2**63 - 5])}
        if rng.random() < 0.7 else {}),
}
