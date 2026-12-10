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

## Game art

Set `steam_appid` and StrikeMod finds the cover (600x900), hero banner and logo at runtime: from
`%APPDATA%\StrikeMod\art`, then the user's Steam library cache, then Steam's public CDN (paths come
from the store API), cached after the first download. Don't put official game art in the app folder.
Without art, cards fall back to a gradient with the game's initials.
