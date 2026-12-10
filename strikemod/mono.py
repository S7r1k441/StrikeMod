"""External reader for Unity *Mono* games (not IL2CPP), by class and field name.

Address syntax (usable anywhere an address is accepted):
    mono:Cheat.player>stats>stat_health>value
      Cheat.player   static field `player` of class `Cheat`
      >stats         follow the pointer, then field `stats` of whatever object is there
      ...            the last field's address is the result
    mono:Namespace.Class.field>...  for classes in a namespace

Works because Unity's Mono uses the Boehm GC, which doesn't move objects, and
because every object's first word is its vtable, whose first word is its class.
Field lookups walk parent classes, so inherited fields work.

Layout (Unity mono-2.0-bdwgc, 64-bit; checked on Raft):
  MonoClass:  +0 element_class (=self) +8 cast_class (=self) +0x30 parent
              +0x48 name +0x50 name_space +0x5C vtable_size +0x98 fields
              +0xD0 runtime_info
  MonoClassField (0x20 bytes): +0 type +8 name +0x10 parent +0x18 offset
  MonoVTable: +0 klass; static data pointer at +0x48 + 8*vtable_size
"""
from __future__ import annotations

import struct
import threading

import numpy as np

K_PARENT, K_NAME, K_NS, K_VTSIZE, K_FIELDS, K_RTINFO = 0x30, 0x48, 0x50, 0x5C, 0x98, 0xD0
F_SIZE = 0x20
VT_SLOTS = 0x48
STATIC_ATTR = 0x10


class MonoError(Exception):
    pass


class Mono:
    def __init__(self, proc):
        self.p = proc
        self.classes: dict[str, list[int]] | None = None
        self._fields: dict[int, dict[str, tuple[int, bool]]] = {}
        self._lock = threading.Lock()
        self.indexing = False

    # ------------------------------------------------------------------ helpers
    def _u64(self, a):
        return self.p.read_pointer(a)

    def _cstr(self, a, n=64):
        d = self.p.read(a, n) if a else None
        if not d:
            return None
        s = d.split(b"\0")[0]
        return s.decode("ascii") if all(32 <= c < 127 for c in s) else None

    # ------------------------------------------------------------------ class index
    def _scan_region(self, r):
        """Every MonoClass starts with two pointers to itself (element_class, cast_class)."""
        d = self.p.read(r.base, r.size)
        if not d or len(d) < 0x60:
            return
        a = np.frombuffer(d, "<u8", count=len(d) // 8)
        own = np.uint64(r.base) + np.arange(a.size, dtype=np.uint64) * np.uint64(8)
        for i in np.flatnonzero((a[:-1] == own[:-1]) & (a[1:] == own[:-1])):
            off = int(i) * 8
            k = r.base + off
            if off + K_NS + 8 <= len(d):
                name_p, ns_p = struct.unpack_from("<QQ", d, off + K_NAME)
            else:
                name_p, ns_p = self._u64(k + K_NAME), self._u64(k + K_NS)
            name = self._cstr(name_p)
            if not name:
                continue
            ns = self._cstr(ns_p) or ""
            self.classes.setdefault(f"{ns}.{name}" if ns else name, []).append(k)

    def index(self, want: set[str] | None = None):
        """Scan private memory smallest-region-first (class metadata lives in small
        mempool blocks) until every name in `want` is found, or everything if None."""
        with self._lock:
            if self.classes is None:
                self.classes = {}
                self._todo = sorted((r for r in self.p.regions(writable_only=True)
                                     if r.type == 0x20000), key=lambda r: r.size)  # MEM_PRIVATE
            self.indexing = True
            try:
                while self._todo and (want is None or not want <= self.classes.keys()):
                    self._scan_region(self._todo.pop(0))
            finally:
                self.indexing = False
            if not self.classes:
                raise MonoError("no Mono classes found (is this an IL2CPP game?)")
            return self.classes

    def find_class(self, name: str) -> int:
        cls = self.index({name}).get(name)
        if not cls:
            raise MonoError(f"class not found: {name}")
        if len(cls) == 1:
            return cls[0]
        # same name in several assemblies/generic copies: prefer the one with fields
        for k in cls:
            if self._class_fields(k):
                return k
        return cls[0]

    # ------------------------------------------------------------------ fields
    def _class_fields(self, k: int) -> dict[str, tuple[int, bool]]:
        if k in self._fields:
            return self._fields[k]
        out: dict[str, tuple[int, bool]] = {}
        arr = self._u64(k + K_FIELDS)
        if arr:
            for i in range(1024):
                fi = arr + i * F_SIZE
                raw = self.p.read(fi, F_SIZE)
                if not raw or len(raw) < F_SIZE:
                    break
                typ, name_p, parent, offset = struct.unpack("<QQQi", raw[:0x1C])
                if parent != k:
                    break
                name = self._cstr(name_p)
                attrs = self.p.read(typ + 8, 2) if typ else None
                static = bool(attrs and struct.unpack("<H", attrs)[0] & STATIC_ATTR)
                if name:
                    out[name] = (offset, static)
        self._fields[k] = out
        return out

    def field(self, k: int, name: str) -> tuple[int, bool, int]:
        """(offset, is_static, owning class), searching parent classes."""
        cur, depth = k, 0
        while cur and depth < 32:
            f = self._class_fields(cur)
            if name in f:
                return f[name][0], f[name][1], cur
            cur, depth = self._u64(cur + K_PARENT), depth + 1
        raise MonoError(f"field not found: {name}")

    def fields_of(self, class_name: str) -> dict:
        """All fields incl. inherited ones (for tooling / the UI)."""
        k, out = self.find_class(class_name), {}
        while k:
            for n, v in self._class_fields(k).items():
                out.setdefault(n, v)
            k = self._u64(k + K_PARENT)
        return out

    # ------------------------------------------------------------------ statics / objects
    def static_data(self, k: int) -> int:
        rt = self._u64(k + K_RTINFO)
        if not rt:
            raise MonoError("class has no runtime info yet (not initialised)")
        max_domain = struct.unpack("<H", self.p.read(rt, 2))[0]
        vts = [self._u64(rt + 8 + 8 * i) for i in range(max_domain + 1)]
        vtsize = struct.unpack("<i", self.p.read(k + K_VTSIZE, 4))[0]
        for vt in reversed(vts):  # Unity runs scripts in the newest (child) domain
            if vt and self._u64(vt) == k:
                data = self._u64(vt + VT_SLOTS + 8 * vtsize)
                if data:
                    return data
        raise MonoError("static data not found")

    def class_of(self, obj: int) -> int:
        vt = self._u64(obj)
        k = self._u64(vt) if vt else None
        if not k or self._u64(k) != k:
            raise MonoError(f"no object at {obj:X}")
        return k

    def class_name(self, k: int) -> str:
        return self._cstr(self._u64(k + K_NAME)) or "?"

    # ------------------------------------------------------------------ path resolution
    def resolve(self, path: str) -> int:
        parts = [s.strip() for s in path.split(">")]
        head = parts[0].rsplit(".", 1)
        if len(head) != 2:
            raise MonoError("path must start with Class.staticField")
        k = self.find_class(head[0])
        off, static, owner = self.field(k, head[1])
        if not static:
            raise MonoError(f"{head[0]}.{head[1]} is not static")
        addr = self.static_data(owner) + off
        for name in parts[1:]:
            obj = self._u64(addr)
            if not obj:
                raise MonoError(f"null before '{name}' (not loaded in yet?)")
            off, static, owner = self.field(self.class_of(obj), name)
            addr = (self.static_data(owner) + off) if static else obj + off
        return addr
