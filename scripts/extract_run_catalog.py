#!/usr/bin/env python3
"""Reflect run-level game data from Assembly-CSharp.dll (v5.17, DLC).

Writes ``data/game/run_catalog.json`` for the full-run simulator (``sim/``):

- items: rarity, base cost, sell cost, slot (stamp/sticker/pin by
  ``UpgradeableComponents.Count``, the same rule as ``ItemPools.AddItemsToPools``),
  upgradeable component values, tags, food/animal flags, and the DLC columns
  (``archetype_exclusion_tags``, ``ban_in_colour_cash_mode``, ``sell_colour_cost``,
  ``enabler_items``, ``shop_advice_additional_tags``, ``people_count``,
  ``blacklisted_from_shop_recs``, ``costs_money_to_sell``, ``is_dlc``)
- characters: pin (character item) type, starter-item pool (``_goodIntroItemTypes``),
  ``is_dlc``, ``base_game_equivalent``, ``dlc_unlock_order``, ``unlock_quest``,
  ``archetype`` (``BulkUnlock.CharactersByExclusionTag``) and a plain ``display_name``
- bosses: banned floor indexes, difficulty curves, secret / Michael-summonable flags
- quests: every ``ChallengeRun`` in ``ChallengeRuns.ItemUnlocks`` order (quest number =
  index + 1), with forced / required character, starting items and upgrades, banned
  bosses and the ``MutuallyExclusiveChallengeTypes`` pairs
- bulk_unlocks: ``ItemsToUnlock`` / ``CharactersToUnlock`` per bulk unlock, the
  ``BaseGameBulkUnlocks`` / ``DLCBulkUnlocks`` order and the three exclusion-tag maps
- crown_rewards: ``Achievement`` crown rewards (item, crown level, character)
- scatter_pools: the ``ScatteredItemPools`` lists in source order, duplicates kept

Constructors that cannot run outside Unity (font helpers, scene refs) fall back to
parsing ``docs/game-research/_decompiled/dlc/<Type>.cs``; such rows carry
``"source": "decompile"``. ``_meta.failed`` must be empty.

Usage: ``python scripts/extract_run_catalog.py [DLL] [--out PATH]``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "game" / "run_catalog.json"
DECOMPILE = ROOT / "docs" / "game-research" / "_decompiled" / "dlc"
GAME_VERSION = "5.17"
DEFAULT_DLL = Path(
    r"C:\Program Files (x86)\Steam\steamapps\common\Cursed Words"
) / "Cursed Words_Data" / "Managed" / "Assembly-CSharp.dll"

PS = r"""
$asm = [System.Reflection.Assembly]::LoadFrom($DllPath)
$bf = [System.Reflection.BindingFlags]'Instance,Public,NonPublic'
$sf = [System.Reflection.BindingFlags]'Static,Public,NonPublic'

function EnumNames($list) {
    $names = @()
    if ($null -eq $list) { return ,$names }
    foreach ($v in $list) { if ($null -ne $v) { $names += $v.ToString() } }
    return ,$names
}
function IntList($list) {
    $out = @()
    if ($null -eq $list) { return ,$out }
    foreach ($v in $list) { $out += [int]$v }
    return ,$out
}
function TypeNames($list) {
    $out = @()
    if ($null -eq $list) { return ,$out }
    foreach ($v in $list) { if ($null -ne $v) { $out += $v.Name } }
    return ,$out
}
function ErrMsg($e) {
    $x = $e.Exception
    while ($null -ne $x.InnerException) { $x = $x.InnerException }
    return [string]$x.Message
}

$itemBase = $asm.GetType('Item')
$items = @()
foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $itemBase.IsAssignableFrom($_) -and $_ -ne $itemBase } | Sort-Object Name)) {
    $row = [ordered]@{ type = $t.Name; ok = $false }
    try {
        $i = [Activator]::CreateInstance($t)
        $comps = @()
        foreach ($c in $i.UpgradeableComponents) {
            $comps += [ordered]@{ level = [int]$c.Level; increment = [int]$c.GetLevelIncrement(); value = [int]$c.VariableValue }
        }
        $n = $comps.Count
        $slot = if ($n -eq 0) { 'stamp' } elseif ($n -eq 1) { 'sticker' } elseif ($n -eq 2) { 'pin' } else { 'other' }
        $row.name = [string]$i.Name
        $row.rarity = $i.Rarity.ToString()
        $row.cost = [int]$i.Cost
        $row.sell_cost = [int]$i.SellCost
        $row.slot = $slot
        $row.components = $comps
        $row.tags = EnumNames $i.Tags
        $row.dependency_tags = EnumNames $i.DependencyTags
        $row.function_tags = EnumNames $i.ItemFunctionTags
        $row.relevant_colours = EnumNames $i.RelevantColours
        $row.is_food = [bool]$i.IsFood
        $row.is_animal = [bool]$i.IsAnimal
        $row.selling_prevented = [bool]$i.IsSellingPrevented
        $row.archetype_exclusion_tags = EnumNames $i.ArchetypeExclusionTags
        $row.ban_in_colour_cash_mode = [bool]$i.BanInColourCashMode
        $row.sell_colour_cost = EnumNames $i.SellColourCost
        $row.enabler_items = TypeNames $i.EnablerItems
        $row.shop_advice_additional_tags = EnumNames $i.ShopAdviceAdditionalTags
        $row.people_count = [int]$i.PeopleCount
        $row.blacklisted_from_shop_recs = [bool]$i.IsBlacklistedFromShopRecommendations
        $row.costs_money_to_sell = [bool]$i.CostsMoneyToSell
        $row.ok = $true
    } catch {
        $row.error = ErrMsg $_
    }
    $items += $row
}

$charBase = $asm.GetType('Character')
$chars = @()
foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $_.IsSubclassOf($charBase) } | Sort-Object Name)) {
    $row = [ordered]@{ type = $t.Name; ok = $false }
    try {
        $c = [Activator]::CreateInstance($t)
        $row.name = [string]$charBase.GetField('_name', $bf).GetValue($c)
        $row.pin = if ($null -ne $c.CharacterItem) { $c.CharacterItem.GetType().Name } else { $null }
        $intro = @()
        foreach ($x in $charBase.GetField('_goodIntroItemTypes', $bf).GetValue($c)) { $intro += $x.Name }
        $row.intro_items = $intro
        $row.is_secret = [bool]$charBase.GetField('_isSecret', $bf).GetValue($c)
        $row.is_dlc = [bool]$charBase.GetField('_isDLC', $bf).GetValue($c)
        $beq = $charBase.GetField('_baseGameEquivalentCharacter', $bf).GetValue($c)
        $row.base_game_equivalent = if ($null -ne $beq) { $beq.Name } else { $null }
        $row.ok = $true
    } catch {
        $row.error = ErrMsg $_
    }
    $chars += $row
}

$bossBase = $asm.GetType('BossModifier')
$bosses = @()
foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $_.IsSubclassOf($bossBase) } | Sort-Object Name)) {
    $row = [ordered]@{ type = $t.Name; ok = $false }
    try {
        $b = [Activator]::CreateInstance($t)
        $row.name = [string]$b.Name
        $row.banned_floor_indexes = IntList $b.BannedFloorIndexes
        $row.difficulty_modifier = IntList $b.DifficultyModifier
        $row.difficulty_increase = IntList $b.DifficultyIncrease
        $row.is_secret_character = [bool]$b.IsSecretCharacter
        $row.can_be_summoned_by_michael = [bool]$b.CanBeSummonedByMichael
        $row.ok = $true
    } catch {
        $row.error = ErrMsg $_
    }
    $bosses += $row
}

$questBase = $asm.GetType('ChallengeRun')
$quests = @()
foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $_.IsSubclassOf($questBase) } | Sort-Object Name)) {
    $row = [ordered]@{ type = $t.Name; ok = $false }
    try {
        $q = [Activator]::CreateInstance($t)
        $row.name = [string]$q.ChallengeName
        $row.description = [string]$q.Description
        $row.elite = [bool]$q.EliteQuest
        $ch = $null
        try { $ch = $q.GetCharacter() } catch { $row.character_error = ErrMsg $_ }
        $row.character = if ($null -ne $ch) { $ch.GetType().Name } else { $null }
        $rq = $null
        try { $rq = $q.GetRequiredCharacterUnlock() } catch {}
        $row.required_character = if ($null -ne $rq) { $rq.GetType().Name } else { $null }
        $row.starting_items = TypeNames $q.GetStartingItems()
        $row.item_upgrades = IntList $q.GetItemUpgrades()
        $banned = [ordered]@{}
        foreach ($k in $q.BannedBossModifiers.Keys) { $banned[[string]$k] = TypeNames $q.BannedBossModifiers[$k] }
        $row.banned_bosses = $banned
        $row.ok = $true
    } catch {
        $row.error = ErrMsg $_
    }
    $quests += $row
}

$order = @()
$mutex = @()
try {
    $cr = $asm.GetType('ChallengeRuns')
    $unlocks = $cr.GetField('ItemUnlocks', $sf).GetValue($null)
    foreach ($kv in $unlocks.GetEnumerator()) {
        $order += [ordered]@{ quest = $kv.Key.Name; unlock_item = if ($null -ne $kv.Value) { $kv.Value.Name } else { $null } }
    }
    foreach ($p in $cr.GetField('MutuallyExclusiveChallengeTypes', $sf).GetValue($null)) {
        $mutex += [ordered]@{ a = $p.Item1.Name; b = $p.Item2.Name; allowed_chaotically = [bool]$p.Item3 }
    }
} catch { $questOrderError = ErrMsg $_ }

$bulk = [ordered]@{}
try {
    $bu = $asm.GetType('BulkUnlock')
    $rows = @()
    foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $_.IsSubclassOf($bu) } | Sort-Object Name)) {
        $row = [ordered]@{ type = $t.Name; ok = $false }
        try {
            $b = [Activator]::CreateInstance($t)
            $row.name = [string]$b.Name
            $row.items = TypeNames $b.ItemsToUnlock
            $row.bosses = TypeNames $b.BossModifiersToUnlock
            $row.quests = TypeNames $b.ChallengeRunsToUnlock
            $row.characters = TypeNames $b.CharactersToUnlock
            $row.only_character_unlock = [bool]$b.OnlyCharacterUnlock
            $row.ok = $true
        } catch { $row.error = ErrMsg $_ }
        $rows += $row
    }
    $bulk.rows = $rows
    $base = @(); foreach ($b in $bu.GetField('BaseGameBulkUnlocks', $sf).GetValue($null)) { $base += $b.GetType().Name }
    $dlc = @(); foreach ($b in $bu.GetField('DLCBulkUnlocks', $sf).GetValue($null)) { $dlc += $b.GetType().Name }
    $bulk.base_game = $base
    $bulk.dlc = $dlc
    foreach ($m in @('BulkUnlocksByExclusionTag', 'CharactersByExclusionTag', 'ChallengesByExclusionTag')) {
        $pairs = @()
        foreach ($kv in $bu.GetField($m, $sf).GetValue($null).GetEnumerator()) {
            $pairs += ,@($kv.Key.Name, $kv.Value.ToString())
        }
        $bulk[$m] = $pairs
    }
} catch { $bulk.error = ErrMsg $_ }

$achBase = $asm.GetType('Achievement')
$crowns = @()
foreach ($t in ($asm.GetTypes() | Where-Object { $_.IsClass -and -not $_.IsAbstract -and $_.IsSubclassOf($achBase) } | Sort-Object Name)) {
    $row = [ordered]@{ type = $t.Name; ok = $false }
    try {
        $a = [Activator]::CreateInstance($t)
        if (-not $a.IsCrownReward) { continue }
        $row.item = if ($null -ne $a.TypeOfItemUnlocked) { $a.TypeOfItemUnlocked.Name } else { $null }
        $row.crown = [int]$a.CrownRewardLevel
        $row.character = if ($null -ne $a.CrownRewardCharacter) { $a.CrownRewardCharacter.GetType().Name } else { $null }
        $row.ok = $true
    } catch { $row.error = ErrMsg $_ }
    $crowns += $row
}

[ordered]@{
    items = $items; characters = $chars; bosses = $bosses; quests = $quests;
    quest_order = $order; mutually_exclusive = $mutex; quest_order_error = $questOrderError;
    bulk_unlocks = $bulk; crown_rewards = $crowns
} | ConvertTo-Json -Depth 8
"""

_LIST_KEYS = {
    "components", "tags", "dependency_tags", "function_tags", "relevant_colours", "intro_items",
    "banned_floor_indexes", "difficulty_modifier", "difficulty_increase", "archetype_exclusion_tags",
    "sell_colour_cost", "enabler_items", "shop_advice_additional_tags", "starting_items",
    "item_upgrades", "items", "bosses", "quests", "characters",
}

# Plain names for the DLC characters (their ``_name`` carries font / colour tags; the
# in-game shorthand is "<base name> 2").
_DLC_DISPLAY = {
    "BonesTheDog2": "Bones the Dog 2", "Octacles2": "Octacles 2", "NinaNix2": "Nina Nix 2",
    "SamGambit2": "Sam Gambit 2", "HayleyBayles2": "Hayley Bayles 2", "WetDennis2": "Rodman 2",
    "NathaServo2": "Nat-H4 2", "SandySaguaro2": "Sandy Saguaro 2", "Spike2": "Cretaceous Meg 2",
    "SockHead2": "Human Boy 2", "PrismaticBean2": "Beans 2",
}
# Extra names people use (``player.resolve_character``; display names, class names and pins
# always resolve). DLC versions also take "<any base alias> 2".
_BASE_ALIASES = {
    "BonesTheDog": ["Bones"], "HayleyBayles": ["Hayley"], "NathaServo": ["Nat-H4", "Nat"], "NinaNix": ["Nina"],
    "Octacles": [], "PrismaticBean": ["Beans", "Prismatic Beans"], "SamGambit": ["Sam"], "SandySaguaro": ["Sandy"],
    "SockHead": ["Human Boy"], "Spike": ["Cretaceous Meg", "Meg"], "WetDennis": ["Rodman", "Carpman"],
}
_ALIASES = {**_BASE_ALIASES, **{f"{k}2": [f"{a} 2" for a in v] for k, v in _BASE_ALIASES.items()}}
_ALIASES["SockHead2"] = [*_ALIASES["SockHead2"], "Human Boy 3"]   # shown in game as "Human Boy" with a small 3
_ALIASES["Spike2"] = [*_ALIASES["Spike2"], "Meg (Cretaceous)"]
# Character.GetUnlockRequirementText (Character.cs:206-224).
_UNLOCK_QUEST = {
    "SandySaguaro2": "DLCSandyUnlock", "Spike2": "DLCMegUnlock",
    "SockHead2": "DLCHumanBoyUnlock", "PrismaticBean2": "DLCBeansUnlock",
}


# ----------------------------------------------------------------------------- decompile fallback

def _src(type_name: str) -> str:
    path = DECOMPILE / f"{type_name}.cs"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _ctor_body(src: str, type_name: str) -> str:
    """Body of the parameterless constructor ``public T()`` (brace-matched)."""
    m = re.search(rf"public\s+{re.escape(type_name)}\s*\(\s*\)\s*(?::\s*base\([^)]*\))?\s*\{{", src)
    if not m:
        return ""
    i, depth = m.end(), 1
    while i < len(src) and depth:
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
    return src[m.end():i - 1]


def _enum_list(body: str, field: str, enum: str) -> list[str]:
    m = re.search(rf"\b{field}\s*=\s*new List<{enum}>\s*\{{(.*?)\}}", body, re.S)
    if m:
        return re.findall(rf"{enum}\.(\w+)", m.group(1))
    return re.findall(rf"\b{field}\.Add\(\s*{enum}\.(\w+)\s*\)", body)


def _type_list(body: str, field: str) -> list[str]:
    m = re.search(rf"\b{field}\s*=\s*new List<Type>\s*\{{(.*?)\}}", body, re.S)
    return re.findall(r"typeof\((\w+)\)", m.group(1)) if m else []


def _scalar(body: str, field: str, default):
    m = re.search(rf"\b{field}\s*=\s*([^;]+);", body)
    if not m:
        return default
    raw = m.group(1).strip()
    if isinstance(default, bool):
        return raw == "true"
    if isinstance(default, int):
        try:
            return int(raw)
        except ValueError:
            return default
    if raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1]
    return raw


def item_from_decompile(type_name: str) -> dict | None:
    """Item row from the decompiled constructor (fields assigned there; others default)."""
    body = _ctor_body(_src(type_name), type_name)
    if not body:
        return None
    comps = [
        {"level": int(a), "increment": int(b), "value": int(c)}
        for a, b, c in re.findall(r"new UpgradeableComponent\(\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", body)
    ]
    n = len(comps)
    rarity = re.search(r"\bRarity\s*=\s*ItemRarity\.(\w+)", body)
    return {
        "name": _scalar(body, "Name", type_name),
        "rarity": rarity.group(1) if rarity else "Common",
        "cost": _scalar(body, "Cost", 0),
        "sell_cost": _scalar(body, "SellCost", 0),
        "slot": {0: "stamp", 1: "sticker", 2: "pin"}.get(n, "other"),
        "components": comps,
        "tags": _enum_list(body, "Tags", "ItemTag"),
        "dependency_tags": _enum_list(body, "DependencyTags", "ItemTag"),
        "function_tags": _enum_list(body, "ItemFunctionTags", "ItemFunctionTag"),
        "relevant_colours": _enum_list(body, "RelevantColours", "TileType"),
        "is_food": _scalar(body, "IsFood", False),
        "is_animal": _scalar(body, "IsAnimal", False),
        "selling_prevented": _scalar(body, "IsSellingPrevented", False),
        "archetype_exclusion_tags": _enum_list(body, "ArchetypeExclusionTags", "ArchetypeExclusionTag"),
        "ban_in_colour_cash_mode": _scalar(body, "BanInColourCashMode", False),
        "sell_colour_cost": _enum_list(body, "SellColourCost", "TileType"),
        "enabler_items": _type_list(body, "EnablerItems"),
        "shop_advice_additional_tags": _enum_list(body, "ShopAdviceAdditionalTags", "ItemTag"),
        "people_count": _scalar(body, "PeopleCount", 0),
        "blacklisted_from_shop_recs": _scalar(body, "IsBlacklistedFromShopRecommendations", False),
        "costs_money_to_sell": _scalar(body, "CostsMoneyToSell", False),
    }


def character_from_decompile(type_name: str) -> dict | None:
    """Character row from ``: base(name, ach, desc, new Pin(), art, ..., new List<Type>{...}, ...)``."""
    src = _src(type_name)
    m = re.search(rf"public\s+{re.escape(type_name)}\s*\(\s*\)\s*:\s*base\((.*?)\)\s*\{{", src, re.S)
    if not m:
        return None
    args = m.group(1)
    pin = re.search(r"\bnew (\w+)\(\)", args)
    intro = re.search(r"new List<Type>\s*\{(.*?)\}", args, re.S)
    base_eq = re.findall(r"typeof\((\w+)\)\)?\s*$", args.strip())
    name = re.match(r"\s*(\"(?:[^\"\\]|\\.)*\"(?:\s*\+\s*(?:\"(?:[^\"\\]|\\.)*\"|[\w.]+\(\"[^\"]*\"\)))*)", args)
    raw_name = ""
    if name:
        for lit, call in re.findall(r"\"((?:[^\"\\]|\\.)*)\"|(\w+\.GetFontTaggedString\(\"[^\"]*\"\))", name.group(1)):
            if call:
                sym = re.search(r"\(\"([^\"]*)\"\)", call).group(1)
                raw_name += f"<font=NotoSansSymbols2-Regular SDF>{sym}</font>"
            else:
                raw_name += lit
    return {
        "name": raw_name or type_name,
        "pin": pin.group(1) if pin else None,
        "intro_items": re.findall(r"typeof\((\w+)\)", intro.group(1)) if intro else [],
        "is_secret": bool(re.search(r"isSecret:\s*true", args)),
        "is_dlc": bool(re.search(r"isDLC:\s*true", args)),
        "base_game_equivalent": base_eq[0] if base_eq and re.search(r"isDLC:\s*true", args) else None,
    }


def crown_from_decompile(type_name: str) -> dict | None:
    body = _ctor_body(_src(type_name), type_name)
    if "IsCrownReward = true" not in body:
        return None
    item = re.search(r"TypeOfItemUnlocked\s*=\s*typeof\((\w+)\)", body)
    char = re.search(r"CrownRewardCharacter\s*=\s*new (\w+)\(\)", body)
    return {"item": item.group(1) if item else None, "crown": _scalar(body, "CrownRewardLevel", 0),
            "character": char.group(1) if char else None}


def scatter_pools_from_decompile() -> dict[str, list[str]]:
    """``ScatteredItemPools`` static lists in source order, duplicates kept."""
    src = _src("ScatteredItemPools")
    pools: dict[str, list[str]] = {}
    for m in re.finditer(r"public static List<Item> (\w+) = new List<Item>\s*\{(.*?)\};", src, re.S):
        pools[m.group(1)] = re.findall(r"new (\w+)\(\)", m.group(2))
    return pools


def plain_name(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", name or "")).strip()


# ----------------------------------------------------------------------------- assembly

def _list(value: object) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _pairs(value: object) -> list[list[str]]:
    rows = _list(value)
    if rows and not isinstance(rows[0], list):  # ConvertTo-Json flattens a single pair
        rows = [rows[i:i + 2] for i in range(0, len(rows), 2)]
    return [list(r) for r in rows]


def reflect(dll: Path) -> dict:
    ps_cmd = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        f"$DllPath = '{dll}'; [System.IO.Directory]::SetCurrentDirectory('{dll.parent}'); "
        + PS.strip()
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_cmd],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(proc.stderr or proc.stdout)
    return json.loads(proc.stdout)


def build(data: dict, dll: Path | None) -> dict:
    for section in ("items", "characters", "bosses", "quests", "crown_rewards"):
        rows = _list(data.get(section))
        for row in rows:
            for key in list(row):
                if key in _LIST_KEYS:
                    row[key] = _list(row[key])
        data[section] = rows

    # -- decompile fallback for constructors that need Unity ---------------------------
    for row in data["items"]:
        if not row.get("ok"):
            parsed = item_from_decompile(row["type"])
            if parsed is not None:
                row.update(parsed, ok=True, source="decompile")
    for row in data["characters"]:
        if not row.get("ok"):
            parsed = character_from_decompile(row["type"])
            if parsed is not None:
                row.update(parsed, ok=True, source="decompile")
    for row in data["crown_rewards"]:
        if not row.get("ok"):
            parsed = crown_from_decompile(row["type"])
            if parsed is not None:
                row.update(parsed, ok=True, source="decompile")
    for row in data["bosses"]:
        if not row.get("ok") and row["type"] == "MichaelBoss":
            # Never drafted: RunProgress appends Michael as the sole stage-6 boss.
            row.update({
                "name": "MichaelBoss", "banned_floor_indexes": [1, 2, 3, 4, 5],
                "difficulty_modifier": [0, 0, 0, 0, 0, 3, 4], "difficulty_increase": [0, 0, 0, 0, 0, 0, 1],
                "is_secret_character": False, "can_be_summoned_by_michael": False,
            }, ok=True, source="manual")

    # -- bulk unlocks / exclusion maps ------------------------------------------------
    bulk = data.get("bulk_unlocks") or {}
    bulk_rows = {r["type"]: r for r in _list(bulk.get("rows"))}
    for r in bulk_rows.values():
        for key in ("items", "bosses", "quests", "characters"):
            r[key] = _list(r.get(key))
    bulk_out = {
        "base_game": _list(bulk.get("base_game")),
        "dlc": _list(bulk.get("dlc")),
        "unlocks": bulk_rows,
        "by_exclusion_tag": dict(_pairs(bulk.get("BulkUnlocksByExclusionTag"))),
        "characters_by_exclusion_tag": dict(_pairs(bulk.get("CharactersByExclusionTag"))),
        "challenges_by_exclusion_tag": dict(_pairs(bulk.get("ChallengesByExclusionTag"))),
    }
    # Dict order matters for the archetype port; keep it as reflected (insertion order).
    bulk_out["by_exclusion_tag_order"] = [k for k, _ in _pairs(bulk.get("BulkUnlocksByExclusionTag"))]

    # -- characters -----------------------------------------------------------------
    dlc_order = ["BonesTheDog2", "Octacles2", "NinaNix2", "SamGambit2", "HayleyBayles2", "WetDennis2",
                 "NathaServo2", "SandySaguaro2", "Spike2", "SockHead2", "PrismaticBean2"]
    char_arch = bulk_out["characters_by_exclusion_tag"]
    base_names = {r["type"]: plain_name(r.get("name", "")) for r in data["characters"]}
    for row in data["characters"]:
        t = row["type"]
        row["is_dlc"] = bool(row.get("is_dlc"))
        row.setdefault("base_game_equivalent", None)
        row["dlc_unlock_order"] = dlc_order.index(t) if t in dlc_order else None
        row["unlock_quest"] = _UNLOCK_QUEST.get(t)
        row["archetype"] = char_arch.get(t)
        row["display_name"] = _DLC_DISPLAY.get(t) or base_names.get(t) or t
        row["aliases"] = _ALIASES.get(t, [])

    # -- quests ---------------------------------------------------------------------
    order = [r["quest"] for r in _list(data.get("quest_order"))]
    unlock_item = {r["quest"]: r.get("unlock_item") for r in _list(data.get("quest_order"))}
    mutex = [[r["a"], r["b"], bool(r["allowed_chaotically"])] for r in _list(data.get("mutually_exclusive"))]
    quests = []
    for row in data["quests"]:
        t = row["type"]
        row["number"] = order.index(t) + 1 if t in order else None
        row["unlock_item"] = unlock_item.get(t)
        banned = row.get("banned_bosses") or {}
        row["banned_bosses"] = {str(k): _list(v) for k, v in banned.items()} if isinstance(banned, dict) else {}
        row["mutually_exclusive"] = sorted(
            {b for a, b, _ in mutex if a == t} | {a for a, b, _ in mutex if b == t}
        )
        quests.append(row)
    quests.sort(key=lambda r: (r["number"] is None, r["number"] or 0, r["type"]))

    # -- crown rewards / is_dlc -------------------------------------------------------
    crowns = [r for r in data["crown_rewards"] if r.get("ok")]
    is_dlc_char = {r["type"]: r["is_dlc"] for r in data["characters"]}
    dlc_crown_items = {r["item"] for r in crowns if is_dlc_char.get(r.get("character"))}
    dlc_bulk_items = {i for b in bulk_out["dlc"] for i in bulk_rows.get(b, {}).get("items", [])}
    dlc_pins = {r["pin"] for r in data["characters"] if r["type"] in dlc_order}
    for section in ("items", "characters", "crown_rewards"):
        for row in data[section]:
            if row.get("source") == "decompile":
                row["reflect_error"] = row.pop("error", None)
    for row in data["items"]:
        # ItemPools.IsItemAvailableInNonDLC (ItemPools.cs:841-866)
        t = row["type"]
        row["is_dlc"] = t in dlc_bulk_items or t in dlc_crown_items or t in dlc_pins
        for key in _LIST_KEYS & set(row):
            row[key] = _list(row[key])

    failed = {s: [r["type"] for r in data[s] if not r.get("ok")]
              for s in ("items", "characters", "bosses", "quests")}
    failed["crown_rewards"] = [r["type"] for r in data["crown_rewards"] if not r.get("ok")]
    failed["bulk_unlocks"] = [t for t, r in bulk_rows.items() if not r.get("ok")]
    if bulk.get("error"):
        failed["bulk_unlocks"].append(f"error: {bulk['error']}")
    if data.get("quest_order_error"):
        failed["quests"].append(f"order error: {data['quest_order_error']}")
    failed = {k: v for k, v in failed.items() if v}

    meta = {
        "version": GAME_VERSION,
        "source": str(dll) if dll else None,
        "dll_sha256": hashlib.sha256(dll.read_bytes()).hexdigest() if dll and dll.is_file() else None,
        "counts": {s: len(data[s]) for s in ("items", "characters", "bosses")} | {"quests": len(quests)},
        "failed": failed,
    }
    return {
        "_meta": meta,
        "items": data["items"],
        "characters": data["characters"],
        "bosses": data["bosses"],
        "quests": quests,
        "quest_order": order,
        "mutually_exclusive": mutex,
        "bulk_unlocks": bulk_out,
        "crown_rewards": crowns,
        "dlc_character_unlock_order": dlc_order,
        "scatter_pools": scatter_pools_from_decompile(),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dll", nargs="?", type=Path, default=DEFAULT_DLL)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--raw", type=Path, help="also dump the raw reflection JSON here")
    args = ap.parse_args(argv)
    if not args.dll.is_file():
        print(f"Assembly not found: {args.dll}", file=sys.stderr)
        return 1
    try:
        data = reflect(args.dll)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.raw:
        args.raw.write_text(json.dumps(data, indent=1), encoding="utf-8")
    payload = build(data, args.dll)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {args.out}: {payload['_meta']['counts']}; failed: {payload['_meta']['failed']}")
    return 0 if not payload["_meta"]["failed"] else 2


if __name__ == "__main__":
    sys.exit(main())
