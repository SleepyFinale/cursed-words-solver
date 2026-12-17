"""``data/game/run_catalog.json`` against the v5.17 game: counts, the DLC columns and sections,
and item rows against their decompiled constructors."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from cursed_words_solver.engine.item_data import CLASS_TO_SLUG, POOLS
from cursed_words_solver.sim.game.challenges import DLC_QUESTS, QUESTS, _catalog
from cursed_words_solver.sim.game.run import character_class

ROOT = Path(__file__).resolve().parents[2]
CAT = _catalog()
ITEMS = {r["type"]: r for r in CAT["items"]}
CHARS = {r["type"]: r for r in CAT["characters"]}


def _script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# Read off the constructors in _decompiled/dlc (type, name, rarity, cost, components, first
# exclusion tag). Slot: no component = stamp, one = sticker, two = pin.
SAMPLE = [
    ("CricketBat", "Cricket Bat", "Common", 12, [(1, 15, 15)], "Dice"),
    ("SkiBoots", "Ski Boots", "Common", 10, [(1, 1, 2)], "Dice"),
    ("BettingSlip", "Betting Slip", "Common", 11, [(1, 50, 150)], "Dice"),
    ("LuckyDice", "Lucky Dice", "Common", 10, [(1, 50, 50)], "Numbers"),
    ("BulletTrain", "Bullet Train", "Common", 10, [(1, 1, 2)], "Dominoes"),
    ("Saw", "Saw", "Common", 10, [(1, 1, 2)], "Wires"),
    ("Screwdriver", "Screwdriver", "Common", 12, [(1, 1, 2)], "Wires"),
    ("Crayon", "Crayon", "Common", 10, [(1, 2, 2)], "Lowercase"),
    ("Dolphin", "Dolphin", "Common", 10, [(1, 1, 1)], "Brackets"),
    ("Taco", "Taco", "Common", 12, [(1, 1, 2)], "Brackets"),
    ("Razor", "Razor", "Common", 11, [(1, 2, 3)], "Numbers"),
    ("Placebo", "Placebo", "Common", 10, [(1, 1, 1)], "Numbers"),
    ("Mage", "Mage", "Common", 12, [(1, 50, 150)], "Zodiac"),
    ("Tsukimi", "Tsukimi", "Rare", 18, [], "Zodiac"),
    ("Compass", "Compass", "Rare", 20, [], "Zodiac"),
    ("SpiderWeb", "Spider Web", "Common", 10, [(1, 10, 10)], "Hypercurse"),
    ("Chains", "Chains", "Rare", 13, [(1, 1, 2)], "Hypercurse"),
    ("GamePad", "Game Pad", "Common", 12, [(1, 1, 1)], "Rainbow"),
    ("Mammoth", "Mammoth", "Common", 15, [(1, 10, 10)], None),
    ("IceCube", "Ice Cube", "Rare", 25, [], None),
    ("MouseTrap", "Mouse Trap", "Common", 10, [], None),
    ("Honeypot", "Honeypot", "Legendary", 30, [], None),
    ("Fan", "Fan", "Common", 12, [], None),
    ("StickerPadlock", "Padlock", "Unique", 0, [(1, 8, 8)], None),
    ("TennisBall", "Tennis Ball", "Unique", 0, [(1, 1, 1), (1, 1, 1)], None),
    ("LightBulb", "Light Bulb", "Unique", 0, [(1, 1, 1), (1, 8, 8)], None),
    ("Conifer", "Evergreen", "Unique", 0, [(1, 1, 1), (1, 3, 3)], None),
    ("NestingDolls", "Nesting Dolls", "Unique", 0, [(1, 1, 2), (1, 2, 2)], None),
    ("DepartmentStore", "Department Store", "Unique", 0, [(1, 1, 1), (1, 0, 20)], None),
    ("PrismaticCrystal", "Prismatic Crystal", "Unique", 0, [(1, 1, 3), (1, 1, 5)], None),
]


def test_counts_and_no_failures():
    assert CAT["_meta"]["version"] == "5.17" and CAT["_meta"]["failed"] == {}
    assert len(CAT["_meta"]["dll_sha256"]) == 64
    assert (len(ITEMS), len(CHARS), len(CAT["bosses"]), len(CAT["quests"])) == (520, 22, 20, 31)
    assert all(r["ok"] for k in ("items", "characters", "bosses", "quests") for r in CAT[k])
    assert sum(r["is_dlc"] for r in ITEMS.values()) == 220
    assert sum(r["is_dlc"] for r in CHARS.values()) == 11


@pytest.mark.parametrize("cls,name,rarity,cost,comps,arch", SAMPLE, ids=[s[0] for s in SAMPLE])
def test_rows_match_constructors(cls, name, rarity, cost, comps, arch):
    r = ITEMS[cls]
    assert (r["name"], r["rarity"], r["cost"]) == (name, rarity, cost)
    assert [(c["level"], c["increment"], c["value"]) for c in r["components"]] == comps
    assert r["slot"] == ("stamp", "sticker", "pin")[len(comps)]
    assert (r["archetype_exclusion_tags"] or [None])[0] == arch


def test_every_row_matches_its_decompiled_constructor():
    """The reflected rows against the parsed C# (the dump is not in git: skipped without it)."""
    ex = _script("extract_run_catalog")
    if not (ex.DECOMPILE / "CricketBat.cs").is_file():
        pytest.skip("no decompile dump")
    skip = {"slot"}
    bad = {}
    for cls, r in ITEMS.items():
        d = ex.item_from_decompile(cls)
        if d is None:
            bad[cls] = "no constructor"
            continue
        diff = {k: (r[k], v) for k, v in d.items() if k not in skip and r[k] != v}
        if diff:
            bad[cls] = diff
    assert bad == {}


def test_padlocks_and_colour_cash_columns():
    for cls in ("StickerPadlock", "StampPadlock"):
        assert ITEMS[cls]["costs_money_to_sell"] and ITEMS[cls]["sell_colour_cost"] == ["Normal"] * 3
    assert sum(r["costs_money_to_sell"] for r in ITEMS.values()) == 2
    assert sum(r["ban_in_colour_cash_mode"] for r in ITEMS.values()) == 39


def test_characters():
    order = CAT["dlc_character_unlock_order"]
    assert len(order) == 11 and [CHARS[c]["dlc_unlock_order"] for c in order] == list(range(11))
    for c in order:
        assert CHARS[c]["is_dlc"] and CHARS[c]["base_game_equivalent"] == c[:-1]
        assert ITEMS[CHARS[c]["pin"]]["slot"] == "pin" and set(CHARS[c]["intro_items"]) <= set(ITEMS)
        assert "<" not in CHARS[c]["display_name"]
    assert {c: r["unlock_quest"] for c, r in CHARS.items() if r.get("unlock_quest")} == {
        "SandySaguaro2": "DLCSandyUnlock", "Spike2": "DLCMegUnlock", "SockHead2": "DLCHumanBoyUnlock",
        "PrismaticBean2": "DLCBeansUnlock"}
    assert {c: CHARS[c]["archetype"] for c in order} == {
        "BonesTheDog2": "Dice", "Octacles2": "Hypercurse", "NinaNix2": "Zodiac", "SamGambit2": "Dominoes",
        "HayleyBayles2": "Numbers", "WetDennis2": "Lowercase", "NathaServo2": "Wires", "Spike2": "Brackets",
        "SandySaguaro2": None, "SockHead2": None, "PrismaticBean2": None}


@pytest.mark.parametrize("name,cls", [
    ("Rodman 2", "WetDennis2"), ("Rodman", "WetDennis"), ("carpman2", "WetDennis2"), ("Nat-H4 2", "NathaServo2"),
    ("Human Boy 2", "SockHead2"), ("Meg 2", "Spike2"), ("Cretaceous Meg 2", "Spike2"), ("Bones 2", "BonesTheDog2"),
    ("Beans 2", "PrismaticBean2"), ("Octacles 2", "Octacles2"), ("Sandy Saguaro 2", "SandySaguaro2"),
    ("PrismaticBean2", "PrismaticBean2"), ("Hayley Bayles", "HayleyBayles"),
])
def test_character_aliases(name, cls):
    assert character_class(name) == cls


def test_quests():
    assert list(QUESTS)[-5:] == list(DLC_QUESTS) and [q["number"] for q in QUESTS.values()] == list(range(1, 32))
    assert [QUESTS[q]["name"] for q in DLC_QUESTS] == [
        "Key To The Basement", "Prickly Customer", "Bargain Hunter", "Containment Protocol", "Oops All Glitch!"]
    assert [QUESTS[q]["character"] for q in DLC_QUESTS] == [None, "SandySaguaro", "Spike", "SockHead", "PrismaticBean"]
    assert QUESTS["CursedClubhouseChallenge"]["required_character"] == "Octacles"
    assert QUESTS["DLCSandyUnlock"]["starting_items"] == ("EfficientRecycler", "Eraser", "NewEruptingVolcano")
    assert QUESTS["DLCHumanBoyUnlock"]["banned_bosses"] == {i: ("MaxWordLength",) for i in range(1, 5)}
    assert len(CAT["mutually_exclusive"]) == 72
    assert all({a, b} <= set(QUESTS) for a, b, _ in CAT["mutually_exclusive"])


def test_bulk_unlocks_and_scatter_pools():
    b = CAT["bulk_unlocks"]
    assert len(b["base_game"]) == 6 and len(b["dlc"]) == 11
    assert len(set(b["by_exclusion_tag"].values())) == 12
    assert {i for u in b["unlocks"].values() for i in u["items"]} <= set(ITEMS)
    pools = CAT["scatter_pools"]
    assert set(pools) == set(POOLS) and len(pools) == 21
    for name, classes in pools.items():   # the engine's pools (slugs) hold the same items
        assert {CLASS_TO_SLUG[c] for c in classes} == {CLASS_TO_SLUG.get(c, c) for c in POOLS[name]}, name


def test_engine_slugs_are_catalog_classes():
    assert set(CLASS_TO_SLUG) <= set(ITEMS)
    assert set(ITEMS) - set(CLASS_TO_SLUG) <= {"StickerPadlock"}   # shares the stamp padlock's name
