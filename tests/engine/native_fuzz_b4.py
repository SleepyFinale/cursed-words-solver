"""Batch-4 fuzzer field generators (exported item_states ``fields``), imported by native_fuzz."""

from __future__ import annotations

_BIG = (10**17, -(10**17), 2**62, 2**63 - 1)
_ODD = (True, False, 2.5, -0.5)  # bool: int arithmetic (Lollipop: fallback); float: generic fallback


def _int_or(key: str, lo: int, hi: int, none_ok: bool = True):
    # none_ok=False: the Python hook raises on None arithmetic (Ruler / ShavedIce / TileNinja).
    def gen(r):
        x = r.random()
        if x < 0.3:
            return {}
        if x < 0.36:
            return {key: None} if none_ok else {}
        if x < 0.44:
            return {key: r.choice(_BIG)}
        if x < 0.5:
            return {key: r.choice(_ODD)}
        return {key: r.randint(lo, hi)}

    return gen


FIELD_GEN = {
    "Avocado": lambda rng: (
        {"IsMushy": rng.choice([True, False, None, 0, 1, -2, "true"])} if rng.random() < 0.7 else {}),
    "CoinPurse": _int_or("Count", -3, 12),
    "Lollipop": _int_or("Bonus", -20, 60),
    "Ruler": _int_or("Distance", -5, 20, none_ok=False),
    "ShavedIce": _int_or("Freezes", -3, 8, none_ok=False),
    "TileNinja": _int_or("ConsumableTilesUsed", -3, 12, none_ok=False),
}
