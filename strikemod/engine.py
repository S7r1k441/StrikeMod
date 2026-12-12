"""App core: attached process, cheat table, freezing, hotkeys and trainer sessions."""
from __future__ import annotations

import itertools
import json
import re
import os
import threading
import time

from .catalog import LocalCatalog, slugify
from .licensing import APP_DIR, LicenseManager
from .memory import (Process, find_process, hotkey_down, is_admin, pack_value, unpack_value,
                     VALUE_TYPES)
from .scanner import Scanner, _fmt

TABLES_DIR = os.path.join(APP_DIR, "tables")
TICK = 0.05  # freeze / hotkey loop, seconds


class Engine:
    def __init__(self):
        self.proc: Process | None = None
        self.scanner = Scanner()
        self.licenses = LicenseManager()
        self.catalog = LocalCatalog()
        self.table: list[dict] = []
        self.trainer: dict | None = None
        self.cheat_state: dict[str, dict] = {}
        self.log: list[str] = []
        self._ids = itertools.count(1)
        self._lock = threading.RLock()
        self._keys_held: set[str] = set()
        self._warming = False
        threading.Thread(target=self._loop, daemon=True).start()

    # ------------------------------------------------------------------ helpers
    def _log(self, msg: str):
        self.log.append(time.strftime("%H:%M:%S ") + msg)
        del self.log[:-200]

    def _need_proc(self) -> Process:
        if not self.proc or not self.proc.alive():
            raise RuntimeError("Attach to a game first")
        return self.proc

    # ------------------------------------------------------------------ process
    def attach(self, pid: int, name: str = ""):
        with self._lock:
            self.detach()
            self.proc = Process(pid, name)
            self.scanner.reset()
            self._log(f"Attached to {name} ({pid}){' [32-bit]' if self.proc.is32 else ''}")

    def detach(self):
        with self._lock:
            if self.proc:
                self._restore_patches()
                self._log(f"Detached from {self.proc.name}")
                self.proc.close()
            self.proc = None
            for st in self.cheat_state.values():
                st.update(on=False, addr=None)

    def status(self) -> dict:
        p = self.proc
        alive = bool(p and p.alive())
        return {"attached": alive, "pid": p.pid if p else None, "name": p.name if p else "",
                "bits": (32 if p.is32 else 64) if p else None, "admin": is_admin(),
                "plan": self.licenses.plan, "trainer": self.trainer["id"] if self.trainer else None,
                "log": self.log[-30:]}

    # ------------------------------------------------------------------ cheat table
    def table_add(self, address: str, value_type: str, description="", length=0) -> dict:
        with self._lock:
            e = {"id": next(self._ids), "description": description or "No description",
                 "address": address, "type": value_type, "length": int(length or 0),
                 "frozen": False, "freeze_value": None, "hotkey": ""}
            self.table.append(e)
            return e

    def table_update(self, entry_id: int, fields: dict):
        with self._lock:
            e = self._entry(entry_id)
            for k in ("description", "address", "type", "hotkey", "length"):
                if k in fields:
                    if k == "hotkey" and fields[k]:
                        self.licenses.require("hotkeys")
                    e[k] = fields[k]

    def table_remove(self, entry_id: int):
        with self._lock:
            self.table = [e for e in self.table if e["id"] != entry_id]

    def table_clear(self):
        with self._lock:
            self.table = []

    def _entry(self, entry_id: int) -> dict:
        for e in self.table:
            if e["id"] == entry_id:
                return e
        raise KeyError("entry not found")

    def _resolve(self, expr: str) -> int | None:
        try:
            return self.proc.resolve(expr) if self.proc else None
        except Exception:
            return None

    def table_values(self) -> list[dict]:
        out = []
        with self._lock:
            entries = [dict(e) for e in self.table]
        for e in entries:
            addr = self._resolve(e["address"])
            val = self.proc.read_value(addr, e["type"], e["length"]) if addr is not None else None
            e["value"] = _fmt(val)
            e["resolved"] = f"{addr:X}" if addr is not None else "??"
            out.append(e)
        return out

    def table_set_value(self, entry_id: int, value):
        proc = self._need_proc()
        with self._lock:
            e = self._entry(entry_id)
            addr = self._resolve(e["address"])
            if addr is None:
                raise RuntimeError("Address can't be resolved")
            if not proc.write_value(addr, e["type"], value):
                raise RuntimeError("Write failed")
            if e["frozen"]:
                e["freeze_value"] = value

    def table_freeze(self, entry_id: int, frozen: bool):
        with self._lock:
            e = self._entry(entry_id)
            if frozen:
                addr = self._resolve(e["address"])
                if addr is None:
                    raise RuntimeError("Address can't be resolved")
                e["freeze_value"] = self.proc.read_value(addr, e["type"], e["length"])
            e["frozen"] = frozen

    # save / load
    def list_tables(self) -> list[str]:
        if not os.path.isdir(TABLES_DIR):
            return []
        return sorted(f[:-5] for f in os.listdir(TABLES_DIR) if f.endswith(".json"))

    def save_table(self, name: str) -> str:
        self.licenses.require("save_tables")
        os.makedirs(TABLES_DIR, exist_ok=True)
        path = os.path.join(TABLES_DIR, slugify(name) + ".json")
        data = {"name": name, "process": self.proc.name if self.proc else "",
                "entries": [{k: e[k] for k in ("description", "address", "type", "length", "hotkey")}
                            for e in self.table]}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return path

    def load_table(self, name: str):
        with open(os.path.join(TABLES_DIR, slugify(name) + ".json"), encoding="utf-8") as f:
            data = json.load(f)
        with self._lock:
            self.table = []
            for e in data.get("entries", []):
                ne = self.table_add(e["address"], e["type"], e.get("description", ""),
                                    e.get("length", 0))
                ne["hotkey"] = e.get("hotkey", "") if self.licenses.allows("hotkeys") else ""
        return data

    def export_trainer(self, name: str, process: str) -> str:
        """Turn the current cheat table into a trainer that shows up in the Games library."""
        self.licenses.require("export_trainer")
        cheats = []
        for e in self.table:
            if e["type"] == "aob":
                continue
            cheats.append({"id": slugify(e["description"]) + f"-{e['id']}",
                           "name": e["description"], "type": "number",
                           "address": e["address"], "value_type": e["type"],
                           "default": e["freeze_value"] if e["freeze_value"] is not None else 0,
                           "freezable": True, "hotkey": e["hotkey"]})
        trainer = {"name": name, "process": process or (self.proc.name if self.proc else ""),
                   "tier": "free", "author": "You", "cheats": cheats}
        return self.catalog.save_user_trainer(trainer)

    # ------------------------------------------------------------------ trainers
    def list_trainers(self) -> list[dict]:
        out = []
        for t in self.catalog.list():
            out.append({"id": t["id"], "name": t["name"], "process": t.get("process", ""),
                        "tier": t["tier"], "cover": t.get("cover", ""), "hero": t.get("hero", ""),
                        "steam_appid": t.get("steam_appid"),
                        "accent": t.get("accent", ""), "origin": t["origin"],
                        "description": t.get("description", ""), "cheat_count": len(t["cheats"]),
                        "locked": t["tier"] == "pro" and not self.licenses.allows("pro_trainers")})
        return out

    def open_trainer(self, trainer_id: str) -> dict:
        t = self.catalog.get(trainer_id)
        if not t:
            raise KeyError("trainer not found")
        if t["tier"] == "pro":
            self.licenses.require("pro_trainers")
        with self._lock:
            if self.trainer and self.trainer["id"] != trainer_id:
                self.close_trainer()
            self.trainer = t
            for c in t["cheats"]:
                self.cheat_state.setdefault(c["id"], {"on": False, "addr": None, "orig": None,
                                                      "value": c.get("default", c.get("value"))})
        self._auto_attach()
        self._warm_mono()
        return self.trainer_view()

    def close_trainer(self):
        with self._lock:
            self._restore_patches()
            self.trainer = None
            self.cheat_state = {}

    def _auto_attach(self):
        t = self.trainer
        if not t or not t.get("process"):
            return
        if self.proc and self.proc.alive() and self.proc.name.lower() == t["process"].lower():
            return
        pid = find_process(t["process"])
        if pid:
            try:
                self.attach(pid, t["process"])
                self._warm_mono()
            except Exception as e:
                self._log(f"Auto-attach failed: {e}")

    def trainer_view(self) -> dict:
        t = self.trainer
        if not t:
            return {}
        running = bool(self.proc and self.proc.alive()
                       and self.proc.name.lower() == t.get("process", "").lower())
        cheats = []
        for c in t["cheats"]:
            st = self.cheat_state.get(c["id"], {})
            cheats.append({**{k: v for k, v in c.items() if k not in ("patch", "aob")},
                           "on": st.get("on", False), "current": st.get("value"),
                           "locked": c.get("tier") == "pro" and not self.licenses.allows("pro_trainers"),
                           "hotkeys_allowed": self.licenses.allows("hotkeys")})
        return {"id": t["id"], "name": t["name"], "process": t.get("process", ""),
                "description": t.get("description", ""), "notes": t.get("notes", ""),
                "tier": t["tier"], "running": running, "cheats": cheats,
                "preparing": self._warming,
                "accent": t.get("accent", ""), "cover": t.get("cover", ""),
                "hero": t.get("hero", ""), "logo": t.get("logo", ""), "steam_appid": t.get("steam_appid")}

    def trainer_art(self, trainer_id: str) -> dict:
        """Cover / hero / logo. Official art is fetched at runtime (see art.py), never bundled;
        art shipped with the app (our own, e.g. the practice target) is used as the fallback."""
        t = self.catalog.get(trainer_id)
        if not t:
            raise KeyError("trainer not found")
        out = {k: t.get(k, "") for k in ("cover", "hero", "logo")}
        if t.get("steam_appid"):
            from . import art
            fetched = art.for_app(t["steam_appid"])
            out = {k: fetched.get(k) or out[k] for k in out}
            out["cover_wide"] = fetched.get("cover_wide", "")
        return out

    def _cheat(self, cheat_id: str) -> dict:
        if not self.trainer:
            raise RuntimeError("no trainer open")
        for c in self.trainer["cheats"]:
            if c["id"] == cheat_id:
                if c.get("tier") == "pro":
                    self.licenses.require("pro_trainers")
                return c
        raise KeyError("cheat not found")

    def _cheat_addr(self, c: dict) -> int:
        st = self.cheat_state[c["id"]]
        if "aob" in c:
            if st["addr"] is None:  # AOB results are stable for the session: cache them
                hits = self.proc.aob_scan(c["aob"], c.get("module"))
                if not hits:
                    raise RuntimeError(f"{c['name']}: byte pattern not found (game updated?)")
                st["addr"] = hits[0] + int(c.get("offset", 0))
            return st["addr"]
        addr = self.proc.resolve(c["address"])  # pointers can move: resolve every time
        if addr is None:
            raise RuntimeError(f"{c['name']}: address can't be resolved yet (load into the game)")
        return addr

    @staticmethod
    def _is_multi(c: dict) -> bool:
        """Writes several addresses: a `list[*]` path (e.g. all inventory stacks) or a list
        of addresses (e.g. every skill's XP)."""
        return isinstance(c.get("address"), list) or "[*]" in str(c.get("address", ""))

    def _resolve_many(self, expr) -> list[int]:
        """Addresses for an address/value_path that may be a list and/or contain [*].
        A list keeps one slot per entry (None if it doesn't resolve) so pairs stay aligned."""
        if isinstance(expr, list):
            out = []
            for e in expr:
                try:
                    out.append(self.proc.resolve(e))
                except ValueError:
                    out.append(None)
            return out
        return self.proc.resolve_all(expr)

    def _write_multi(self, c: dict, st: dict):
        """One tick of a list[*] cheat. A list[*] value_path is matched element by element."""
        vt = c.get("value_type", "4 bytes")
        addrs = self._resolve_many(c["address"])
        if c.get("never_decrease"):  # e.g. stacks: using items is undone, picking up still adds
            seen = st.setdefault("seen", {})
            for a in addrs:
                cur = self.proc.read_value(a, vt) if a is not None else None
                if cur is None:
                    continue
                if cur < seen.get(a, cur):
                    self.proc.write(a, pack_value(vt, seen[a]))
                else:
                    seen[a] = cur
            return
        if c.get("value_path"):
            srcs = self._resolve_many(c["value_path"])
            if len(srcs) == 1 and not isinstance(c["value_path"], list)                     and "[*]" not in c["value_path"]:
                srcs = srcs * len(addrs)
            if len(srcs) != len(addrs):  # list changed between the two reads: next tick
                return
            svt = c.get("value_path_type", vt)
            for a, src in zip(addrs, srcs):
                v = self.proc.read_value(src, svt) if a is not None and src is not None else None
                if v is not None:
                    self.proc.write(a, pack_value(vt, v))
            return
        v = self._cheat_value(c, st)
        if v is not None:
            for a in addrs:
                if a is not None:
                    self.proc.write(a, pack_value(vt, v))

    def _apply_writes(self, c: dict, st: dict, on: bool):
        """`writes` cheats set several fields at once, each with its own address, type and
        value (e.g. a super vacuum: rate, range and angle). Originals are put back on off.
        With "type": "slider", an entry's "multiply": "slider" uses the slider's value."""
        st["wbase_final"] = {} if on else dict(st.get("wbase", {}))
        st.pop("wbase", None)
        st.pop("wlast", None)
        if on:
            st["orig_writes"] = {}
        for i, w in enumerate(c["writes"]):
            try:
                a = self.proc.resolve(w["address"])
            except ValueError:
                a = None
            if a is None:
                continue
            vt = w.get("value_type", "float")
            if on:
                st["orig_writes"][i] = self.proc.read_value(a, vt)
            else:  # put back the game's value (the latest base for multiplied fields)
                orig = st.get("wbase_final", {}).get(i, st.get("orig_writes", {}).get(i))
                if orig is not None:
                    self.proc.write_value(a, vt, orig)

    def _write_fields(self, c: dict, st: dict):
        """One tick of a `writes` cheat. An entry has a fixed "value", or "multiply": a factor
        on the game's own value. If the game recomputes the field (an upgrade), the new
        value becomes the base, so the boost follows your progress."""
        base, last = st.setdefault("wbase", {}), st.setdefault("wlast", {})
        for i, w in enumerate(c["writes"]):
            try:
                a = self.proc.resolve(w["address"])
            except ValueError:
                a = None
            if a is None:
                continue
            vt = w.get("value_type", "float")
            if "multiply" in w:
                cur = self.proc.read_value(a, vt)
                if cur is None:
                    continue
                if i not in base or cur != last.get(i):
                    base[i] = cur  # first tick, or the game wrote a new value
                factor = st.get("value") if w["multiply"] == "slider" else w["multiply"]
                if not isinstance(factor, (int, float)):
                    continue
                v = base[i] * factor
                if vt not in ("float", "double"):
                    v = int(v)
                last[i] = unpack_value(vt, pack_value(vt, v))  # as stored (float rounding)
            else:
                v = w["value"]
            self.proc.write(a, pack_value(vt, v))

    def _cheat_value(self, c: dict, st: dict):
        """What a frozen cheat writes this tick."""
        if c.get("value_path"):  # e.g. durability = the held item's own max uses
            a = self.proc.resolve(c["value_path"])
            return None if a is None else self.proc.read_value(
                a, c.get("value_path_type", c.get("value_type", "4 bytes")))
        if c.get("type") in ("slider", "number"):
            return st["value"]
        if "value" in c:
            return c["value"]
        return st.get("orig_val")  # no value given: lock whatever it was when switched on

    def _warm_mono(self):
        """Index the Mono / IL2CPP classes a trainer uses in the background (first lookup is slow)."""
        t, proc = self.trainer, self.proc
        heads = set()
        for c in (t or {}).get("cheats", []):
            a = str(c.get("address", ""))
            kind, sep, rest = a.partition(":")
            if sep and kind.lower() == "ue":
                heads.add(("ue", ""))  # detect the engine layout and name pool up front
                continue
            if not sep or kind.lower() not in ("mono", "il2cpp"):
                continue
            h = re.sub(r"\{.*?\}|\[.*?\]", "", rest.split(">")[0].strip())  # Map{Svc}, list[0]
            h = h[1:] if h.startswith("@") else h.rpartition(".")[0]
            if h:
                heads.add((kind.lower(), h))
        if not heads or not proc or self._warming:
            return

        def run():
            self._warming = True
            try:
                for kind, h in heads:
                    if kind == "ue":
                        proc.unreal().lay
                        continue
                    (proc.mono() if kind == "mono" else proc.il2cpp()).find_class(h)
                self._log("Game data ready")
            except Exception as e:
                self._log(f"Reading game data failed: {e}")
            finally:
                self._warming = False

        threading.Thread(target=run, daemon=True).start()

    def trainer_toggle(self, cheat_id: str, on: bool):
        proc = self._need_proc()
        with self._lock:
            c = self._cheat(cheat_id)
            st = self.cheat_state[cheat_id]
            if "patch" in c:  # code patch: write new bytes / restore originals
                addr = self._cheat_addr(c)
                new = bytes.fromhex(c["patch"].replace(" ", ""))
                if on:
                    st["orig"] = st["orig"] or proc.read(addr, len(new))
                    ok = proc.write(addr, new)
                else:
                    orig = bytes.fromhex(c["original"].replace(" ", "")) if c.get("original") \
                        else st["orig"]
                    ok = proc.write(addr, orig) if orig else True
                if not ok:
                    raise RuntimeError("Patch write failed")
            elif "writes" in c:
                if on != st["on"]:
                    self._apply_writes(c, st, on)
            elif self._is_multi(c):  # written each tick; fixed-value toggles restore per address
                st.pop("seen", None)  # never_decrease starts from the counts you have now
                vt = c.get("value_type", "4 bytes")
                restore = c.get("restore", c.get("type", "toggle") in ("toggle", "slider")) \
                    and not c.get("never_decrease") and not c.get("value_path")
                if on and not st["on"]:
                    st["orig_multi"] = [(a, proc.read_value(a, vt)) for a in
                                        self._resolve_many(c["address"]) if a is not None]
                elif not on and st["on"] and restore:
                    for a, v in st.pop("orig_multi", None) or []:
                        if v is not None:
                            proc.write_value(a, vt, v)
            else:
                try:
                    addr = self._cheat_addr(c)  # fail now, not silently in the loop
                except RuntimeError:
                    if not c.get("follow"):  # follow-cheats track e.g. the held item
                        raise
                    st["on"] = on
                    self._log(f"{c['name']}: {'ON' if on else 'OFF'}")
                    return
                vt = c.get("value_type", "4 bytes")
                # toggles/sliders put the game's own value back when switched off
                restore = c.get("restore", c.get("type", "toggle") in ("toggle", "slider"))
                if on and not st["on"]:
                    st["orig_val"] = proc.read_value(addr, vt)
                elif not on and st["on"] and restore and st.get("orig_val") is not None:
                    proc.write_value(addr, vt, st["orig_val"])
            st["on"] = on
            self._log(f"{c['name']}: {'ON' if on else 'OFF'}")

    def trainer_set(self, cheat_id: str, value, apply: bool = True):
        with self._lock:
            c = self._cheat(cheat_id)
            st = self.cheat_state[cheat_id]
            st["value"] = value
            if "writes" in c:  # applied by the freeze loop while switched on
                return
            if apply and self.proc and self.proc.alive() and self._is_multi(c):
                for a in self._resolve_many(c["address"]):
                    if a is not None:
                        self.proc.write_value(a, c.get("value_type", "4 bytes"), value)
                self._log(f"{c['name']} = {value}")
            elif apply and self.proc and self.proc.alive():
                try:
                    addr = self._cheat_addr(c)
                except RuntimeError:
                    if not c.get("follow"):  # e.g. a vehicle you're not in yet: applies later
                        raise
                    return
                self.proc.write_value(addr, c.get("value_type", "4 bytes"), value)
                self._log(f"{c['name']} = {value}")

    def trainer_hotkey(self, cheat_id: str, combo: str):
        if combo:
            self.licenses.require("hotkeys")
        with self._lock:
            self._cheat(cheat_id)["hotkey"] = combo  # session only; trainer file unchanged

    def _restore_patches(self):
        if not self.trainer or not self.proc:
            return
        for c in self.trainer["cheats"]:
            st = self.cheat_state.get(c["id"])
            if st and st["on"]:
                try:
                    self.trainer_toggle(c["id"], False)
                except Exception:
                    pass

    # ------------------------------------------------------------------ background loop
    def _loop(self):
        last_check = 0.0
        while True:
            time.sleep(TICK)
            try:
                now = time.time()
                if now - last_check > 1.5:
                    last_check = now
                    if self.proc and not self.proc.alive():
                        self._log(f"{self.proc.name} exited")
                        self.detach()
                    if self.trainer and (not self.proc or not self.proc.alive()):
                        self._auto_attach()
                self._hotkeys()
                if self.proc:
                    self._freeze()
            except Exception as e:
                self._log(f"loop: {e}")

    def _freeze(self):
        with self._lock:
            for e in self.table:
                if e["frozen"] and e["freeze_value"] is not None and e["type"] != "aob":
                    addr = self._resolve(e["address"])
                    if addr is not None:
                        self.proc.write(addr, pack_value(e["type"], e["freeze_value"]))
            if self.trainer:
                for c in self.trainer["cheats"]:
                    st = self.cheat_state.get(c["id"])
                    if not st or not st["on"] or "patch" in c:
                        continue
                    try:
                        if "writes" in c:
                            self._write_fields(c, st)
                            continue
                        if self._is_multi(c):
                            self._write_multi(c, st)
                            continue
                        val = self._cheat_value(c, st)
                        if val is not None:
                            self.proc.write(self._cheat_addr(c),
                                            pack_value(c.get("value_type", "4 bytes"), val))
                    except Exception:
                        pass

    def _hotkeys(self):
        if not self.licenses.allows("hotkeys"):
            return
        binds = []
        with self._lock:
            binds += [(e["hotkey"], ("table", e["id"])) for e in self.table if e["hotkey"]]
            if self.trainer:
                binds += [(c["hotkey"], ("cheat", c["id"])) for c in self.trainer["cheats"]
                          if c.get("hotkey")]
        for combo, (kind, ident) in binds:
            down = hotkey_down(combo)
            key = f"{kind}:{ident}"
            if down and key not in self._keys_held:
                self._keys_held.add(key)
                try:
                    if kind == "table":
                        e = self._entry(ident)
                        self.table_freeze(ident, not e["frozen"])
                    else:
                        c = self._cheat(ident)
                        if c.get("type") == "number" and not c.get("freezable"):
                            self.trainer_set(ident, self.cheat_state[ident]["value"])
                        else:
                            self.trainer_toggle(ident, not self.cheat_state[ident]["on"])
                except Exception as ex:
                    self._log(f"hotkey {combo}: {ex}")
            elif not down:
                self._keys_held.discard(key)
