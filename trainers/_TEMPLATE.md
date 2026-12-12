# Writing a trainer

Each `*.json` file in this folder becomes a card in the Games library. Trainers you
make with **Cheat Table → Make trainer** go to `%APPDATA%\StrikeMod\trainers`.

```json
{
  "id": "my-game",                 // unique, url-safe
  "name": "My Game",
  "process": "MyGame.exe",         // StrikeMod auto-attaches when this is running
  "tier": "free",                  // "free" or "pro": pro trainers need a Pro plan
  "accent": "#3b82f6",             // optional card / header color
  "steam_appid": 1234560,          // Steam games: art is loaded at runtime (never bundled)
  "cover": "", "hero": "", "logo": "",  // only for art you own, e.g. covers/<id>/capsule.jpg
  "description": "Short blurb",
  "notes": "Shown on the trainer page (e.g. 'load a save first')",
  "cheats": [ ... ]
}
```

## Finding the address

Every cheat needs **one** of:

| Key | Example | When to use |
|---|---|---|
| `address` | `"MyGame.exe+1A2B3C"` | Static address inside the game's module |
| `address` (pointer) | `"[[MyGame.exe+1A2B3C]+10]+4C"` | Value lives on the heap: follow a pointer chain (Cheat Engine syntax). Re-resolved every tick, so it survives respawns and level loads. |
| `aob` + `offset` (+ `module`) | `"aob": "89 41 ?? 8B 45", "module": "MyGame.exe", "offset": 2` | Byte pattern: survives game updates. Scanned once per session. `??` is a wildcard. |
| `address` (Mono) | `"mono:Cheat.player>stats>stat_health>value"` | Unity **Mono** games: by class and field name. `Class.staticField`, then `>field` follows a pointer. Inherited fields work. Survives most game updates. |
| `address` (IL2CPP) | `"il2cpp:ScheduleOne.Money.MoneyManager.instance>onlineBalance"` | Unity **IL2CPP** games by name: `Namespace.Class.staticField`, then `>field` hops. Also `@Class>field` (the live instance) and `list[3]` / `list[otherField]` indexing. |
| `address` (Unreal) | `"ue:GEngine>GameInstance>LocalPlayers[0]>PlayerController>AcknowledgedPawn>mHealthComponent>mCurrentHealth"` | Unreal Engine 4.25+/5 by object and property name. See "Unreal Engine games" below. |

Numbers in addresses are hex, like in Cheat Engine.

## Cheat types

```json
// Freeze a value while on
{"id": "hp", "name": "Infinite Health", "category": "Player", "type": "toggle",
 "address": "[MyGame.exe+1A2B3C]+10", "value_type": "float", "value": 100, "hotkey": "F1"}

// Code patch while on (originals are restored when turned off or on detach)
{"id": "nodmg", "name": "God Mode", "type": "toggle",
 "aob": "F3 0F 11 41 10", "module": "MyGame.exe", "patch": "90 90 90 90 90"}

// Slider: freezes the slider's value while on
{"id": "speed", "name": "Game Speed", "type": "slider", "address": "...",
 "value_type": "float", "min": 0.5, "max": 5, "step": 0.1, "default": 2}

// Number: type a value, press Apply (writes once). "freezable": true adds a lock switch.
{"id": "gold", "name": "Set Gold", "type": "number", "address": "...",
 "value_type": "4 bytes", "default": 99999}
```

Value tricks for toggles:
- `"value_path"`: write the value read from another address each tick, e.g. health = `...>stat_health>max`,
  durability = `...>baseItem>maxUses`. Writes nothing while that path can't be resolved.
- no `"value"` and no `"value_path"`: lock whatever the value was when switched on.
- `"follow": true`: can be switched on even when the address doesn't resolve yet (e.g. "held item" cheats with empty hands).

Several fields in one cheat: `"writes"` instead of `"address"`. Each entry has its own address, type and
either a fixed `"value"` or `"multiply"`, a factor on the game's own value that follows upgrades when the
game recomputes the field. On a `"slider"` cheat, `"multiply": "slider"` uses the slider's value. The game's
values are put back when switched off.

```json
{"id": "vac", "name": "Super Vacuum", "type": "slider", "min": 2, "max": 100, "default": 50,
 "writes": [{"address": "il2cpp:...>vacuumRate", "value_type": "double", "multiply": "slider"},
            {"address": "il2cpp:...>vacuumRange", "value_type": "float", "multiply": 2.5}]}
```

Optional on every cheat: `"category"`, `"description"`, `"hotkey"` (e.g. `"F1"`,
`"CTRL+NUM1"`, `"SHIFT+H"`), `"tier": "pro"` (just that cheat needs Pro),
`"restore"`: when the cheat is switched off, write back the value it had when switched on.
Defaults to true for toggles and sliders and false for numbers. Closing the trainer turns every cheat off.

## Unity IL2CPP games

**By name (preferred):** `il2cpp:Namespace.Class.staticField>field>field`. Singletons usually inherit a
static `instance` (`MoneyManager.instance`, `PlayerMovement.instance`); `Player.Local` is the local player.
`Name` also matches the auto-property backing field `<Name>k__BackingField`. Lists and arrays take an
index: `hotbarSlots[0]` or `hotbarSlots[_equippedSlotIndex]` (index read from a field of the same object).
`@Class>field` finds the one live object of a class by scanning the heap (slow; use statics when you can).
`Class.staticDict{ValueClass}` picks the value of that class out of a static `Dictionary` - made for
service locators that keep every manager in one map (SHRED A BILLION: `Game.Core.Services.Map{EconomyService}>_dollars`).
Prefer it to `@Class` on newer Unity versions, where the instance scan can't confirm live objects.
Named paths (`il2cpp:` / `mono:`) can end in a hex offset for a field inside an inline struct: `...>jetFuel+4`.
Get names from a MelonLoader / Il2CppDumper dump, but trust the live game: dumps go stale and fields
that became `const` are not in memory at all. Example: Schedule I (`trainers/schedule-i.json`).

**By pointer path:** static fields hang off the class's TypeInfo pointer in GameAssembly.dll: `[GameAssembly.dll+<TypeInfo RVA>]`
is the Il2CppClass, `+B8` is its `static_fields`, then the field offset. Example (Lost Bitcoin):
`[[[[GameAssembly.dll+2FD21E8]+B8]]+30]+10` = `Game.I.<Wallet>.<Coins>`. Arrays keep their elements at `+20`.

Value types: `byte`, `2 bytes`, `4 bytes`, `8 bytes`, `float`, `double`.

## Unity Mono games

Read class and field names offline from `<Game>_Data/Managed/Assembly-CSharp.dll` (any .NET decompiler).
Look for a static that leads to the local player (Raft: `Cheat.player`, `Inventory.localPlayerInventory`),
then chain fields with `>`. StrikeMod finds classes in memory the first time (a few seconds) and caches them.

Both Unity Mono runtimes work: `mono-2.0-bdwgc.dll` (Unity 2017.1+, e.g. Raft) and the legacy `mono.dll`
(older Unity, e.g. The Forest). StrikeMod picks the layout from the module the game loaded.

- `Name` also matches the auto-property backing field `<Name>k__BackingField` (e.g. `Cheats.Allowed`).
- Lists and arrays take an index: `items[0]`, `slots[selectedIndex]` (int field on the same object), or
  `items[*]` for **every** element: the cheat then writes all of them each tick (e.g. every inventory stack).
- `"never_decrease": true` (with `[*]`): remember each value and put it back whenever it drops. Item counts
  then never go down, but picking things up still raises them. Example: The Forest (`trainers/the-forest.json`).
- Networked games (FishNet/Mirror): a `static` copy is often just the client's display cache. Write the
  server value too (FishNet `SyncVar<T>._value`), e.g. How to Fish money =
  `["mono:MoneyManager.Instance>_money>_value", "mono:MoneyManager.Money"]` (an address list).
- Obfuscated builds (House Flipper) rename some classes and fields to random non-ASCII letters. They
  resolve like any other name; write them as `\uXXXX` escapes in the JSON, e.g. GameManager's instance
  `"mono:Code.GameManagers.GameManager.٩ډطچ٨ٷ>player"`. Read the real
  names from the DLL's metadata (a dumper that escapes non-ASCII). They can change in any game update,
  so hop to clear-named fields as early as you can. Example: `trainers/house-flipper.json`.
- Unity 2019.4+ Mono keeps the vtable slots 8 bytes earlier than older versions. StrikeMod finds the right
  layout by itself on the first static it reads.
- Many games keep debug cheat flags as statics (The Forest: `Cheats.GodMode`, `Cheats.Creative`). Freezing
  those to `1` is the most robust cheat there is.

## Unreal Engine games (UE 4.25+ / 5)

`strikemod/unreal.py` reads the engine's own reflection data from outside the game: `GUObjectArray` and
`GEngine` come from the DLL exports of **modular** builds (many `<Game>-<Module>-Win64-Shipping.dll` files),
the name table (FNamePool) is found by its first entry, "None". Struct offsets (UStruct, FField, FProperty)
are detected once from GEngine's class chain, so engine versions don't need hard-coded tables.

- Head: an exported global by its plain name (`GEngine`), or `@Class`: the first live instance of that class
  or a subclass (slow, scans every object once; prefer GEngine).
- `>Name` hops: read the object pointer, then go to the property `Name` of that object's class chain.
  `Outer` goes to the object's outer (an actor's outer is its level, the level's outer is the world).
- `Name[3]` / `Name[*]`: a TArray of object pointers.
- Useful roots: the local player's pawn is `GEngine>GameInstance>LocalPlayers[0]>PlayerController>AcknowledgedPawn`,
  the game state is `...>AcknowledgedPawn>Outer>Outer>GameState`.
- Find property names live: `py -c` with `Process(...).unreal().props_of(obj)`, or from the game's PDB/headers.
- Bitfield bools (several flags in one byte) can't be written safely with a byte value yet.
- Monolithic builds (one big exe) don't export GUObjectArray/GEngine: not supported yet.
Example: Satisfactory (`trainers/satisfactory.json`), which flips the game's own creative flags
(`GameState>mCheatNoCost`, `mCheatNoPower`, ...).

## Bethesda Creation Engine games (Skyrim SE)

`strikemod/creation.py` adds terms you can use inside normal pointer syntax (IDs in hex):

| Term | Means |
|---|---|
| `$player` | address of the game's `PlayerCharacter*` global, so `[$player]+238` is a player field |
| `form(3A)` | the form with that ID (here the TimeScale global; a global's float value is at `+34`) |
| `inv(F)` | the player's inventory count (countDelta) for an item (F = gold). The item must be owned |
| `av(18)` | the player's base actor value (18 = Health). Only AVs that have a base entry work |

Globals are found by byte pattern (fallback: offsets for runtime 1.7.104), and structure offsets come from the
SKSE64 source for that runtime. A new game exe needs a profile entry in `PROFILES`.
Example: `trainers/skyrim-se.json`.

`"address"` (and `"value_path"`) can also be a **list**: the cheat writes every address, pairing each with
the same-position `value_path` entry. Example: Skyrim's 18 skill XP values, each set to that skill's own max.
A fixed-value toggle over a list (e.g. Risk of Rain 2 God Mode, two `godMode` flags) puts each
address's original value back when switched off; add `"restore": false` where that would undo the
cheat's point (How to Fish "No Poison or Burning").

## Game art

Set `steam_appid` and StrikeMod finds the cover (600x900), hero banner and logo at runtime: from
`%APPDATA%\StrikeMod\art`, then the user's Steam library cache, then Steam's public CDN (paths come
from the store API), cached after the first download. Don't put official game art in the app folder.
Without art, cards fall back to a gradient with the game's initials.
