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

Two runtimes, picked by which module the game loaded (64-bit; see LAYOUTS):
  mono-2.0-bdwgc.dll (Unity 2017.1+ "MonoBleedingEdge"; checked on Raft)
  mono.dll           (legacy Unity Mono 2.x; checked on The Forest)
  MonoClass:  +0 element_class (=self) +8 cast_class (=self) +0x30 parent
              +0x48 name +0x50 name_space +0x5C vtable_size
              fields: +0x98 bdwgc / +0xA8 legacy; runtime_info: +0xD0 / +0xF8
  MonoClassField (0x20 bytes): +0 type +8 name +0x10 parent +0x18 offset
  MonoVTable: +0 klass; static data pointer at +0x48 + 8*vtable_size (bdwgc)
              or at +0x18 (legacy)
"""
from __future__ import annotations

import struct
import threading

import numpy as np

K_PARENT, K_NAME, K_NS, K_VTSIZE = 0x30, 0x48, 0x50, 0x5C
F_SIZE = 0x20
STATIC_ATTR = 0x10

# fields: MonoClass.fields; rtinfo: MonoClass.runtime_info;
# vt_data: fixed offset of the static-data pointer in MonoVTable, or None = after the slots
LAYOUTS = {
    "bdwgc": {"fields": 0x98, "rtinfo": 0xD0, "vt_data": None},
    "legacy": {"fields": 0xA8, "rtinfo": 0xF8, "vt_data": 0x18},
}
VT_SLOTS = 0x48  # bdwgc: MonoVTable.vtable[] starts here; statics follow the last slot
VT_SLOTS_NEW = 0x40  # newer bdwgc (Unity 2019.4+, e.g. House Flipper): MonoVTable lost a field


class MonoError(Exception):
    pass


def proc_has(proc, module: str) -> bool:
    try:
        return proc.module(module) is not None
    except Exception:
        return False


class Mono:
    def __init__(self, proc):
        self.p = proc
        self.classes: dict[str, list[int]] | None = None
        self._fields: dict[int, dict[str, tuple[int, bool]]] = {}
        self._lock = threading.Lock()
        self.indexing = False
        self._layout: dict | None = None
        self._vt_slots: int | None = None  # bdwgc vtable slot base, decided on first use

    @property
    def layout(self) -> dict:
        if self._layout is None:
            legacy = proc_has(self.p, "mono.dll") and not proc_has(self.p, "mono-2.0-bdwgc.dll")
            self._layout = LAYOUTS["legacy" if legacy else "bdwgc"]
        return self._layout

    # ------------------------------------------------------------------ helpers
    def _u64(self, a):
        return self.p.read_pointer(a)

    def _cstr(self, a, n=64):
        d = self.p.read(a, n) if a else None
        if not d:
            return None
        s = d.split(b"\0")[0]
        if not s:
            return None
        if all(32 <= c < 127 for c in s):
            return s.decode("ascii")
        # obfuscated builds (e.g. House Flipper) use non-ASCII names: accept valid UTF-8
        # without control characters, so random bytes still don't make it into the index
        try:
            t = s.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return t if all(ord(ch) >= 32 and not 0x7F <= ord(ch) < 0xA0 for ch in t) else None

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
        arr = self._u64(k + self.layout["fields"])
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
        """(offset, is_static, owning class), searching parent classes.
        `Name` also matches the auto-property backing field `<Name>k__BackingField`."""
        cur, depth = k, 0
        backing = f"<{name}>k__BackingField"
        while cur and depth < 32:
            f = self._class_fields(cur)
            for n in (name, backing):
                if n in f:
                    return f[n][0], f[n][1], cur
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
        lay = self.layout
        rt = self._u64(k + lay["rtinfo"])
        if not rt:
            raise MonoError("class has no runtime info yet (not initialised)")
        max_domain = struct.unpack("<H", self.p.read(rt, 2))[0]
        vts = [self._u64(rt + 8 + 8 * i) for i in range(max_domain + 1)]
        vtsize = struct.unpack("<i", self.p.read(k + K_VTSIZE, 4))[0]
        for vt in reversed(vts):  # Unity runs scripts in the newest (child) domain
            if vt and self._u64(vt) == k:
                data = (self._u64(vt + lay["vt_data"]) if lay["vt_data"] is not None
                        else self._vt_static_ptr(vt, vtsize))
                if data:
                    return data
        raise MonoError("static data not found")

    def _vt_static_ptr(self, vt: int, vtsize: int) -> int | None:
        """bdwgc keeps the statics pointer right after the vtable slots, but the slots start
        at 0x48 or 0x40 depending on the Mono build. Pick the base whose pointer is real data
        (aligned, non-executable read/write memory) and remember it once that is unambiguous."""
        if self._vt_slots is not None:
            return self._u64(vt + self._vt_slots + 8 * vtsize)
        found = {}
        for base in (VT_SLOTS, VT_SLOTS_NEW):
            d = self._u64(vt + base + 8 * vtsize)
            if d and self._is_data(d):
                found[base] = d
        if len(found) == 1:
            self._vt_slots = next(iter(found))
        return found.get(VT_SLOTS, found.get(VT_SLOTS_NEW))

    def _is_data(self, a: int) -> bool:
        if a % 8:
            return False
        from .memory import k32, MEMORY_BASIC_INFORMATION, MEM_COMMIT
        import ctypes
        mbi = MEMORY_BASIC_INFORMATION()
        if not k32.VirtualQueryEx(self.p.handle, ctypes.c_void_p(a), ctypes.byref(mbi),
                                  ctypes.sizeof(mbi)):
            return False
        return mbi.State == MEM_COMMIT and (mbi.Protect & 0xFF) in (0x04, 0x08)  # RW, WRITECOPY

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
        """Address of the last field in `path` (see module docstring)."""
        addrs = self.resolve_all(path)
        if len(addrs) != 1:
            raise MonoError("path matches several values ([*]); use resolve_all")
        return addrs[0]

    def resolve_all(self, path: str) -> list[int]:
        """Like resolve, but `list[*]` fans out over every element of a List<T> or array,
        so the result is one address per element (empty if the list is empty)."""
        parts = [s.strip() for s in path.split(">")]
        head = parts[0].rsplit(".", 1)
        if len(head) != 2:
            raise MonoError("path must start with Class.staticField")
        k = self.find_class(head[0])
        hname, hidx = _split_index(head[1])
        off, static, owner = self.field(k, hname)
        if not static:
            raise MonoError(f"{head[0]}.{hname} is not static")
        addrs = [self.static_data(owner) + off]
        if hidx is not None:
            addrs = self._elements(None, addrs[0], hidx)
        for name in parts[1:]:
            fname, idx = _split_index(name)
            nxt = []
            for addr in addrs:
                obj = self._u64(addr)
                if not obj:
                    if len(addrs) > 1:
                        continue  # one empty slot in a [*] fan-out: skip it
                    raise MonoError(f"null before '{name}' (not loaded in yet?)")
                off, static, owner = self.field(self.class_of(obj), fname)
                a = (self.static_data(owner) + off) if static else obj + off
                nxt += self._elements(obj, a, idx) if idx is not None else [a]
            addrs = nxt
        return addrs

    def _elements(self, owner_obj: int | None, field_addr: int, index: str) -> list[int]:
        """Element address(es) of the List<T> / array stored at field_addr: `3`, `*` (all),
        or the name of an int field on the same object (`slots[selectedIndex]`)."""
        coll = self._u64(field_addr)
        if not coll:
            raise MonoError("null list")
        size = struct.unpack("<i", self.p.read(coll + 0x18, 4))[0]  # List._size / array length
        vt = self._u64(coll)  # not class_of(): an array's class isn't self-referencing
        if self.class_name(self._u64(vt) or 0).startswith("List`"):
            coll = self._u64(coll + 0x10)  # List<T>._items (T[]); _size counts the used part
            if not coll:
                raise MonoError("null list")
        if not 0 <= size <= 1 << 20:
            raise MonoError("bad list size")
        if index == "*":
            return [coll + 0x20 + 8 * i for i in range(size)]
        if index.lstrip("-").isdigit():
            i = int(index)
        else:
            if owner_obj is None:
                raise MonoError("field index needs an object")
            off, static, own = self.field(self.class_of(owner_obj), index)
            a = (self.static_data(own) + off) if static else owner_obj + off
            i = struct.unpack("<i", self.p.read(a, 4))[0]
        if not 0 <= i < size:
            raise MonoError(f"index {i} out of range")
        return [coll + 0x20 + 8 * i]  # reference-type elements


def _split_index(name: str) -> tuple[str, str | None]:
    """'items[3]' -> ('items', '3'); 'items' -> ('items', None)."""
    if name.endswith("]") and "[" in name:
        i = name.index("[")
        return name[:i], name[i + 1:-1].strip()
    return name, None
