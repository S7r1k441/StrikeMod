# StrikeMod

A game trainer platform: one-click trainers for supported games, plus a built-in
Cheat-Engine-style memory scanner for every game that isn't supported yet.

**Single-player / offline games only.** Don't use it on online games or anything with anti-cheat.

## Run

```
pip install -r requirements.txt
run.bat                 (or: py -m strikemod.app   add --debug for devtools)
```

Some games need StrikeMod run as administrator (the app offers a relaunch button).

Try it on the practice game: `py tools\practice_game.py`, then open **Practice Target** in Games,
or attach to it in the Scanner and find its health yourself.

## Features

- **Games library**: trainer cards, auto-attach when the game starts, toggles / sliders /
  number cheats, hotkeys, code patches restored on exit.
- **Scanner**: exact, bigger/smaller, between, unknown initial value; next scans with
  increased/decreased (by), changed/unchanged; byte through double, plus array-of-bytes with
  `??` wildcards; fast (aligned) scan; numpy-vectorized.
- **Cheat table**: freeze, edit, hotkeys, module-relative and pointer-chain addresses
  (`[[game.exe+1A2B]+10]+4C`), save/load, **Make trainer** turns a table into a Games entry.
- **Unreal support**: UE 4.25+/5 games by object and property name through the engine's own reflection
  (`ue:GEngine>GameInstance>LocalPlayers[0]>PlayerController>AcknowledgedPawn>...`). Modular builds.
- **Unity support**: Mono and IL2CPP games by class/field name (`mono:Class.static>field>field`,
  `il2cpp:Namespace.Class.instance>field>list[index]>field`), or IL2CPP via GameAssembly pointer paths.
- **Supported games**: Practice Target, Lost Bitcoin (IL2CPP), Raft (Mono), Schedule I (IL2CPP),
  The Forest (legacy Mono), Skyrim Special Edition (Creation Engine), SHRED A BILLION (IL2CPP),
  How to Fish (Mono), Risk of Rain 2 (Mono), House Flipper (Mono, obfuscated), Dead Space 2 (32-bit, pointer paths),
  Satisfactory (Unreal Engine 5).
- **Plans**: Free / Pro feature gating, license keys with expiry.

## Layout

```
strikemod/
  memory.py     Win32 process access: open, read/write, regions, modules, pointers, AOB
  mono.py       Unity Mono class/field resolver (external, by name; bdwgc + legacy mono.dll)
  creation.py   Bethesda Creation Engine terms: $player, form(ID), inv(ID), av(ID) (Skyrim SE)
  il2cpp.py     Unity IL2CPP class/field resolver (external, by name; no injection)
  unreal.py     Unreal Engine 4.25+/5 object/property resolver (external, by name, via reflection)
  art.py        game art at runtime: Steam cache -> Steam CDN -> %APPDATA% cache
  scanner.py    first/next scan engine
  engine.py     cheat table, freeze + hotkey loop, trainer sessions
  catalog.py    where trainers come from (local now, remote later)
  licensing.py  plans, feature gates, license providers
  app.py        pywebview bridge (JS -> Python API)
ui/             index.html, style.css, app.js
trainers/       built-in trainer JSON files; format in trainers/_TEMPLATE.md
tools/          practice_game.py, make_key.py
```

User data lives in `%APPDATA%\StrikeMod` (license, saved tables, user trainers).

## Adding a game

Find the values with the scanner, save them in the cheat table using pointer or AOB
addresses, then **Make trainer**, or write a JSON file by hand (see `trainers/_TEMPLATE.md`).

## Turning it into a subscription product

The app is already split so this is mostly backend work:

1. **Feature gates.** Everything checks `licenses.allows(feature)`; edit `PLANS` in
   `licensing.py` to change what Free vs Pro gets.
2. **Payments + license server.** Use Stripe / Paddle / Lemon Squeezy subscriptions. A small
   server takes their webhooks and issues signed entitlements with an expiry. Fill in
   `RemoteProvider` and set `STORE_URL` in `ui/app.js`.
3. **Serve Pro trainers from the server** (`RemoteCatalog`). The client is Python, so any check
   on the user's machine can be patched out. Keeping Pro cheat data on the server, sent only
   to active subscribers, is what actually protects the subscription.
4. **Ship it.** Bundle with PyInstaller (installed) and sign the exe. Expect antivirus false
   positives (trainers read and write other processes' memory); code signing helps.
5. **Before selling:** game art is already loaded at runtime instead of bundled (`art.py`); pick your own final name and logo, don't copy another product's
   branding, only make trainers for single-player games, and write a ToS saying so.

Offline keys (`tools/make_key.py`) are for testing and beta testers only.

## Release build

`py build/build_release.py` compiles the app with Nuitka (Python -> C, so no `.py` source ships),
adds the cat icon and version info, and writes `StrikeMod-<version>-win64.zip` to the Desktop.
The first build takes a long time (MSVC compile + link); later builds are faster. Not shipped: `tools/`
(key generator), the practice target, and the docs. The exe is unsigned. Signing it needs a code-signing certificate.
