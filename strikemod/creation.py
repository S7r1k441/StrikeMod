"""External helpers for Bethesda Creation Engine games (Skyrim Special Edition).

These are extra *terms* for the normal pointer syntax, so trainers mix them with
Cheat Engine-style chains:

    [$player]+238        player object (PlayerCharacter*) + offset
    form(3A)+34          a form by its form ID (here the TimeScale global's value)
    inv(F)               the player's inventory count for form F (gold) - countDelta
    av(1E)               the player's *base* actor value (1E = SpeedMult)

Globals are found by byte pattern (RIP-relative mov), so minor game updates don't
break them; the offsets for runtime 1.7.104 are the fallback. Structure offsets come
from the SKSE64 2.3.1 headers (runtime 1.7.104) and were checked live.
"""
from __future__ import annotations

import re
import struct
import threading

# per game exe: how to find its globals, plus structure offsets
PROFILES = {
    "skyrimse.exe": {
        "globals": {
            # name: (pattern of a `mov reg,[rip+disp32]` that reads the global, fallback RVA)
            "player": ("48 8B 15 ?? ?? ?? ?? 4C 8D 44 24 30 48 8B D9", 0x3230778),
            "forms": ("48 8B 3D ?? ?? ?? ?? 48 8B 57 28 48 85 D2 74", 0x21A3808),
        },
        "form_id": 0x14,           # TESForm.formID
        "extra_list": 0x78,        # TESObjectREFR.extraData (0x70) is a BaseExtraList; its head is at +8
        "extra_next": 0x08,        # BSExtraData.next (no type byte in 1.7: matched by RTTI name)
        "changes_ptr": 0x10,       # ExtraContainerChanges.changes (InventoryChanges*)
        "count_delta": 0x10,       # InventoryEntryData.countDelta
        "av_storage": 0x208,       # Actor.avStorage.baseValues: keys (char*), values (float*)
    },
}


class CreationError(Exception):
    pass


class Creation:
    def __init__(self, proc):
        self.p = proc
        prof = PROFILES.get(proc.name.lower())
        if not prof:
            raise CreationError(f"no Creation Engine profile for {proc.name}")
        self.prof = prof
        self._globals: dict[str, int] = {}
        self._forms: dict[int, int] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ globals
    def global_addr(self, name: str) -> int:
        """Address of a game global (e.g. the PlayerCharacter* singleton)."""
        if name in self._globals:
            return self._globals[name]
        if name not in self.prof["globals"]:
            raise CreationError(f"unknown global: ${name}")
        pattern, fallback = self.prof["globals"][name]
        mod = self.p.module(self.p.name)
        if mod is None:
            raise CreationError("game module not found")
        addr = None
        hits = self.p.aob_scan(pattern, self.p.name)
        if len(hits) == 1:
            ins = hits[0]
            disp = struct.unpack("<i", self.p.read(ins + 3, 4))[0]
            addr = ins + 7 + disp
        if addr is None:
            addr = mod.base + fallback
        self._globals[name] = addr
        return addr

    def player(self) -> int:
        obj = self.p.read_pointer(self.global_addr("player"))
        if not obj:
            raise CreationError("no player yet (load a save)")
        return obj

    # ------------------------------------------------------------------ forms
    def form(self, form_id: int) -> int:
        """TESForm* for a form ID. Forms don't move, so the result is cached; the first
        lookup reads the engine's whole form table (BSTHashMap<FormID, TESForm*>)."""
        if form_id in self._forms:
            return self._forms[form_id]
        with self._lock:
            table = self.p.read_pointer(self.global_addr("forms"))
            if not table:
                raise CreationError("form table not ready")
            cap = struct.unpack("<I", self.p.read(table + 0x0C, 4))[0]
            entries = self.p.read_pointer(table + 0x28)
            if not entries or not 0 < cap <= 1 << 24:
                raise CreationError("form table not ready")
            raw = self.p.read(entries, cap * 0x18)  # entry: u32 key, pad, TESForm* value, next*
            if not raw:
                raise CreationError("can't read form table")
            want = struct.pack("<I", form_id)
            for m in re.finditer(re.escape(want), raw):
                i = m.start()
                if i % 0x18:
                    continue
                nxt = struct.unpack_from("<Q", raw, i + 0x10)[0]
                obj = struct.unpack_from("<Q", raw, i + 8)[0]
                if nxt and obj:  # next == 0 marks an empty slot
                    self._forms[form_id] = obj
                    return obj
        raise CreationError(f"form {form_id:X} not found")

    def rtti_name(self, vtable: int) -> str | None:
        """MSVC RTTI class name of a vtable: vtable[-1] is the CompleteObjectLocator,
        whose +0xC is the TypeDescriptor's RVA; the mangled name sits at +0x10."""
        if not vtable:
            return None
        col = self.p.read_pointer(vtable - 8)
        mod = self.p.module(self.p.name)
        raw = self.p.read(col + 0xC, 4) if col and mod else None
        if not raw:
            return None
        name = self.p.read(mod.base + struct.unpack("<I", raw)[0] + 0x10, 96)
        return name.split(b"\0")[0].decode("ascii", "replace") if name else None

    # ------------------------------------------------------------------ inventory
    def inventory_count(self, form_id: int) -> int:
        """Address of the player's countDelta for an item (on top of the base container,
        which for the player holds no gold). The item must be in the inventory already."""
        pr, p = self.prof, self.p
        ref = self.player()
        node = p.read_pointer(ref + pr["extra_list"])
        changes = None
        for _ in range(256):
            if not node:
                break
            if self.rtti_name(p.read_pointer(node) or 0) == ".?AVExtraContainerChanges@@":
                changes = p.read_pointer(node + pr["changes_ptr"])
                break
            node = p.read_pointer(node + pr["extra_next"])
        if not changes:
            raise CreationError("inventory not found")
        lst = p.read_pointer(changes)  # InventoryChanges.entryList -> BSSimpleList (inline head)
        for _ in range(4096):
            if not lst:
                break
            entry = p.read_pointer(lst)
            if entry:
                obj = p.read_pointer(entry)
                fid = p.read(obj + pr["form_id"], 4) if obj else None
                if fid and struct.unpack("<I", fid)[0] == form_id:
                    return entry + pr["count_delta"]
            lst = p.read_pointer(lst + 8)
        raise CreationError(f"item {form_id:X} not in inventory")

    # ------------------------------------------------------------------ actor values
    def base_av(self, av: int) -> int:
        """Address of the player's base value for actor value `av`. Base values live in
        a small map: a key string of AV indices and a parallel float array."""
        p, ref = self.p, self.player()
        keys = p.read_pointer(ref + self.prof["av_storage"])
        vals = p.read_pointer(ref + self.prof["av_storage"] + 8)
        if not keys or not vals:
            raise CreationError("actor values not ready")
        raw = p.read(keys, 256) or b""
        raw = raw.split(b"\0")[0]
        i = raw.find(bytes([av + 1]))  # keys are stored +1 (AV 0 would end the string)
        if i < 0:
            raise CreationError(f"actor value {av:X} has no base value")
        return vals + 4 * i

    # ------------------------------------------------------------------ terms
    def term(self, t: str) -> int:
        """A pointer-syntax term: $global, form(ID), inv(ID) or av(ID) (IDs in hex)."""
        tl = t.lower()
        if tl.startswith("$"):
            return self.global_addr(tl[1:])
        m = re.fullmatch(r"(form|inv|av)\((?:0x)?([0-9a-f]+)\)", tl)
        if not m:
            raise CreationError(f"bad term: {t}")
        n = int(m.group(2), 16)
        return {"form": self.form, "inv": self.inventory_count, "av": self.base_av}[m.group(1)](n)
