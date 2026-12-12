"""External reader for Unity *IL2CPP* games, by class and field name.

Address syntax (anywhere an address is accepted):
    il2cpp:ScheduleOne.PlayerScripts.Player.Local>Health>_CurrentHealth_k__BackingField
        Namespace.Class.staticField, then >field follows a pointer and reads that field
    il2cpp:@ScheduleOne.Money.MoneyManager>onlineBalance
        @Class = the live instance of that class (found once by scanning memory, cached,
        re-found if it dies). Handy for singletons whose static lives on a generic base.
    il2cpp:Game.Core.Services.Map{EconomyService}>_dollars
        dict{Class} = the value in a Dictionary whose object is of that class (short or full
        name). For service locators that keep every manager in one static dictionary.
  In field names, <Name>k__BackingField can be written as Name (auto-property shorthand).

Why names instead of offsets: games like this patch often; offsets move, names rarely do.

Layout (Unity 2021-6000 IL2CPP, x64):
  Il2CppClass: +0x10 name +0x18 namespace +0x40 element_class (=self) +0x48 castClass (=self)
               +0x58 parent +0x80 fields +0xB8 static_fields
  FieldInfo (0x20): +0 name +8 type (attrs u16 at type+8, 0x10 static, 0x40 literal)
                    +0x10 parent +0x18 offset (includes the 0x10 object header)
  Objects: +0 klass, +8 monitor; UnityEngine.Object.m_CachedPtr at +0x10 (0 = destroyed)
"""
from __future__ import annotations

import re
import struct
import threading

import numpy as np

C_NAME, C_NS, C_SELF, C_PARENT, C_FIELDS, C_STATICS = 0x10, 0x18, 0x40, 0x58, 0x80, 0xB8
F_SIZE = 0x20
ATTR_STATIC, ATTR_LITERAL = 0x10, 0x40
MEM_PRIVATE = 0x20000


class Il2CppError(Exception):
    pass


class Il2Cpp:
    def __init__(self, proc):
        self.p = proc
        self.classes: dict[str, list[int]] | None = None
        self._todo = []
        self._fields: dict[int, dict] = {}
        self._instances: dict[str, int] = {}
        self._lock = threading.Lock()

    def _u64(self, a):
        return self.p.read_pointer(a)

    def _cstr(self, a, n=96):
        d = self.p.read(a, n) if a else None
        if not d:
            return None
        s = d.split(b"\0")[0]
        return s.decode("ascii") if s and all(32 <= c < 127 for c in s) else None

    # ------------------------------------------------------------------ classes
    def _scan_region(self, r):
        d = self.p.read(r.base, r.size)
        if not d or len(d) < 0x100:
            return
        a = np.frombuffer(d, "<u8", count=len(d) // 8)
        own = np.uint64(r.base) + np.arange(a.size, dtype=np.uint64) * np.uint64(8)
        k_of = own - np.uint64(C_SELF)  # value both self-pointers must hold
        for i in np.flatnonzero((a[:-1] == k_of[:-1]) & (a[1:] == k_of[:-1])):
            k = int(k_of[i])
            off = k - r.base
            if off >= 0:
                name_p, ns_p = struct.unpack_from("<QQ", d, off + C_NAME)
            else:
                name_p, ns_p = self._u64(k + C_NAME), self._u64(k + C_NS)
            name = self._cstr(name_p)
            if not name:
                continue
            ns = self._cstr(ns_p) or ""
            self.classes.setdefault(f"{ns}.{name}" if ns else name, []).append(k)

    def _region_order(self):
        """IL2CPP allocates classes in a few big metadata blocks. GameAssembly's data section
        holds TypeInfo pointers into them, so scan the regions those pointers land in first."""
        regs = [r for r in self.p.regions(writable_only=True) if r.type == MEM_PRIVATE]
        bases = np.array([r.base for r in regs], dtype=np.uint64)
        ends = bases + np.array([r.size for r in regs], dtype=np.uint64)
        hits = np.zeros(len(regs), dtype=np.int64)
        ga = self.p.module("GameAssembly.dll")
        if ga and len(regs):
            for r in self.p.regions(writable_only=True):
                if not (ga.base <= r.base < ga.base + ga.size):
                    continue
                d = self.p.read(r.base, r.size)
                if not d:
                    continue
                v = np.frombuffer(d, "<u8", count=len(d) // 8)
                idx = np.searchsorted(bases, v, side="right") - 1
                ok = (idx >= 0) & (v < ends[np.clip(idx, 0, None)])
                hits += np.bincount(idx[ok], minlength=len(regs))
        order = sorted(range(len(regs)), key=lambda i: (-hits[i], regs[i].size))
        return [regs[i] for i in order]

    def index(self, want: set[str] | None = None):
        with self._lock:
            if self.classes is None:
                self.classes = {}
                self._todo = self._region_order()
            while self._todo and (want is None or not want <= self.classes.keys()):
                self._scan_region(self._todo.pop(0))
            return self.classes

    def find_class(self, name: str) -> int:
        cls = self.index({name}).get(name)
        if not cls:
            raise Il2CppError(f"class not found: {name}")
        for k in cls:  # duplicates (e.g. generic copies): prefer one with fields
            if self._class_fields(k):
                return k
        return cls[0]

    # ------------------------------------------------------------------ fields
    def _class_fields(self, k: int) -> dict:
        if k in self._fields:
            return self._fields[k]
        out = {}
        arr = self._u64(k + C_FIELDS)
        if arr:
            for i in range(2048):
                raw = self.p.read(arr + i * F_SIZE, F_SIZE)
                if not raw or len(raw) < F_SIZE:
                    break
                name_p, typ, parent, offset = struct.unpack("<QQQi", raw[:0x1C])
                if parent != k:
                    break
                name = self._cstr(name_p)
                attrs = self.p.read(typ + 8, 2) if typ else None
                attrs = struct.unpack("<H", attrs)[0] if attrs else 0
                if name and not attrs & ATTR_LITERAL:
                    out[name] = (offset, bool(attrs & ATTR_STATIC))
        self._fields[k] = out
        return out

    def field(self, k: int, name: str):
        alt = f"<{name}>k__BackingField"
        cur, depth = k, 0
        while cur and depth < 32:
            f = self._class_fields(cur)
            for n in (name, alt):
                if n in f:
                    return f[n][0], f[n][1], cur
            cur, depth = self._u64(cur + C_PARENT), depth + 1
        raise Il2CppError(f"field not found: {name}")

    def fields_of(self, class_name: str) -> dict:
        k, out = self.find_class(class_name), {}
        while k:
            for n, v in self._class_fields(k).items():
                out.setdefault(n, v)
            k = self._u64(k + C_PARENT)
        return out

    # ------------------------------------------------------------------ objects
    def class_of(self, obj: int) -> int:
        k = self._u64(obj)
        if not k or self._u64(k + C_SELF) != k:
            raise Il2CppError(f"no object at {obj:X}")
        return k

    def class_name(self, k: int) -> str:
        return self._cstr(self._u64(k + C_NAME)) or "?"

    def _alive(self, obj: int, k: int) -> bool:
        """A live Unity object: klass matches, and its native object (m_CachedPtr at +0x10)
        points back at it (ScriptingGCHandle, +0x28 on Unity 2022; scan a little to be safe).
        Plain heap scans also hit metadata that merely starts with the class pointer."""
        if self._u64(obj) != k:
            return False
        nat = self._u64(obj + 0x10)
        blob = self.p.read(nat, 0x60) if nat and nat % 8 == 0 else None
        if not blob or len(blob) < 0x60:
            return False
        return obj in struct.unpack("<12Q", blob)

    def instances_many(self, class_names) -> dict[str, list[int]]:
        """Live objects of several classes in ONE pass over the heap (the slow part is reading)."""
        ks = {self.find_class(n): n for n in class_names}
        want = np.array(sorted(ks), dtype=np.uint64)
        found: dict[str, list[int]] = {n: [] for n in class_names}
        for r in self.p.regions(writable_only=True):
            if r.type != MEM_PRIVATE:
                continue
            d = self.p.read(r.base, r.size)
            if not d:
                continue
            a = np.frombuffer(d, "<u8", count=len(d) // 8)
            for i in np.flatnonzero(np.isin(a[::2], want)) * 2:  # IL2CPP objects are 16-aligned
                obj = r.base + int(i) * 8
                k = int(a[i])
                if obj != k and self._alive(obj, k):
                    found[ks[k]].append(obj)
        for n, objs in found.items():
            if objs:
                self._instances[n] = objs[0]
        return found

    def instances(self, class_name: str) -> list[int]:
        return self.instances_many([class_name])[class_name]

    def instance(self, class_name: str) -> int:
        obj = self._instances.get(class_name)
        k = self.find_class(class_name)
        if obj and self._alive(obj, k):
            return obj
        objs = self.instances(class_name)
        if not objs:
            raise Il2CppError(f"no live {class_name} (not loaded in yet?)")
        self._instances[class_name] = objs[0]
        return objs[0]

    # ------------------------------------------------------------------ paths
    def resolve(self, path: str) -> int:
        parts = [s.strip() for s in path.split(">")]
        head = parts[0]
        if head.startswith("@"):
            addr_obj = self.instance(head[1:])
            if len(parts) == 1:
                raise Il2CppError("@Class needs a >field after it")
            obj, rest = addr_obj, parts[1:]
            off, static, owner = self.field(self.class_of(obj), rest[0])
            addr = self._static_base(owner) + off if static else obj + off
            rest = rest[1:]
        else:
            hm = re.fullmatch(r"(.+?)\{(.+)\}", head)  # Class.staticDict{ValueClass}
            cls, _, fname = (hm.group(1) if hm else head).rpartition(".")
            if not cls:
                raise Il2CppError("path must start with Class.staticField or @Class")
            k = self.find_class(cls)
            off, static, owner = self.field(k, fname)
            if not static:
                raise Il2CppError(f"{head} is not static")
            addr = self._static_base(owner) + off
            if hm:
                addr = self._dict_value(addr, hm.group(2))
            rest = parts[1:]
        for name in rest:
            obj = self._u64(addr)
            if not obj:
                raise Il2CppError(f"null before '{name}' (not loaded in yet?)")
            m = re.fullmatch(r"(.+?)\[(.+)\]", name)  # list[3] or list[indexField]
            dm = None if m else re.fullmatch(r"(.+?)\{(.+)\}", name)  # dict{ValueClass}
            fname = m.group(1) if m else dm.group(1) if dm else name
            off, static, owner = self.field(self.class_of(obj), fname)
            addr = self._static_base(owner) + off if static else obj + off
            if m:
                addr = self._element(obj, addr, m.group(2))
            elif dm:
                addr = self._dict_value(addr, dm.group(2))
        return addr

    def _dict_value(self, field_addr: int, cls: str) -> int:
        """Address of the value slot in the Dictionary<K, V> stored at field_addr whose object
        is of class `cls` (short or Namespace.Class). Reference keys and values only:
        entries are {int hash, int next, K key, V value}, 0x18 bytes, data at +0x20."""
        d = self._u64(field_addr)
        if not d:
            raise Il2CppError("null dictionary")
        dk = self.class_of(d)
        entries = self._u64(d + self.field(dk, "_entries")[0])
        count = struct.unpack("<i", self.p.read(d + self.field(dk, "_count")[0], 4))[0]
        if not entries or not 0 <= count <= 1 << 16:
            raise Il2CppError("dictionary not ready")
        raw = self.p.read(entries + 0x20, 0x18 * count) or b""
        for i in range(len(raw) // 0x18):
            h, val = struct.unpack_from("<i", raw, i * 0x18)[0], struct.unpack_from("<Q", raw, i * 0x18 + 0x10)[0]
            if h < 0 or not val:  # free slot
                continue
            try:
                k = self.class_of(val)
            except Il2CppError:
                continue
            ns = self._cstr(self._u64(k + C_NS)) or ""
            name = self.class_name(k)
            if cls in (name, f"{ns}.{name}"):
                return entries + 0x20 + i * 0x18 + 0x10
        raise Il2CppError(f"no {cls} in dictionary (not loaded in yet?)")

    def _element(self, owner_obj: int, field_addr: int, index: str) -> int:
        """Address of element [index] of the List<T> or array stored at field_addr."""
        if re.fullmatch(r"-?\d+", index):
            i = int(index)
        else:  # another field on the same object, e.g. hotbarSlots[_equippedSlotIndex]
            off, static, own = self.field(self.class_of(owner_obj), index)
            a = self._static_base(own) + off if static else owner_obj + off
            i = struct.unpack("<i", self.p.read(a, 4))[0]
        coll = self._u64(field_addr)
        if not coll:
            raise Il2CppError("null list")
        if self.class_name(self.class_of(coll)).startswith("List`"):
            size = struct.unpack("<i", self.p.read(coll + 0x18, 4))[0]
            coll = self._u64(coll + 0x10)  # List<T>._items (T[])
        else:
            size = struct.unpack("<i", self.p.read(coll + 0x18, 4))[0]  # array max_length
        if not 0 <= i < size:
            raise Il2CppError(f"index {i} out of range")
        return coll + 0x20 + 8 * i  # reference-type elements

    def _static_base(self, k: int) -> int:
        s = self._u64(k + C_STATICS)
        if not s:
            raise Il2CppError(f"{self.class_name(k)} statics not initialised yet")
        return s
