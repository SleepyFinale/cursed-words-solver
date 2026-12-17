# Run simulator: DLC port spec (v5.17)

Status 2026-12-14. Scoring, word validity and search for the DLC are ported (`engine/dlc_items.py`,
`engine/items.py`, `engine/dlc_rules.py`, `engine/dlc_search.py`). The full-run simulator
(`cursed_words_solver/sim/game/`, described in [sim-game.md](sim-game.md)) still models the
pre-DLC game. `data/game/run_catalog.json` is the pre-DLC 300-item reflection, with only
Honeypot patched by hand. This spec lists everything the simulator needs to play a DLC run end
to end. It then splits the work into five batches that own disjoint files.

Sources and conventions:

- `dlc/X.cs:N` means `docs/game-research/_decompiled/dlc/X.cs`, line N (v5.17, DLL 2026-12-08).
  `full/X.cs` is the pre-DLC dump. `dlc_v5_15/` holds v5.15. The v5.15 to v5.17 diff touches only
  Astronaut, Bagel, ChickenFoot, Duck, Honeypot, NaughtyList, Paintbrush, PowerOfLove, Scientist,
  PokerFace, Scissors, StampAlbum, GridUtilitySingleton (20 lines), ScatteredItemPools (10),
  Tile (5), EncounterController (4) and GameStatics (4).
- Python paths are relative to `cursed_words_solver/`.
- Scale of the change: 1,163 decompiled files against 792 before the DLC. 329 shared files changed.
  There are 520 `Item` subclasses (220 new), 11 new characters and 5 new quests. Boss classes are
  unchanged (20).
- The simulator's design rule still holds: the engine scores. The simulator owns everything else
  and exports melmod `game_state/1` through `sim/game/bridge.py`.

---

## 1. Gap summary

| Area | Pre-DLC simulator | Needed for the DLC | Batch |
|---|---|---|---|
| Catalog | 300 items, 11 characters, 20 bosses (`run_catalog.json`) | 520 items with archetype and DLC columns, 22 characters, quests, bulk-unlock maps | B1 |
| Characters | 11 base characters (`run.py:37`) | 11 DLC characters (`Character.cs:50-64`), each with a new pin and intro kit; Prismatic Bean 2 uses a colour-cash economy | B1, B3, B4, B5 |
| Quests | one `run.challenge` (`player.py:220`); 26 quests (`challenges.py:59`) | `ActiveChallenges` list (Build-a-Quest); 5 new quests; mutual exclusions | B1, B3 |
| Archetype exclusion | none | every run includes 7 of 12 archetypes; the excluded item classes leave the shop, the scatter pools and the curse glyphs (`RunProgress.cs:271-391`) | B1, B2, B4 |
| Tiles | 9 glyphs; no forever / lowercase / colour-cash flags (`core.py:95-96`) | 6 new glyphs (Wire, Dice, HyperCurse, Domino, Zodiac, Bracket), rotation, lowercase, forever, custom-bag and required tiles; new `GetValue` and curse types | B2 |
| Board generation | `gridgen.py` | custom-bag (forever) tiles seeded into grids, Moray Eel, Tolling Bell, a cactus check after each item, Mammoth, Ice Cube in the item loops, Containment Protocol required tiles, Key To The Basement cursed grids, the bracket / Hamburger scatter rule | B2 |
| Economy | money, piggy bank in save | colour-cash wallet, piggy bank in `RunProgress`, Boon of the Whale / Diving Mask targets, level-scaled `GetCost`, Department Store | B3, B4, B5 |
| Shop | `shop.py` | `ItemInStock` colour-cost RNG draws, a new tile generator, starter-item rule, DND Player, Whiskey, Salt Shaker / glitch colours, no foils for Human Boy 2, Bargain Hunter prices, `MakeRerollCheck` items, hippo upgrades by offer level, new sell effects | B4 |
| Encounter | `encounter.py` | word groups (`SubmittedWords`), wallet / upgrade / dice step effects, Badger, Bat, Capybara, reroll hooks, forever-tile lock-in, Strawberry Swirl / Rosette rewards | B3 |
| Item hooks | 143 classes in `items.py` | about 105 new classes with non-scoring hooks (97 `ApplyStartOfGridEffect`), 11 pins, about 25 changed old classes | B5 |
| Bosses / Michael | ported | small changes only (§2.10) | B3 |
| RL / features | vocabularies built from the catalog | new widths and new class ids, so **the policy must be retrained** (§2.13) | B1 |

---

## 2. Detailed spec

### 2.1 Regenerating `run_catalog.json` from v5.17

`scripts/extract_run_catalog.py` reflects `Assembly-CSharp.dll` in PowerShell (`PS`, lines 25-114)
and falls back to `_MANUAL` (lines 119-134) for constructors that need Unity.

Steps:

1. Run it against the v5.17 DLL (`DEFAULT_DLL`; check that the DLL timestamp is 2026-12-08).
   Delete the Honeypot hand patch.
2. **Skip `DeprecatedItem`.** `dlc/DeprecatedItem.cs` is a plain class, not an `Item`, so the
   `IsAssignableFrom(Item)` filter already drops the 29 deprecated types: zodiac signs, elements,
   Pistol, The243 and others. Compass, ShoshinshaMark and Sparkles left the deprecated list and are
   live items again. Check the item count: 520 non-abstract `Item` subclasses.
3. **Add item columns:**
   - `archetype_exclusion_tags` (`Item.ArchetypeExclusionTags`; only `[0]` is used, `RunProgress.cs:376-378`)
   - `ban_in_colour_cash_mode` (`Item.cs:83`)
   - `sell_colour_cost` (`Item.cs:27`; the padlocks set it, `dlc/StickerPadlock.cs`)
   - `enabler_items` and `shop_advice_additional_tags` (Advice port)
   - `people_count` (`Item.cs:61`)
   - `blacklisted_from_shop_recs`
   - `costs_money_to_sell` (today hard-coded at `items.py:96`)
   - `is_dlc` = `not ItemPools.IsItemAvailableInNonDLC(t)` (`dlc/ItemPools.cs:841-866`). Port the
     logic in Python from the `bulk_unlocks` section, the DLC crown rewards and the DLC character
     pins, so no Unity call is needed.
4. **Fix constructors that fail under reflection.** Constructors such as
   `Dice.GetFontTaggedString(...)` in `dlc/BonesTheDog2.cs:9` call into Unity fonts. Replace the
   hand-written `_MANUAL` table with a **decompile-source fallback**: parse the constructor in
   `_decompiled/dlc/<Type>.cs` for `Name`, `Rarity`, `Cost`, `SellCost`, `UpgradeableComponent(l,i,v)`,
   `Tags`, `DependencyTags`, `ItemFunctionTags`, `RelevantColours`, `ArchetypeExclusionTags`,
   `IsFood`, `IsAnimal` and `BanInColourCashMode`. Record `"source": "decompile"` on those rows.
   `meta.failed` must end up empty.
5. **Add character columns:** `is_dlc`, `base_game_equivalent` (`Character.cs:36-39, 276-279`),
   `dlc_unlock_order` (index in `DLCCharacterUnlockOrder`), `unlock_quest` (`Character.cs:206-224`:
   SandySaguaro2 is unlocked by DLCSandyUnlock, Spike2 by DLCMegUnlock, SockHead2 by
   DLCHumanBoyUnlock, PrismaticBean2 by DLCBeansUnlock), and `archetype` (from
   `BulkUnlock.CharactersByExclusionTag`, `dlc/BulkUnlock.cs:108-170`). Character `name` contains
   font tags (Dice glyphs): store a plain `display_name` too.
6. **Add sections:**
   - `quests`: all 31 `ChallengeRun` subclasses with character, required_character, starting_items,
     item_upgrades, elite, banned_bosses, the `ChallengeRuns.ItemUnlocks` order
     (`dlc/ChallengeRuns.cs:9-133`; the order gives the quest number) and `mutually_exclusive`
     (`dlc/ChallengeRuns.cs:264-337`). This replaces the hand-written
     `sim/game/challenges.py:59-87`. `scripts/extract_quest_types.py` already reflects
     `ChallengeRun`: extend that script, or merge its output.
   - `bulk_unlocks`: `ItemsToUnlock` per bulk unlock, the `BaseGameBulkUnlocks` / `DLCBulkUnlocks`
     membership (`dlc/BulkUnlock.cs:27-50`), and the three exclusion maps (`:52-176`).
   - `scatter_pools`: the 20 `ScatteredItemPools` lists (`dlc/ScatteredItemPools.cs:683-928`),
     **in source order with duplicates kept**. `GetRandomItem` draws from a `HashSet<Item>` of
     instances (`:930-964`), so a class listed in two pools appears twice. Today the simulator takes
     pools from `engine.item_data.POOLS`, which already has all 21 DLC pools; check them against
     this section.
7. Re-run `scripts/extract_tile_enums.py`. `GlyphType` gains 6 values (`dlc/GlyphType.cs`).
   `CurseType` gains Wire, Dice, Hyper, Domino, Bracket and Zodiac (`dlc/CurseType.cs`). `ItemTag`
   gains about 20 tags, including LowerCaseBuild, DiceBuild, DominoBuild, HyperCursedBuild,
   WireBuild, ZodiacMixedBuild/Specific, BracketsBuild, NegativeNumbersBuild, ForeverTileBuild and
   their generators.
8. Refresh `item_subclasses.json`, `pin_subclasses.json`, `stamp_subclasses.json` and
   `quest_taxonomy.json` with their `extract_*` scripts. They feed Advice metadata
   (`game_shop/metadata.py`).
9. Bump `_meta.version = "5.17"` and store the DLL SHA-256.

Consumers that key on the catalog: `sim/game/items.py:45` (`catalog_rows`),
`sim/game/player.py:65,91`, `sim/catalog.py:121`, `sim/game/pools.py:21` and
`sim/game/features.py:39` (`_vocab`, which feeds RL).

### 2.2 DLC characters

`Character.DLCCharacterUnlockOrder` (`Character.cs:50-64`). Pins and intro pools
(`_goodIntroItemTypes`) come from each `dlc/<Char>2.cs` constructor:

| Class | Display name | Base | Pin (2 components: `(level, increment, value)`) | Intro pool | Archetype |
|---|---|---|---|---|---|
| BonesTheDog2 | Bones the Dog (dice glyphs in name) | BonesTheDog | TennisBall `(1,1,1)/(1,1,1)`: scatters N dice; +M grid rerolls on grid 1 (`TennisBall.cs:41-67`) | SkiBoots, Strawberry, CricketBat, BadmintonRacket, BettingSlip | Dice |
| Octacles2 | | Octacles | EvilMonkey: scatters N hyper-curse tiles; N tiles act as wildcards | Bin, Dodo, Garlic, TemperTantrum, Chains, SkullAndCrossbones, SpiderWeb | Hypercurse |
| NinaNix2 | | NinaNix | Sparkles: scatters zodiac signs; tile draft of `TileToAdd1/2` (`Sparkles.cs:126-160`) | Horoscope, Sunrise, ManInTheMoon, Sunshine, Mage, PrayerBeads | Zodiac |
| SamGambit2 | | SamGambit | Tram `(1,1,1)/(1,6,6)`: scatters dominoes; consecutive dominoes +TS | BulletTrain, ChickenFoot, CrossedFlags, Tangerine, Tube, Taxi | Dominoes |
| HayleyBayles2 | | HayleyBayles | Thermometer: scatters small negative numbers; first tile ×TS | Duck, IceSkate, Placebo, PlummetingAnchor, Sloth, Razor | Numbers |
| WetDennis2 | Rodman 2 | WetDennis | MagnifyingGlass: scatters lowercase letters; alphabet letters +TS | Crayon, Peanuts | Lowercase |
| NathaServo2 | Nat-H4 2 | NathaServo | LightBulb `(1,1,1)/(1,8,8)`: wires next to the most common letters; powered wires +TS | NutAndBolt, Screwdriver, ElectricPlug, Saw | Wires |
| SandySaguaro2 | | SandySaguaro | Conifer `(1,1,1)/(1,3,3)`: start of encounter, gain N forever tiles; forever tiles +TS | Mammoth, ArtistsPalette, FerrisWheel | (none) |
| Spike2 | Cretaceous Meg 2 | Spike | NestingDolls `(1,1,2)/(1,2,2)`: scatters brackets; tiles inside brackets +TS | Bouquet, Dolphin, Taco, Popcorn, WiltedFlower | Brackets |
| SockHead2 | Human Boy 2 | SockHead | DepartmentStore `(1,1,1)/(1,0,20)`: shop stickers are offered up to level L; boss pin upgrade pays $20 | (empty) | (none) |
| PrismaticBean2 | Beans 2 | PrismaticBean | PrismaticCrystal `(1,1,3)/(1,1,5)`: scatters spectrum tiles; wallet holds up to N colours (§2.6) | FerrisWheel, Maracas, ArtistsPalette, GamePad | (none) |

Rules to port:

- **Character abilities live entirely in the pin.** These are item hooks (B5), except where a
  controller special-cases the pin:
  - `DepartmentStore`:
    - `GameStatics.GetMaxUpgradeCount` returns 0, so shop stickers are never upgrade offers
      (`dlc/GameStatics.cs:185-188`).
    - Each generated shop sticker gets `var[0]-1` upgrades (`dlc/ShopController.cs:595-603`).
    - The boss-reward pin upgrade pays `var[1]` dollars (`dlc/BossRewardController.cs:126, 176`).
  - `PrismaticCrystal`: a different currency everywhere (§2.6, §2.8).
  - SockHead2 never gets foils, but the RNG roll still happens (`dlc/ShopController.cs:542-543`).
  - PrismaticBean2:
    - `ExcludeItemsBasedOnCharacter` bans every `BanInColourCashMode` item (`RunProgress.cs:252-269`).
    - `ScatteredItemPools.GetRarityWeightedItem` filters the same items (`dlc/ScatteredItemPools.cs:1108`).
    - `Player.cs:552-555`: a guard in `ChangeMoney`; no money in colour-cash mode.
- **Unlocks.** The simulator stays "everything unlocked", so add all 11 classes to
  `run.DEFAULT_UNLOCKED` (`run.py:37`). The unlock rule is "beat the previous DLC character and
  the base equivalent", or the quest for the four characters above (`Character.cs:230-249`). It is
  needed only for secret-boss eligibility (§2.10) and for `CharacterSelect` parity.
- **Crowns.** `AscensionLevel` is unchanged. DLC characters use the same 0-7 crowns. Crown rewards
  of DLC characters (`ItemPools.PopulateDLCCrownRewards`, `dlc/ItemPools.cs:868-878`) matter only
  for `is_dlc`.
- `player.resolve_character` / `character_rows` (`player.py:64-90`) must resolve the new classes
  and the display names, with aliases such as "Bones 2" and "Rodman 2" (use in-game names, not
  class names, when talking to the user).

### 2.3 Run setup: quests, Build-a-Quest, archetype exclusion

Game order (`dlc/GameStatics.cs:431-470`, `InitialisePlayerForNewRun`):

1. `new Player`, then `SetCharacter`. `RunProgress(dlcDisabled)` is created (`Player.cs:47`).
2. With quests: `ActiveChallenges = types.Select(new)`, then `GetRandomBossDrafts()`, then
   `GetArchetypeExcludedItemTypes(char)`, then `PopulateInventoryFromChallenge()`. Without quests:
   set the ascension, then boss drafts, then archetypes.
3. Padlocks at crown ≥ 4 / 6, as before.

`EncounterController.Start` repeats this for quests started from the quest scene
(`dlc/EncounterController.cs:206-245`): character from `ChallengeRun.GetCharacterFromChallenges`,
which falls back to a random base character (`dlc/ChallengeRun.cs:53-62`); a `ColourSwap` special
case; archetypes at `:235`. For DLCBeansUnlock the character pin's colours are glitched (`:290-292`).

**Multiple quests (Build-a-Quest).**

- `RunProgress.ActiveChallenges` is a list, plus `MultiChallengeName` (`RunProgress.cs:12-14`).
- Replace `RunProgress.challenge` (`player.py:220`) with `active_challenges: list[ChallengeRun]`.
  Keep `challenge_is(name)` (`player.py:239`) as `any(...)`, so the 25 `.challenge` call sites keep
  working. Grep `\.challenge\b` in `sim/` and `rl/` and convert each site.
- Banned bosses are merged across quests (`GetBannedBossModifiers`, `RunProgress.cs:215-233`). Today
  the simulator reads one quest's bans (`player.py:321`).
- Starting items, upgrades and tiles are concatenated across quests (`Player.cs:250-298`):
  - Sudoku + TheBonesRound: tiles get one random suit.
  - Sudoku + TwoWrongs: tiles become Void.
  - Sudoku + Chromaphilia: tiles become a random Red or Blue.
  - Keep at most 5 tiles.
- Incompatible pairs: `MutuallyExclusiveChallengeTypes` (`ChallengeRuns.cs:264-337`) and
  `GetIncompatibleChallenges` (`:354`), which also counts sticker / stamp slot overflow. Use them to
  validate `RunConfig`.
- `RunConfig.challenge: str | None` becomes `challenges: tuple[str, ...]`, with a backward-compatible
  property. Also change `importer.apply_run` (`importer.py:195-202`, reads `run.challenges[]`, as
  `game_state.py:299` already does) and `bridge.run_state` (`bridge.py:85-86`, export
  `challenges: [{class}]` plus `challenge` for the first one).
- Every `Challenge == null` check became `ActiveChallenges.Count == 0`. That includes secret bosses
  (`RunProgress.cs:652`), Embargo (`dlc/EncounterController.cs:1753`), the speedrun checks and the
  FlashyFountainPen pink rule below.

**New quests** (`ChallengeRuns.ItemUnlocks`, `dlc/ChallengeRuns.cs:113-132`; no item unlocks):

| Class | Name | Rules |
|---|---|---|
| CursedClubhouseChallenge | Key To The Basement | Required character Octacles (not forced). Every basic-grid tile is `Tile.RandomlyCurseTile(t, allowItems: true)` (`GridUtilitySingleton.cs:141-144`) |
| DLCSandyUnlock | Prickly Customer | Forced SandySaguaro. Starts with EfficientRecycler, Eraser and NewEruptingVolcano at level 0 upgrades (`dlc/DLCSandyUnlock.cs`). No other rule code |
| DLCMegUnlock | Bargain Hunter | Forced Spike. `CurrentPurchasePrice` starts at 0. `Item.GetCost` uses it instead of `Cost` (`Item.cs:409-413`) and each buy adds 5 (`ShopController.cs:990-993, 1115-1118`) |
| DLCHumanBoyUnlock | Containment Protocol | Forced SockHead. Bans MaxWordLength at floor indexes 1-4 (0-based: floors 2-5). Each grid marks radioactive `RequiredTiles` (`GridUtilitySingleton.cs:807-826`). Words must use all of them (`TileSelectionManager.cs:538`; the engine already implements this as `required`). Rack tiles cannot replace them (`Tile.cs:1660`) |
| DLCBeansUnlock | Oops All Glitch! | Forced PrismaticBean. Every item's colours are glitched on acquire and in the shop (`Item.cs:257-259`, `ShopController.cs:431,585,613,675,695,775`). ExtraVoids scatters Glitch (`RunProgress.cs:181-195`). The pin's colours are glitched at start |

Also update `rl/obs.py:67` `QUEST_RULES` for these quests.

**Archetype exclusion.** This is on by default: `GameStatics.IsExcludingArchetypes = true`
(`dlc/GameStatics.cs:41`). Port `RunProgress.GetArchetypeExcludedItemTypes` (`RunProgress.cs:271-391`)
exactly, RNG included, into a new `sim/game/archetypes.py`.

- **Unlocked archetypes.** These are the distinct tags of the unlocked bulk unlocks. With
  everything unlocked there are 12: Rainbow, Numbers, Chess, Cards, Cursed, Lowercase, Dominoes,
  Dice, Wires, Zodiac, Hypercurse, Brackets. `num = 7` archetypes are included. If 7 ≥ unlocked,
  nothing is excluded.
- **Forced includes:** the character's archetype (`CharactersByExclusionTag`), each quest's
  archetype (`ChallengesByExclusionTag`: Sudoku maps to Numbers), Cursed and Rainbow.
- Then `while list2.Count > count-2` draw random archetypes from {Chess, Dice, Numbers, Zodiac},
  so at most 2 of those 4 are excluded. Fill up to 7 with `Utilities.GetRandom`, using the
  Dice/Dominoes pairing rule (`:333-352`).
- Exclusion removes every item whose `ArchetypeExclusionTags[0]` is an excluded tag. Store
  `run.archetype_excluded_types` (set) and `run.excluded_archetypes` (list).
- Consumers:
  - shop blacklists (`ShopController.cs:569, 660`)
  - scattered pools (`ScatteredItemPools.cs:954-963`)
  - `Tile.RestrictGlyphTypesToIncludedArchetypes` (`Tile.cs:1561`), used by `RandomlyCurseTile` /
    `EasyRandomlyCurseTile`
  - the lowercase shop tile (`ShopController.cs:753`)
  - RAM's draft blacklist (`dlc/RandomAccessMemory.cs`)
- Selling **MouseTrap** calls `IncludeAllArchetypes` (`InventoryVisualController.cs:819-822`).
- `RunConfig` gets `exclude_archetypes: bool = True`. Set it to False for parity tests with old
  captures. Export to `game_state`: `run.excluded_archetypes` (check what the melmod version exports).

### 2.4 Tiles (`sim/game/core.py`)

New fields (`Tile.cs` field diff):

- `IsForeverTile`, `IsCustomBagTile`
- `Rotation`, `DisplayedRotation`
- `IsLowerCase`
- `HasCactusBonus` / `CactusBonus` (now per tile; `MakeCactusCheck` sets them)
- `IsColourCash`
- `IsRequiredTile`

DLC glyphs keep their face in `Letter` (a symbol string). Port the setters:

- `SetDice`, `SetDomino`, `SetZodiacSymbol`, `SetBracket` (`:406-428`)
- `SetRandomDomino` and `SetRandomDice` (`:430-440`). `SetRandomDice` draws `Range(1,7)` and maps
  through `Dice.DiceCharacters`.
- `SetHyperCurse` / `SetRandomHyperCurse` (`:451-470`), picking from
  `HyperCurse.SelectedHyperCurseSymbols` (20 symbols, `dlc/HyperCurse.cs`)
- `SetWire` / `GetWire` (`:472-480`)
- `SetToBeLowerCase` (`:930`)
- `SetIsForeverTile` / `SetIsCustomBagTile` (`:951-965`)
- `GetCopy` / `SetAsCopy` now copy the new fields (`:138-200`)

Add `sim/game/glyphs.py` with the static tables and pickers: `dlc/Dice.cs`, `Dominoes.cs:7-165`
(`GetRandomDomino`, `...WithSpecificSide`, `...DoubleDomino`), `Wires.cs:82`, `Zodiac.cs:7-200`
(elements, `GetRandomSymbol`, `GetRandomSymbolFromElement`, `CycleElement`) and `Brackets.cs`.
Reuse the symbol constants already in `engine/model.py:44-50` / `engine/dlc_items.py:60` rather
than retyping them. The symbols must match the engine's decoders exactly (`domino_values`,
`zodiac_element`).

`Tile.GetValue` (`Tile.cs:746-857`), changes from `core.Tile.get_value` (`core.py:403`):

- **EmptyPlate** held: every tile is 0.
- **GoldenEagle**: tiles of its colour are worth money × (var/2+1). Under PrismaticCrystal it uses
  `ColourCash.Count` instead.
- Gold under PrismaticCrystal is `ColourCash.Count`.
- Dice: pip value. Domino: pip count. Zodiac, Wire and Currency: 0.
- Lowercase letters score `GetLetterValue(GetStringRepresentation(forWordValidity))`. Check what the
  lowercase string representation scores (`Alphabet.cs` changes; `GetLetterByBaseValue`).
- Cactus uses the per-tile `CactusBonus` when `HasCactusBonus`.

This matters because the engine takes `value` from the export (`engine/model.py:183`), so a wrong
`get_value` is a wrong score.

Curse rules:

- `IsCursed(wordTiles)` (`:1292`) now takes the word for the wobbly check.
- `GetCurseTypes` (`:1309-1347`) adds the 6 DLC curse types.
- `RandomlyCurseTile` (`:1380-1500`):
  - The glyph list is Blank, Currency, plus Chess / Number+Fraction / Dice / Domino / Wire /
    Zodiac / Bracket for each unlocked bulk unlock, plus ScatteredItem if allowed.
  - The list passes through `RestrictGlyphTypesToIncludedArchetypes` before the pick.
  - With NegativeNumbersUnlock, numbers are drawn from ±1..9; otherwise `Range(1,9)`, i.e. 1-8.
  - The Cards 1-in-10 Joker / suit roll comes first and is skipped if Cards is excluded.
  - Port the dictionary order exactly: it is RNG-relevant.
- New `EasyRandomlyCurseTile` (`:1503-1559`).
- `IsConsumableTileReplacementAllowed` (`:1650`).

`to_game_state_tile` (`core.py:696`):

- Emit flags `lowercase`, `forever`, `custom_bag`, `colour_cash`, `required` and `rotation`.
- Emit the DLC glyph names (`Wire`, `Dice`, `HyperCurse`, `Domino`, `Zodiac`, `Bracket`) with
  `letter` = symbol. `engine/model.py:485-540` reads exactly these.
- `GAME_GLYPH_NAMES` (`core.py:97`) gains the 6 glyphs. Glyph strings must equal `engine.model.G_*`.

### 2.5 Board generation (`sim/game/gridgen.py`, `grid_util.py`)

`GenerateBasicGridData` (`GridUtilitySingleton.cs:42-248`), compared with `gridgen.generate_basic_grid`
(`gridgen.py:21`):

- **Custom bag (forever) tiles.** Before letters are drawn, each grid slot independently takes a
  copy of a random `RunProgress.CustomBagTiles` tile with probability
  `n/(60+n)`. Here n is the remaining bag size, doubled with **AntiqueClock**;
  `GameStatics.CustomBagTileBaseDenominatorChance = 60` (`GameStatics.cs:55`). The array is then
  `Player.Shuffle`d (`:63-91`). The draw order is RNG-critical: one `Range(0f,1f)` per slot until
  the bag empties.
- `CursedClubhouseChallenge` cursed grids (`:141-144`).
- **BoonOfTheMorayEel** marks `EatenCoordinates` as destroyed (`:164-174`).
- **TollingBell.IncrementBonus** runs once per custom-bag tile on the grid (`:210-223`).
- `isAccidentallyGlitchingGrid` is tutorial only; skip it.

`MakeStartOfGridItemAdjustments` (`:250-509`), compared with `_apply_items` / `item_adjustments`
(`gridgen.py:84-150`):

- Containers now include **IceCube.FrozenItem**. It gets Overhand and Human Boy repeats as items do
  (`:319-358`, `:441-480`).
- `MakeCactusCheck` (`:511-532`) runs after **every** item application, both ordinary and
  `FinalStartOfGridEffect`. It assigns `CactusBonus = ++CactusGrowthLevel` (+2 with a cactus
  Saguaro Seedling) to each new cactus tile. Today the simulator grows cactus once
  (`_grow_cactus`, `gridgen.py:122`). Move it to per item.
- Each item's start-of-grid hook is wrapped by `ApplyStartOfGridEffect` (`:534-571`). For each
  **Mammoth**, every tile changed by the hook (type / srep / suit / lowercase changed, not already
  forever) becomes forever with probability var% (`Range(0,100) < var`, at most one success per
  tile). This needs a cheap before/after snapshot of (type, srep, suit, lowercase) per slot.
- Containment Protocol `RequiredTiles` (`:807-826`, inside `MakeStartOfGridChallengeAdjustments`).
- `GetTileForItemScatter` (`:1486-1700`, compared with `grid_util.tile_for_item_scatter:109`) adds
  `isOpenBracket` and **Hamburger**, which prefers letters adjacent to closing / opening brackets,
  with Saxophone combinations. The existing Saxophone / Magnet tiers are unchanged.
- New helpers used by item hooks: `GetTilesAtKnightMoves` (`:1404`), `GetEdgeTiles` (`:1467`),
  `GetCentreTile` (`:1474`), `FilterInvalidDominoEntries` / `GetValidDominoExits` (`:1047-1330`;
  domino placement rules for Bullet Train and others).
- After generation, any new tile colour is added to `AvailableColours` (`:26-30`, unchanged).

`BoardGenVizInfo.RerollsChange`, used by TennisBall, Yoyo, Wheel and SlotMachine
(`EncounterController.cs:1075-1077`), and `money_change` go on `GenCtx` (`grid_util.py:36`).

### 2.6 Player / RunProgress economy (`sim/game/player.py`)

- **Colour cash (PrismaticCrystal).**
  - `Player.ColourCash: List<TileType>` (`Player.cs:29`).
  - `AddToColourCash` (`:583-630`): keep non-Normal types, capped at pin `var[1]`.
  - `SubtractFromColourCash` (`:632-658`): match each price colour; `Normal` in the price takes
    the last wallet entry.
  - `CanAffordColourCashPurchase` (`:660-687`).
  - Encounter steps add colours from submitted non-Normal tiles
    (`ScoreCalculation.GetColourCashFromTiles`, `dlc/ScoreCalculation.cs:294-310`).
  - Fox / Steals Money removes one wallet colour per word (`ScoreCalculation.cs:177`).
  - Rerolls cost one wallet entry (§2.8).
  - Export `player.colour_cash`; the engine reads it (`engine/calc.py:572, 773`).
- **Piggy bank.** It moved from SaveManager to `RunProgress.PiggyBankMoneySaved`
  (`RunProgress.cs:710-726`). At EncounterFirst the player gets 2× the saved amount, which then
  resets. The stage-1 reset is gone (`EncounterController.cs:302-306`). This matches
  `encounter.py:150-156` once the `stage == 1` branch is dropped.
- **Item add** (`Player.AddItemToInventory`, `Item.cs:232-270` colour handling):
  - BoonOfTheFox copies `MoneyStolen` from the held copy.
  - SaltShaker bleaches the new item's colours; DLCBeansUnlock glitches them.
  - A duplicate class copies the held item's `RelevantColours`.
- **Containers.** `GetAllItems` / `GetUnpackedItemsOfType` / `GetAllItemsIncludingNested` include
  `IceCube.FrozenItem` (`Player.cs:134-141, 215-223`). Update `player.all_items` /
  `unpacked_of` (`player.py:469-540`).
- **`GetEmptyTileSlots`** (`Player.cs:540`): 5 or 10 slots with Stadium.
- **`GetMaxUpgradeCount`** (`GameStatics.cs:178-204`): hippo button 99,999,999; DepartmentStore 0;
  then as before. Update `player.max_upgrade_count` (`player.py:544`).
- **Build synergy tags** (`Player.cs:732-742, 777-787`) gain the 10 DLC build tags. Update
  `BUILD_SYNERGY_TAGS` (`player.py:18`).
- **Encounter target** (`RunProgress.GetEncounterTarget`, `RunProgress.cs:570-630`):
  - DivingMask is now multiplicative per mask, `×(100-var)/100`, over all items including
    RAM / Snapshot / Frankenstein / IceCube nesting.
  - **BoonOfTheWhale ×2.**
  - The old `num2 <= 0 → 1` clamp was removed. Re-port `encounter_target` (`player.py:273-290`)
    keeping float32.
- `RunProgress.ForeverTiles` / `CustomBagTiles` lists (`RunProgress.cs:34-36`).
  `CustomBagTiles.Clear()` happens only on the Michael grid (`EncounterController.cs:642`).
  Otherwise the bag persists for the whole run.
- `RunProgress.IsFirstShop()` (`:449`).

### 2.7 Encounter controller (`sim/game/encounter.py`)

- **Grid count:** `_totalGridsPerRound` drops by 1 per **BoonOfTheBadger** (`EncounterController.cs:437-441`).
- **Grid size:** **BoonOfTheBat** adds 3 SmallGrid reductions, or −2 × −2 without SmallGrid
  (`:1312-1343`, `dlc/SmallGrid.cs:28`). Update `grid_dims` (`encounter.py:126`).
- **Reroll hooks** (`GenerateGrid` with `isReroll`, `:1397-1446`). Update `reroll` (`encounter.py:286`).
  - YinYang stores the pip count of dice and dominoes.
  - Racehorse adds dice pips to `AccumulatedValue` while `RemainingRerolls > 0`.
  - Yoyo `MakeRerollCheck` has a 1% chance to lose all money.
- **Capybara:** RandomiseItemOrder uses stamps too when BoonOfTheCapybara is held. Without the
  boss, BoonOfTheCapybara alone randomises with stamps (`:1552-1557`, `encounter.py:418-420`).
- **Submit takes word groups.** `SubmitWord(tiles, SubmittedWords)` (`:1536`; `dlc/SubmittedWords.cs`:
  Words + WordTiles, LowercaseWords + LowercaseWordTiles). `Encounter.submit(path, words)`
  (`encounter.py:403`) must accept and pass the engine's `groups`. `EnginePlan.score(..., words=,
  groups=)` is in `engine/calc.py:1010-1060` and `dlc_search.py:794`. Carry the groups in
  `agent.Candidates` and in `HistoricWord` (the `HistoricWord` constructor takes `submittedWords`;
  the export field is `historic_words`).
- **Step side effects** (`DisplayScoreSteps`, `:2468-2560`). `_apply_step_effects`
  (`encounter.py:461`) needs, besides the final `Money`:
  - `WalletColoursToRemove` / `WalletColoursToAdd`: colour cash.
  - `ItemTypeToUpgrade`: WheelOfFortune upgrades a random sticker class (`dlc/WheelOfFortune.cs:40-61`).
  - `IsShowingDiceRoll` / `DiceRollInfo`: BadmintonRacket, BettingSlip, Casino, CricketBat,
    HoleInOne and WheelOfFortune roll dice. In the simulator, rolls must be **sampled from the sim
    RNG**, not taken at the engine's expected value (`plan.rng`, see the dlc-port memory). Money
    from Casino and similar comes back through `steps[-1].money`.
  - `ItemTypeToAddToInventory`: Microphone, as today.
  - The engine `Step` (`engine/state.py:21-34`) has none of these fields. B3 adds them (§2.12).
- **Forever-tile lock-in** (`ShowScoreCalculation`, `:2258-2268`): each submitted tile with
  `IsForeverTile` copies into `CustomBagTiles` (`forever=False`, `custom_bag=True`).
- **Rewards** (`TryGoToNextGrid`, `:1770-1840`). Update the payout block in `_try_next_grid`
  (`encounter.py:575-633`).
  - Unused grids pay ×4 instead of ×2 with BoonOfTheBadger.
  - **StrawberrySwirl** pays `_rerollsForEncounter` per copy when rerolls remain.
  - **Rosette** pays the max sticker level per copy.
  - Dragon interest is unchanged.
  - The ≥30 earnings achievement counts these.
- **Piggy bank:** §2.6. **Embargo** uses `ActiveChallenges` (`:1753`).
- **FlashyFountainPen:** "pink" now counts during quests too (`dlc/FlashyFountainPen.cs`). Remove the
  `run.challenge is not None` break at `encounter.py:541`.
- **Rollercoaster:** the 1-in-10 roll now also requires a non-LeftHumanHand sticker
  (`dlc/Rollercoaster.cs`; `rollercoaster_check`, `encounter.py:664`).
- **Sell during an encounter:** §2.8 (shared `sell_item`).
- **Nondeterministic display** now also covers Horoscope and Medallion (`:1042`). The engine flags
  these.

### 2.8 Shop (`sim/game/shop.py`, `pools.py`)

`GenerateGoodsInStock` (`ShopController.cs:344-513`), compared with `Shop._generate` (`shop.py:231`):

- **DND Player first:** on a non-reroll entry, each DNDPlayer costs $3 and fills every empty rack
  slot with `SetRandomDice` tiles. There is a dummy `Range(1,7)` before each `SetRandomDice`
  (`:354-373`).
- **Starter item:** the old "first shop, character never won" rule is gone. At stage 1 ShopOne
  (non-reroll), `indexForCharacterItem = Range(0,4)` (`:375-379`). That slot gets
  `ItemPools.GetCharaterStarterItem(char, blacklist)` (`ItemPools.cs:350-359`), skipped under
  Masochist / InTheBeginning. The blacklist is maxed stickers, current stock and frozen stock. It
  is not marked first-discount. It goes through ColourSwap / SaltShaker / Glitch, falling back to a
  build-biased sticker. Delete `character_never_won` (`run.py`) or keep it as a no-op.
- `GenerateStickerInStock` (`:534-644`):
  - The foil roll always draws `Range(0,100)`; SockHead2 never gets foil.
  - The blacklist adds `ArchetypeExcludedItemTypes`.
  - Colour modifiers in order: ColourSwap/CanOfBeans randomise, then **SaltShaker bleach**
    (`Item.BleachRelevantColours`, `Item.cs:596`), then **DLCBeans glitch** (`Item.cs:651`).
  - DepartmentStore pre-upgrades the offer (`:595-603`).
- `GenerateStampInStock` (`:645-717`): the `Challenge != null → CoinPurse` ban is **removed**, and
  the archetype blacklist added.
- **`ItemInStock` construction draws RNG** (`dlc/ItemInStock.cs:20-99`). Every new offer calls
  `GetColourCost()`, which draws 2-4 `Random.Range(0,10)` (by base `Cost` bands ≤11 / ≤14 / ≤18 /
  ≤20 / ≤25 / more). This happens **for every character**, so it shifts the RNG stream of all DLC
  runs. Port it into `ItemInStock.__init__` (`shop.py:27`).
- **Prices.** `Item.GetCost` (`Item.cs:407-468`):
  - base = `Cost`, or the DLCMeg `CurrentPurchasePrice`
  - stickers: `base + (level-1)*((base+1)/2)`
  - minus Discount, floored at 0
  - over all items including nested: Avocado ×2, NorthernCardinal −4 ("red" in the description),
    Blessing = 10, **BoonOfTheWhale /2**
  - The current port is at `items.py:172`.
- **Tiles in stock** (`:718-762`): a new generator, `GetShopWeightedRandomTile`.
  - `cursed = Range(0,4)==0`. If SamGambit is unlocked: `Range(0,4)<=2`. Else if Hayley is
    unlocked: `Range(0,2)==0`. With everything unlocked, both draws happen and the 75% rule decides.
  - Cursed: `RandomlyCurseTile(no items)` and a weighted tile type.
  - Otherwise: a weighted letter, a 25% chance of lowercase (`Range(0,4)==0`) unless Lowercase is
    excluded, and a weighted coloured type.
  - The old glyph weight table `CONSUMABLE_GLYPHS` (`shop.py:23`) is obsolete.
  - **Whiskey** makes stock tiles (including Delivery Truck item tiles) forever (`:720, :779`).
  - `TileInStock.GetPrice` is 1 with **FallingLeaf** (unchanged). `GetColourCost` is `[Normal]`.
- **Buying** (`OnItemBuyButtonClicked` `:805`, `BuyStamp` `:972`, `BuySticker` `:1037`, `BuyTile` `:1218`):
  - Affordability is `CanAffordColourCashPurchase(ColourCost)` under PrismaticCrystal.
  - Payment is `SubtractFromColourCash` then `InvestColourCashInItem`; otherwise money as before.
  - Set `item.IsPurchaseFromCurrentShop = true`.
  - DLCMeg `CurrentPurchasePrice += 5` per buy.
  - Upgrade-by-purchase applies the offer's **level** in upgrades (`:1091-1103`). An offered L3
    sticker gives +3 levels. This also covers the hippo path, which uses `GetMaxUpgradeCount(...,
    isHippoUpgrade)`.
- **Restock** (`:1350-1415`):
  - Under PrismaticCrystal it costs one wallet entry (`SubtractFromColourCash([Normal])`) and is
    allowed while the wallet is not empty.
  - Before paying, every frozen ManInTheMoon / Zoologist / NorthWind (stickers) and MoonRock /
    Tsukimi / NightLife (stamps) runs `MakeRerollCheck`. The same loop runs after a buy (`:858-889`)
    and after a hippo feed (`:1308-1339`).
- **Leave** (`:1486-1489`): clears `IsPurchaseFromCurrentShop`. **Receipt**'s sell bonus skips
  items bought in the current shop (`Item.cs:367`).
- **Sell flow** (`InventoryVisualController.OnItemSellButtonClicked`, `:655-845`), compared with
  `shop.sell_item` (`shop.py:48-118`):
  - `BoonOfTheHyena.ItemsSold++` for each held copy, even for PlayingFavourites-inert sells.
  - An IceCube sells as its `FrozenItem` for the effect checks (MysteryGift, SewingNeedle, ...).
  - **Elevator** `SellCheck` upgrades a random non-LeftHumanHand sticker (`dlc/Elevator.cs:21-36`).
  - **MouseTrap** includes all archetypes.
  - Colour-cash mode: selling refunds `GetColourCashSellValue()`, i.e. half of `ColoursInvested`,
    in order (`Item.cs:388-405`). Padlocks cost `SellColourCost` (`:828-837`).
- **Pools** (`ItemPools.cs`), compared with `pools.py`:
  - `GetNonMaxUpgradeSticker` no longer returns null when fewer than 5 stickers are held
    (`:742-770`). Remove the guard at `pools.py:162-163`.
  - The rarity variant also uses the `(6-n)*5+5` upgrade roll (`:470`). `pools.py:194` uses 10 when
    a rarity is given, which is wrong now.
  - Generator rolls fall through when nothing matches (`:433-438`, `:517-522`, `:580-585`, `:643-648`).
    Today `pools.py:206` returns the `_with_tag` result even if it is None.
  - With DLC enabled the item set is unchanged (`IsItemAvailableInNonDLC` is used only when the
    DLC is disabled). Add `RunConfig.dlc_disabled` for completeness.
- **Scattered items** (`ScatteredItemPools.cs:930-1137`), compared with `random_scattered_item`
  (`items.py:308`):
  - `_POOL_ORDER` (`items.py:275`) must list all 20 pools in source order. ScoreInversion and the
    8 DLC pools are missing.
  - Apply the archetype exclusion and the PrismaticBean2 `BanInColourCashMode` filter in
    `GetRarityWeightedItem`.
  - New pickers: `GetRandomDominoBuildItem`, Dice, Hypercurse, Wire (with a blacklist), Mixed /
    Specific Zodiac, Brackets.

### 2.9 Item hooks (`sim/game/items.py` and the new `sim/game/items_dlc.py`)

**Base class** (`Item.cs`):

- New fields: `SellColourCost`, `IsPurchaseFromCurrentShop`, `ArchetypeExclusionTags`,
  `ColoursInvested`, `DefinedColourCashSellValue`, `PeopleCount`, `BanInColourCashMode`,
  `ContainingIceCube`.
- New methods: `CreateIndependentCopy` (deep copy, used by IceCube), `InvestColourCashInItem`,
  `GetColourCashSellValue`, `RandomisePrice` (`Range(5, 2p-4)`), `BleachRelevantColours`,
  `GlitchRelevantColours`.
- `GetCost` as in §2.8.
- `Item.ApplyItemToScore` now returns several steps (scoring side only, already in the engine).

**New classes.** Appendix A lists all 220 with their hooks. Totals:

- 97 `ApplyStartOfGridEffect` (scatters: dice, dominoes, wires, zodiac, brackets, hyper curse,
  lowercase, negative numbers, forever tiles)
- 8 `StartOfEncounterSetUp`: BoonOfTheBat, BoonOfTheMorayEel, IceCube, Paintbrush, Racehorse,
  Sparkles, TennisBall, Yoyo
- 1 `FinalStartOfGridEffect`: YinYang
- 5 `Upgrade` overrides: Conifer, DepartmentStore, LightBulb, PrismaticCrystal, Sparkles
- 7 `MakeRerollCheck`: ManInTheMoon, Zoologist, NorthWind, MoonRock, Tsukimi, NightLife, Yoyo
- `SellCheck`: Elevator
- tile-draft helpers: Sparkles `PopulateNextTileDraft`

106 classes are scoring-only. They need only catalog rows plus whatever counter fields the engine
reads.

**Engine-read fields** must be kept under the game names, because `items.to_state()["fields"]`
feeds `item_states`:

> `engine/dlc_items.py` `_fld` / `_element_field` read: AccumulatedValue, Broken, ChosenElement,
> ChosenElement1, ChosenElement2, ColoursRemoved, Count, EmptyPairsSubmitted, ForeverTilesUsed,
> ItemsSold, MoneyStolen, Multiplier, Reduction, RequiredSigns, Score, StoredWireCount, TilesEaten,
> WobblyCount, WordScoreBonus, WordsSubmitted, _chosenElement, _chosenHoroscope, _targetNumber.

The engine writes per-submit values back through `final_states` (`encounter.py:481-487`). The
simulator must set the ones that change outside scoring:

- start-of-grid choices (ChosenElement, _chosenHoroscope, RequiredSigns, _targetNumber)
- sells (ItemsSold)
- Fox (MoneyStolen)
- reroll hooks (AccumulatedValue, PreviousPipCount)
- Moray Eel (`EatenCoordinates`)
- Tolling Bell bonus

**Changed old classes** (non-scoring parts; method-level diff against `full/`):

- **Amphora, Ghost, HauntedHouse:** pass `isOpenBracket` to `GetTileForItemScatter`. Ghost and
  HauntedMirror use `IsCursed(wordTiles)`.
- **CrystalBall:** DLC curse types in `InitializeCurseTypes`.
- **Bucket:** tiles now come from `Tile.RandomlyCurseTile(no items)` instead of
  `GetPossibleTileForBucket(Range(0,5))`.
- **Supervillain:** scatters one cursed tile of every missing type, DLC types included
  (`dlc/Supervillain.cs`).
- **FlashyFountainPen:** see §2.7.
- **Compass, ShoshinshaMark:** re-activated with new behaviour.
- **Sparkles:** a pin again.
- **StickerPadlock / StampPadlock:** `SellColourCost`.
- **Rainbow.Upgrade:** Glitch when no colour is left.
- **MichaelsBook:** `InitializeStarterWords`.
- **RandomAccessMemory.PopulateNextItemDraft:** archetype blacklist and the new `CremeCaramel`
  entry.
- **Rollercoaster:** see §2.7.
- **LuckyDice, Postbox, QueenOfSpades:** new tags.
- **CursedVHS:** Rare, 22. **Honeypot:** Legendary, 30.
- **PeopleCount** is set on many classes: a "people" count read by some DLC items.
- Most other `CTOR` diffs only add `ArchetypeExclusionTags`. The catalog regeneration covers them.

### 2.10 Bosses and Michael

- The boss set is unchanged (`dlc/*: BossModifier` = 20 classes).
- `GetRandomBossDrafts` (`RunProgress.cs:140-213`): bans merged across quests; DLCBeans makes
  ExtraVoids scatter Glitch.
- SmallGrid with Bat: see §2.7.
- StealsMoney / NegativeMoney colour-cash variants: wallet colour removal and a word penalty of
  −mod × wallet size. The engine already does NegativeMoney (`calc.py:1316-1319`); the simulator
  must remove the wallet colour.
- `CheckSecretBossesConditions` (`RunProgress.cs:650-705`): only the `ActiveChallenges` change.
  Secret bosses still depend on the **base** characters being locked.
- **Michael:** `MichaelBoss.cs` is byte-identical to the pre-DLC file. `MichaelDraftVisualController`
  only gains a hide button. The finale puzzle is unchanged. DLC items reach Michael phases only
  through the general paths: Capybara order, targets (Whale), Badger grids.

### 2.11 State I/O (`bridge.py`, `importer.py`)

- Export: `run.challenges[]`, `run.excluded_archetypes`, `run.piggy_bank`, `run.custom_bag_tiles`,
  `player.colour_cash`, the tile flags and glyphs of §2.4, and IceCube `nested` (`items.py:240`
  already emits nested rows; IceCube must return `[FrozenItem]` from `nested_items`).
- Import (`importer.py:34-275`): the inverse. `tile_from_row` (`:107`) must read the DLC glyphs and
  flags. `item_from_row` (`:34`) must restore IceCube's frozen item. Check what the current melmod
  `GameStateSerializer` actually emits for each field, so imported captures round-trip.

### 2.12 Engine interface the simulator needs

Small additive changes, owned by B3:

1. `engine/state.Step` gains `wallet_add: list[str]`, `wallet_remove: int`,
   `upgrade_class: str | None`, `add_class: str | None` and `dice_rolls: list[int]`. Set them
   where the engine already handles the corresponding steps:
   - colour cash from tiles: `GetColourCashFromTiles`
   - Fox wallet removal: `ApplyBossModifier`
   - WheelOfFortune
   - Microphone
2. Dice-roll sampling: the simulator passes its `Rng` as `plan.rng`, so rolls follow the game's
   stream. Expected value stays the default for search.
3. Nothing else: scoring, validity and search are already DLC-complete.

### 2.13 RL and feature vectors: retraining required

Everything is keyed on catalog vocabularies:

- `features._vocab` (`sim/game/features.py:39-50`): items, bosses, characters, quests, glyphs,
  types, tags, descriptors.
- `rl/obs.class_vocab` (`rl/obs.py:122-131`): **sorted** class names, so new classes shift every
  id.
- `token_columns` / `global_columns` (`rl/obs.py:139-200`): `glyph:*`, `char:*`, `quest:*`,
  `syn:*`, `unmet:*`, `itag:*`, `idep:*` and descriptor columns are **interleaved**.

So regenerating the catalog changes `n_global`, `n_tok_feat` and `n_classes`, and moves existing
columns. `model.upgrade_config` / `pad_state` (`rl/model.py:50-100`) only append columns, so the
**ppo1/ppo2 champions cannot be loaded meaningfully. Retrain: teacher, then BC, then PPO** (the
pipeline in [ai-agent-plan.md](ai-agent-plan.md) §7). The assistant stays disabled
(`rl/assistant.unavailable_reason`).

Required changes (B1):

- `OBS_VERSION = 5`, with `LEGACY_*` entries. Freeze the v4 vocabularies in a file so old shards
  can be decoded, and make vocabularies **append-only** from now on: store `data/game/rl_vocab.json`
  and add new names at the end.
- Glyph vocabulary: add the 6 DLC glyphs (`features.py:46`). Token columns: `lowercase`, `forever`,
  `custom_bag`, `required`, `rotation`, a dice/domino pip value and a zodiac element one-hot.
- Global columns:
  - `colour_cash_n` and a wallet colour histogram
  - `colour_cash_mode`
  - `archetype_included:*` (12)
  - `custom_bag_size`
  - `piggy_bank` (exists)
  - `n_active_quests`
  - `dlc_char`
- Action features (`rl/actions.py:43-61`): `cost` is in colours under Beans 2 (add
  `colour_cost_n` and `affordable_colours`). No new action types are needed: colour-cash buys and
  restocks reuse buy / reroll_shop. Elevator / MouseTrap are sells, and Sparkles' draft is
  automatic.
- `QUEST_RULES` for the 5 quests. The Bargain Hunter price rule goes under `q_shop_rule`,
  Containment under `q_word_rule`.
- Build plans: `rl/targets.PLANS` and `policy.BUILD_PLANS` (`policy.py:213`) are append-only.
  Add Dice, Dominoes, Wires, Zodiac, Brackets, Hypercurse, Lowercase, NegativeNumbers and Forever.
  Add `THEMES` for the 11 DLC characters (`targets.py:33-45`).
  `rl/rules.py` / `policy.AdvicePolicy` need the new tags (port `ShopRecommendation.cs`, which
  changed by 75 lines).
- `DEFAULT_UNLOCKED`, the curriculum character lists and the crown weights must include the DLC
  characters.

---

## 3. Work batches (parallel, disjoint file ownership)

Every batch codes against the interfaces in §3.6 from day one. Stub what is missing and merge in
the order B1 → B2 → B5 → B3 / B4. Each batch adds its own tests under `tests/sim/`, using the file
names given below.

### B1: catalog, run setup, quests, archetypes, RL preparation

Owns:

- `scripts/extract_run_catalog.py` and `scripts/extract_quest_types.py`
- `data/game/run_catalog.json` (and the other regenerated `data/game/*.json`)
- `sim/game/challenges.py`, `sim/game/run.py`, new `sim/game/archetypes.py`
- `sim/game/features.py`, `rl/obs.py`, `rl/actions.py`, `rl/targets.py`, `rl/rules.py`
- the `BUILD_PLANS` block in `sim/game/policy.py`
- `tests/sim/test_dlc_catalog.py`, `tests/sim/test_dlc_setup.py`

Deliverables:

- §2.1 regenerated catalog with an empty fail list and 520 / 22 / 20 / 31 counts.
- §2.2 character rows and aliases.
- §2.3: `RunConfig.challenges`, `exclude_archetypes`, `dlc_disabled`; `Game._init_run` in the game
  order; the archetype port; Build-a-Quest validation; the 5 quests.
- §2.13 vocabularies, obs v5, plans and themes. Training stays off until the merge.

Tests:

- Archetype exclusion reproduces `RunProgress` for fixed seeds against a hand trace: 7 included,
  forced tags present, at most 2 of {Chess, Dice, Numbers, Zodiac} excluded.
- Catalog rows match decompile constructors for a 30-class sample.

### B2: tiles, glyph tables, board generation, state I/O

Owns:

- `sim/game/core.py`, `sim/game/grid_util.py`, `sim/game/gridgen.py`, new `sim/game/glyphs.py`
- `sim/game/bridge.py`, `sim/game/importer.py`
- `tests/sim/test_dlc_tiles.py`, `tests/sim/test_dlc_gridgen.py`

Deliverables: §2.4, §2.5 and §2.11. The Tile fields, setters and `get_value`, the curse functions,
the custom-bag seeding, the per-item cactus check, the Mammoth wrapper, IceCube in the item loops,
Moray Eel, Tolling Bell, Containment and Clubhouse, bracket scatter, and the domino exit helpers.
Export and import round-trip.

Tests:

- Every DLC capture's `pre_submit` imports, exports and scores identically: same engine score as
  the capture, same `value` per tile.
- `get_value` matches the exported `value` for all DLC glyphs.
- Distribution test of `RandomlyCurseTile` glyph frequencies with and without exclusions.

### B3: player, RunProgress economy, encounter, engine step fields

Owns:

- `sim/game/player.py`, `sim/game/encounter.py`, `sim/game/agent.py` (Candidates / submit groups)
- `engine/state.py`, plus the step-emission sites in `engine/calc.py` / `engine/dlc_items.py`
  (§2.12; additive only)
- `tests/sim/test_dlc_encounter.py`

Deliverables: §2.6, §2.7, §2.10 and §2.12:

- `active_challenges` storage
- colour-cash wallet API
- piggy bank in the run
- IceCube in the containers
- target formula
- max upgrade count
- Badger, Bat and Capybara
- reroll hooks
- `SubmittedWords` groups end to end
- step side effects with sampled dice
- forever lock-in
- new rewards
- FountainPen and Rollercoaster fixes

Tests:

- Same-encounter capture pairs from DLC journals: money, wallet, rack and remaining target.
- A Beans 2 wallet scenario.
- Badger and Bat grid counts and sizes.

### B4: shop, pools, sell flow

Owns:

- `sim/game/shop.py`, `sim/game/pools.py`
- `tests/sim/test_dlc_shop.py`

Deliverables: §2.8 (and the shop half of §2.2):

- the `ItemInStock` colour-cost RNG
- starter-item rule
- DND Player, Whiskey, Salt Shaker and Glitch, Department Store, Human Boy 2 foil, Bargain Hunter
- colour-cash buy, restock and sell
- `MakeRerollCheck` loops
- level-scaled hippo and buy upgrades
- `IsPurchaseFromCurrentShop` and Receipt
- the new tile generator
- pool roll fixes
- archetype blacklists
- the 20 scatter pools
- Hyena, IceCube, Elevator and MouseTrap sells

Tests:

- `sim_validate.py shops` against DLC shop visits: base price `GetCost` exact, restock price.
- A stock-distribution test against `Player.log` branch logs from DLC sessions (`gamelog`).

### B5: item hooks

Owns:

- `sim/game/items.py` (base class and changed old classes)
- new `sim/game/items_dlc.py`. To split across two people, use `items_dlc_a.py` for Dice,
  Dominoes, Wires, Brackets and Lowercase, and `items_dlc_b.py` for Zodiac, Hypercurse, Numbers,
  Boons, Forever, misc and the 11 pins.
- `tests/sim/test_dlc_items.py`

Deliverables: §2.9:

- base-class fields and methods (`get_cost`, `bleach` / `glitch`, colour-cash invest / sell value,
  `create_independent_copy`)
- every non-scoring hook in Appendix A
- the 11 pin hooks and Upgrade overrides
- engine-read fields kept current
- the changed old classes

Tests:

- Per class, a seeded start-of-grid unit test: the expected scatter count, glyph and type.
- Through B2's harness: first grids of DLC captures fall inside the simulated distribution
  (`sim_validate.py grids`).

### 3.6 Interfaces fixed up front

| Provider | API used by others |
|---|---|
| B2 `core.Tile` | `glyph` in `{…, "wire", "dice", "hyper_curse", "domino", "zodiac", "bracket"}`; `letter` = symbol; `lowercase`, `forever`, `custom_bag`, `colour_cash`, `required`, `rotation`, `has_cactus_bonus`, `cactus_bonus`; `set_dice(sym)`, `set_random_dice(rng)`, `set_domino(sym)`, `set_random_domino(rng)`, `set_wire(sym)`, `set_zodiac(sym)`, `set_bracket(sym)`, `set_hyper_curse(sym)`, `set_random_hyper_curse(rng)`, `set_lowercase(letter)`, `set_forever(b)`; `randomly_curse_tile(tile, rng, player, allow_items)`, `easy_randomly_curse_tile(...)` |
| B2 `glyphs` | `random_dice(rng)`, `random_domino(rng)`, `random_wire(rng)`, `random_zodiac(rng)`, `random_bracket(rng)`, `zodiac_element(sym)`, `dice_pips(sym)`, `domino_pips(sym)` |
| B2 `grid_util` | `tile_for_item_scatter(g, tile_type, glyph, whitelist=None, suited=False, open_bracket=False)`, `knight_tiles`, `edge_tiles`, `centre_tile`, `valid_domino_exits` |
| B3 `Player` | `colour_cash: list[str]`, `colour_cash_mode`, `add_colour_cash(types)`, `subtract_colour_cash(types) -> list`, `can_afford_colours(price)`, `empty_tile_slots()`, `all_items()` including IceCube; `run.active_challenges`, `run.challenge_is`, `run.custom_bag_tiles`, `run.piggy_bank`, `run.archetype_excluded_types`, `run.excluded_archetypes` |
| B1 `archetypes` | `choose(run, character, rng)`, `include_all(run)`, `restrict_glyphs(run, glyphs)` |
| B5 `Item` | `get_cost(player)`, `bleach_relevant_colours()`, `glitch_relevant_colours(rng)`, `colours_invested`, `colour_cash_sell_value()`, `sell_colour_cost`, `archetype_tags`, `ban_in_colour_cash`, `purchased_this_shop`, `make_reroll_check(player, rng)`, `sell_check(player, rng)`, `create_independent_copy()`, `nested_items()` (IceCube) |
| B4 `shop` | `ItemInStock(item, player, rng)` (draws the colour cost), `sell_item(...)` with the new effects |

---

## 4. Validation and acceptance

1. **Catalog:** counts and an empty fail list. `engine.item_data.CLASS_TO_SLUG` (519 slugs) ⊆
   catalog classes. Every catalog class has a slug.
2. **Scoring through sim state:** every DLC capture (the 335-capture set used for the 2026-11-27
   replay) scores as the engine scores the raw capture. Dice-roll captures are compared at expected
   value.
3. **Dynamics:** same-encounter pairs match on money, wallet, rack, target and item counters.
4. **`sim_validate.py`**: `clears`, `shops` and `grids` on DLC journals. The `gamelog` branch
   counts rerun on a v5.17 `Player.log`; the upgrade roll is now `(6-n)*5+5` and fires with fewer
   than 5 stickers.
5. **Crash sweep:** 22 characters × crowns 0-7 × {no quest, each of 31 quests, 20 random valid
   Build-a-Quest combinations} run to completion with keyed RNG.
6. **Determinism:** `tests/sim/test_determinism.py` and `test_clone_parity.py` pass with the new
   state. Pickle and clone must cover the wallet, the custom bag and IceCube.
7. Only then: RL obs v5 smoke run, then the retraining pipeline.

---

## Appendix A: new item classes (decompile scan)

Generated from `_decompiled/dlc` by scanning `public override` and public methods per class.
"Hooks" lists non-scoring overrides only. Rarity: C = Common, R = Rare, U = Unique (pins).

### A.1 New item classes (220) by archetype

Columns: class | slot | rarity/cost | non-scoring overrides | public helpers | non-item decompile files that reference it (controllers / tile / pools; `*Unlock` and character kit files omitted). `S` = has scoring overrides (already in `engine/dlc_items.py`). All paths are `docs/game-research/_decompiled/dlc/<Class>.cs`.

**Dice** (18)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| BadmintonRacket | sticker | C/10 | - S | - | - |
| BettingSlip | sticker | C/11 | - S | - | - |
| Casino | stamp | C/9 | - S | - | - |
| CricketBat | sticker | C/12 | - S | - | - |
| DNDPlayer | stamp | C/12 | - | - | ShopController |
| EurekaLemon | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| Eyes | sticker | R/14 | - S | - | - |
| FingersCrossed | stamp | R/22 | ApplyStartOfGridEffect | - | - |
| Football | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| Frisbee | stamp | R/15 | - S | - | - |
| HoleInOne | stamp | R/18 | - S | - | - |
| Racehorse | sticker | R/12 | StartOfEncounterSetUp S | - | EncounterController |
| RockClimber | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| ScaredToLook | stamp | R/18 | ApplyStartOfGridEffect | - | - |
| SkiBoots | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| Strawberry | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| WheelOfFortune | stamp | R/20 | - S | - | - |
| YinYang | stamp | R/15 | FinalStartOfGridEffect S | - | EncounterController |

**Dominoes** (21)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| AudioMixerItem | stamp | R/12 | - S | - | - |
| Bubbles | sticker | R/15 | ApplyStartOfGridEffect | - | - |
| BulletTrain | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| ChickenFoot | sticker | C/11 | - S | - | - |
| Cookie | sticker | R/12 | ApplyStartOfGridEffect | - | - |
| CrossedFlags | sticker | C/12 | ApplyStartOfGridEffect S | - | - |
| FigureEightKnot | sticker | R/13 | - S | - | - |
| Helicopter | stamp | C/14 | - | - | GridUtilitySingleton |
| MexicanTrain | sticker | R/14 | - S | - | - |
| Motorcycle | stamp | R/15 | ApplyStartOfGridEffect | - | - |
| Platform6 | stamp | R/16 | - S | - | - |
| PostOffice | stamp | R/20 | - S | - | - |
| RaceCar | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| RailwayTrack | stamp | R/20 | - S | - | - |
| Squid | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| Tangerine | sticker | C/10 | - S | - | - |
| Taxi | sticker | C/12 | - S | - | - |
| TeddyBear | stamp | R/14 | ApplyStartOfGridEffect | - | - |
| Tractor | stamp | C/15 | - S | - | - |
| Tube | sticker | C/14 | ApplyStartOfGridEffect | - | - |
| WatermelonSlice | sticker | R/12 | - S | - | - |

**Wires** (20)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| DeadBattery | stamp | R/15 | ApplyStartOfGridEffect S | - | - |
| ElectricPlug | sticker | C/11 | ApplyStartOfGridEffect | - | - |
| Electrician | stamp | C/12 | - S | - | - |
| Flashlight | sticker | R/12 | - S | - | - |
| FuelPump | stamp | C/14 | - S | - | - |
| Headphones | sticker | C/15 | ApplyStartOfGridEffect | - | - |
| Megaphone | sticker | R/14 | - S | - | - |
| NatH1 | stamp | C/14 | ApplyStartOfGridEffect | - | - |
| NutAndBolt | sticker | C/12 | - S | - | - |
| PowerOfFriendship | stamp | R/12 | - | - | Wires |
| PowerOfLove | stamp | R/15 | - | - | Wires |
| Rocket | stamp | R/15 | - S | - | - |
| SafetyGoggles | sticker | R/14 | - S | - | - |
| Satellite | stamp | C/15 | ApplyStartOfGridEffect | - | - |
| Saw | sticker | C/10 | - S | - | - |
| Screwdriver | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| Selfie | stamp | R/20 | - S | - | - |
| StrongSignal | stamp | R/14 | - | - | GridUtilitySingleton |
| TrustyWrench | stamp | C/7 | ApplyStartOfGridEffect | - | - |
| Zap | sticker | C/10 | - S | - | - |

**Zodiac** (27)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Astronaut | stamp | R/14 | - | - | GridUtilitySingleton |
| Comet | stamp | R/16 | - S | - | Zodiac |
| Compass | stamp | R/20 | ApplyStartOfGridEffect | - | - |
| DesertIsland | sticker | R/14 | ApplyStartOfGridEffect S | - | - |
| GoldStar | sticker | R/14 | - S | - | - |
| Horoscope | sticker | C/10 | ApplyStartOfGridEffect S | - | EncounterController |
| HoroscopeWriter | stamp | R/15 | ApplyStartOfGridEffect S | - | - |
| Hyacinth | sticker | R/14 | - S | - | - |
| Mage | sticker | C/12 | - S | - | - |
| ManInTheMoon | sticker | C/11 | ApplyStartOfGridEffect | MakeRerollCheck | ShopController |
| Medallion | stamp | C/12 | ApplyStartOfGridEffect S | - | EncounterController |
| MoonRock | stamp | R/25 | - S | MakeRerollCheck | ShopController |
| NationalPark | stamp | C/16 | ApplyStartOfGridEffect | - | - |
| NightLife | stamp | R/15 | ApplyStartOfGridEffect | MakeRerollCheck | ShopController |
| NorthWind | sticker | R/20 | ApplyStartOfGridEffect | MakeRerollCheck | ShopController |
| PrayerBeads | sticker | C/10 | - S | - | - |
| Quatrefoil | stamp | R/15 | - S | - | - |
| ShootingStar | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| SnowStorm | stamp | C/10 | ApplyStartOfGridEffect | - | - |
| Stopwatch | stamp | R/16 | - S | - | - |
| Sunrise | sticker | C/8 | - S | - | - |
| Sunset | stamp | C/15 | - S | - | - |
| Sunshine | sticker | C/14 | ApplyStartOfGridEffect | - | - |
| Trident | sticker | R/14 | - S | - | - |
| Tsukimi | stamp | R/18 | - S | MakeRerollCheck | ShopController |
| Witch | sticker | R/12 | - S | - | - |
| Zoologist | sticker | R/15 | ApplyStartOfGridEffect S | MakeRerollCheck | ShopController |

**Brackets** (20)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| BactrianCamel | stamp | R/18 | ApplyStartOfGridEffect | - | - |
| Bagel | stamp | C/10 | - | - | InventoryCache Tile |
| Basket | stamp | R/12 | ApplyStartOfGridEffect S | - | - |
| Bouquet | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| BowlAndSpoon | stamp | R/20 | ApplyStartOfGridEffect | - | - |
| Dolphin | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| DoubleVision | stamp | R/15 | ApplyStartOfGridEffect | - | - |
| Hamburger | stamp | C/12 | - | - | GridUtilitySingleton |
| HotDog | sticker | R/14 | - S | - | - |
| Ladder | stamp | R/18 | - S | - | - |
| LifeBelt | stamp | R/15 | - S | - | - |
| Lotus | sticker | R/12 | ApplyStartOfGridEffect | - | - |
| Orangutan | stamp | C/15 | - S | - | - |
| Popcorn | sticker | C/12 | - S | - | - |
| Pretzel | stamp | C/8 | - S | - | - |
| Programmer | stamp | C/10 | ApplyStartOfGridEffect | - | - |
| Taco | sticker | C/12 | - S | - | - |
| TreeRings | sticker | C/12 | - S | - | - |
| Weightlifter | stamp | R/15 | - S | - | - |
| WiltedFlower | sticker | C/11 | ApplyStartOfGridEffect | - | - |

**Hypercurse** (13)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Alien | stamp | R/12 | - S | - | - |
| Bin | sticker | C/11 | ApplyStartOfGridEffect | - | - |
| Chains | sticker | R/13 | - S | - | - |
| Clown | sticker | R/10 | ApplyStartOfGridEffect | - | - |
| Dodo | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| Garlic | sticker | C/10 | - S | - | - |
| Gloves | stamp | R/15 | - S | - | - |
| NoEntrySign | stamp | C/13 | ApplyStartOfGridEffect | - | - |
| SkullAndCrossbones | sticker | C/10 | - S | - | - |
| Skunk | sticker | C/14 | - S | - | - |
| Spider | sticker | R/15 | ApplyStartOfGridEffect | - | - |
| SpiderWeb | sticker | C/10 | - S | - | - |
| TemperTantrum | sticker | C/11 | ApplyStartOfGridEffect | - | - |

**Lowercase** (7)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Baby | sticker | R/13 | - S | - | - |
| Crayon | sticker | C/10 | ApplyStartOfGridEffect | - | - |
| Juggler | stamp | R/20 | ApplyStartOfGridEffect | - | - |
| LiterarySaga | stamp | R/14 | - S | - | - |
| Peanuts | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| Surfer | stamp | C/15 | ApplyStartOfGridEffect | - | - |
| Twinsies | sticker | C/9 | - S | - | - |

**Numbers** (19)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Bat | stamp | C/7 | - S | - | - |
| BoonOfTheBison | stamp | C/16 | ApplyStartOfGridEffect | - | - |
| Cigarette | sticker | R/14 | - S | - | - |
| Dracula | stamp | C/9 | ApplyStartOfGridEffect | - | - |
| DropOfBlood | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| Duck | sticker | C/11 | - S | - | - |
| FrostBite | stamp | C/15 | - S | - | - |
| Placebo | sticker | C/10 | ApplyStartOfGridEffect | ListPositiveAndNegative | - |
| PlummetingAnchor | sticker | C/9 | ApplyStartOfGridEffect | - | - |
| Plunger | stamp | R/22 | - S | - | - |
| PolarBear | sticker | R/12 | ApplyStartOfGridEffect | - | - |
| Razor | sticker | C/11 | ApplyStartOfGridEffect | - | - |
| Scientist | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| Shrugger | sticker | C/10 | - S | - | - |
| SilverLining | stamp | R/15 | ApplyStartOfGridEffect | - | - |
| Sloth | sticker | C/11 | - S | - | - |
| Snowflake | stamp | R/12 | ApplyStartOfGridEffect | - | - |
| Syringe | stamp | C/15 | - | - | InventoryCache Tile |
| WinterCoat | stamp | R/18 | - S | - | - |

**Rainbow** (1)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| PartyTime | sticker | R/20 | ApplyStartOfGridEffect | - | - |

**Cursed** (1)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Chopsticks | sticker | C/10 | ApplyStartOfGridEffect | - | - |

**(none)** (62)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| AntiqueClock | stamp | C/12 | - | - | GridUtilitySingleton |
| Bingo | sticker | C/10 | - S | - | - |
| BoonOfTheAxolotl | sticker | C/8 | ApplyStartOfGridEffect | - | - |
| BoonOfTheBadger | stamp | R/15 | - | - | EncounterController |
| BoonOfTheBat | stamp | C/15 | StartOfEncounterSetUp S | - | EncounterController SmallGrid |
| BoonOfTheCapybara | sticker | C/10 | - S | - | EncounterController |
| BoonOfTheCobra | sticker | C/11 | - S | - | - |
| BoonOfTheFox | sticker | R/14 | ApplyStartOfGridEffect S | - | Item |
| BoonOfTheHyena | stamp | R/15 | - S | - | InventoryVisualController |
| BoonOfTheMorayEel | sticker | C/12 | ApplyStartOfGridEffect StartOfEncounterSetUp S | - | GridUtilitySingleton |
| BoonOfTheWhale | stamp | R/20 | - | - | Item RunProgress |
| BoonOfTheYetiCrab | sticker | C/12 | ApplyStartOfGridEffect S | - | - |
| Bride | sticker | R/15 | - S | - | - |
| Butterfly | sticker | C/10 | - S | - | - |
| Chameleon | stamp | C/14 | - | - | InventoryCache Tile |
| Coral | stamp | R/14 | - | - | InventoryCache Tile |
| CreepyCrawly | stamp | C/8 | - | - | InventoryCache Tile |
| CremeCaramel | stamp | C/10 | ApplyStartOfGridEffect | - | InventoryCache Tile |
| Diplodocus | sticker | R/12 | ApplyStartOfGridEffect | - | - |
| Elephant | stamp | C/14 | ApplyStartOfGridEffect | - | - |
| Elevator | stamp | C/20 | - | SellCheck | InventoryVisualController |
| EmptyPlate | sticker | R/15 | - S | - | Tile |
| FlipFlop | sticker | C/15 | ApplyStartOfGridEffect | - | - |
| GoldenEagle | sticker | C/12 | ApplyStartOfGridEffect | - | Tile |
| Goose | sticker | C/12 | ApplyStartOfGridEffect | - | GridUtilitySingleton |
| Handbag | sticker | C/12 | ApplyStartOfGridEffect | - | Tile |
| IceCube | stamp | R/25 | StartOfEncounterSetUp | - | ConsumableTileUtility GridUtilitySingleton InventoryCache InventoryVisualController Item ItemObject Player RunProgress ScoreCalculation Tile |
| IceSkate | sticker | C/12 | - S | - | - |
| InfiniteLoop | stamp | R/18 | - S | - | - |
| Joystick | sticker | R/15 | - S | - | - |
| Karategi | stamp | R/15 | ApplyStartOfGridEffect S | - | - |
| Koala | sticker | C/10 | - S | - | - |
| LucrativeInvestment | stamp | R/16 | - S | - | - |
| MagicBeans | stamp | R/15 | - S | - | - |
| Mammoth | sticker | C/15 | - | - | GridUtilitySingleton |
| Matcha | sticker | C/12 | ApplyStartOfGridEffect | - | ScoreCalculation |
| Meditator | stamp | R/18 | - S | - | - |
| Mermaid | sticker | C/11 | - S | - | - |
| MolluscShell | stamp | C/7 | - | - | InventoryCache Tile |
| MoneyAutomobile | stamp | C/15 | - S | - | - |
| MoonCake | stamp | C/10 | ApplyStartOfGridEffect | - | InventoryCache Tile |
| MouseTrap | stamp | C/10 | - | - | InventoryVisualController |
| NaughtyList | stamp | R/10 | - S | - | - |
| OilDrum | stamp | C/12 | ApplyStartOfGridEffect | - | - |
| Owl | stamp | R/18 | - S | - | - |
| Paintbrush | sticker | C/17 | StartOfEncounterSetUp | - | GridLayoutController |
| Phoenix | stamp | R/20 | ApplyStartOfGridEffect | - | - |
| PieceOfString | sticker | C/10 | - S | - | - |
| PopStar | sticker | C/12 | ApplyStartOfGridEffect | - | - |
| Raven | sticker | R/14 | - S | - | - |
| Rosette | stamp | C/12 | - | - | EncounterController |
| SaltShaker | stamp | R/20 | - | - | Item ShopController |
| ShoshinshaMark | stamp | C/12 | - | - | InventoryCache Tile |
| SmoothJazz | sticker | R/14 | - S | - | - |
| Snowboarder | sticker | R/14 | - S | - | - |
| StrawberrySwirl | stamp | C/10 | - | - | EncounterController |
| TakeshisCastle | stamp | R/25 | ApplyStartOfGridEffect | - | - |
| TollingBell | sticker | C/10 | - S | IncrementBonus | GridUtilitySingleton |
| Tornado | stamp | R/14 | - S | - | - |
| Turtle | sticker | R/16 | ApplyStartOfGridEffect | - | - |
| Whiskey | stamp | R/16 | - | - | ShopController |
| Yoyo | stamp | C/10 | ApplyStartOfGridEffect StartOfEncounterSetUp | MakeRerollCheck | EncounterController |

**PIN** (11)

| class | slot | rar/cost | hooks | helpers | refs |
|---|---|---|---|---|---|
| Conifer | pin | U/- | ApplyStartOfGridEffect Upgrade S | - | - |
| DepartmentStore | pin | U/- | Upgrade | - | BossRewardController GameStatics PinDraftVisualController ShopController TooltipController |
| EvilMonkey | pin | U/- | ApplyStartOfGridEffect | - | InventoryCache Tile |
| LightBulb | pin | U/- | ApplyStartOfGridEffect Upgrade S | GetMostCommonTiles | - |
| MagnifyingGlass | pin | U/- | ApplyStartOfGridEffect S | - | - |
| NestingDolls | pin | U/- | ApplyStartOfGridEffect S | - | - |
| PrismaticCrystal | pin | U/- | ApplyStartOfGridEffect Upgrade | - | CashDisplayController EncounterController FrozenItemPreviewController InventoryVisualController ItemInspectorController NegativeMoney Player RewardsController ScoreCalculation ShopController ShopItemSlot ShopTile ShopVisualController StealsMoney Tile |
| Sparkles | pin | U/- | ApplyStartOfGridEffect StartOfEncounterSetUp Upgrade | GetMissingElements GetOtherElement GetPossibleTileToScatter GetTileFromSpecificElement PopulateNextTileDraft | - |
| TennisBall | pin | U/- | ApplyStartOfGridEffect StartOfEncounterSetUp | - | - |
| Thermometer | pin | U/- | ApplyStartOfGridEffect S | - | - |
| Tram | pin | U/- | ApplyStartOfGridEffect S | - | - |

