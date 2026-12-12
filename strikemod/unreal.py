"""External Unreal Engine 4.25+/5 resolver: object and property names through UE reflection.

Path syntax (after the `ue:` prefix):
    GEngine>GameInstance>LocalPlayers[0]>PlayerController>AcknowledgedPawn>Health
    @FGCharacterPlayer>mHealthComponent>mCurrentHealth

- The head is an exported global pointer (`GEngine`, any module's export by its plain name)
  or `@Class`: the first live instance of that class or of a subclass (no CDOs).
- Each `>Name` reads the object pointer at the current address and moves to the property
  `Name` of that object (looked up in its class chain). `Outer` is the object's outer.
- `Name[3]` / `Name[*]` index a TArray of object pointers.
- A trailing `+hex` (handled by memory.py) reaches into an inline struct.

Offsets of the engine structs differ between engine versions, so they are detected once from
objects every game has (GEngine and its class chain) instead of being hard-coded.
"""
from __future__ import annotations

import re
import struct
import threading

import numpy as np


class UEError(Exception):
    pass


OBJ_CLASS, OBJ_NAME, OBJ_OUTER = 0x10, 0x18, 0x20   # UObjectBase (stable since UE4)
CHUNK = 64 * 1024                                     # FChunkedFixedUObjectArray elements per chunk


def _exports(p, mod) -> dict[str, int]:
    """name -> absolute address of a loaded module's PE exports (undecorated name as key too)."""
    d = p.read(mod.base, 0x1000)
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    erva, esize = struct.unpack_from("<II", d, pe + 24 + 112)
    if not erva:
        return {}
    e = p.read(mod.base + erva, esize)
    if not e:
        return {}
    nfun, nnames, afun, anam, aord = struct.unpack_from("<IIIII", e, 20)
    rd = lambda rva, n: p.read(mod.base + rva, n)
    funs = struct.unpack(f"<{nfun}I", rd(afun, 4 * nfun))
    names = struct.unpack(f"<{nnames}I", rd(anam, 4 * nnames))
    ords = struct.unpack(f"<{nnames}H", rd(aord, 2 * nnames))
    blob_lo = min(names) if names else 0
    blob = rd(blob_lo, max(names) - blob_lo + 256) if names else b""
    out = {}
    for nr, o in zip(names, ords):
        s = blob[nr - blob_lo:blob.index(b"\0", nr - blob_lo)].decode("ascii", "replace")
        a = mod.base + funs[o]
        out[s] = a
        m = re.match(r"\?(\w+)@@3", s)  # ?GEngine@@3PEAVUEngine@@EA -> GEngine (data symbols)
        if m:
            out.setdefault(m.group(1), a)
    return out


class Unreal:
    def __init__(self, proc):
        self.p = proc
        self._lock = threading.Lock()
        self._exp: dict[str, int] | None = None
        self._blocks: int | None = None      # address of FNameEntryAllocator::Blocks[0]
        self._names: dict[int, str] = {}
        self._lay: dict | None = None
        self._props: dict[int, dict[str, tuple[int, int]]] = {}  # struct -> name -> (offset, FField)
        self._classes: dict[str, int] = {}
        self._insts: dict[str, int] = {}

    # ------------------------------------------------------------------ basics
    def _u64(self, a):
        return self.p.read_pointer(a) if a else None

    def exports(self) -> dict[str, int]:
        if self._exp is None:
            exp = {}
            for m in self.p.modules():
                if m.name.lower().endswith((".exe", ".dll")) and ("Core" in m.name or "Engine" in m.name
                                                                 or m.name.lower().endswith(".exe")):
                    try:
                        exp.update({k: v for k, v in _exports(self.p, m).items() if k not in exp})
                    except Exception:
                        pass
            self._exp = exp
        return self._exp

    def _export(self, *keys) -> int:
        exp = self.exports()
        for k in keys:
            if k in exp:
                return exp[k]
        raise UEError(f"export not found: {keys[0]} (monolithic build? only modular UE builds export it)")

    # ------------------------------------------------------------------ FName
    def _find_blocks(self) -> int:
        """FNamePool lives in Core's data section; Blocks[0] points at the 'None' entry."""
        core = [m for m in self.p.modules() if "core" in m.name.lower() and "uobject" not in m.name.lower()]
        for m in core or self.p.modules():
            for r in self.p.regions(writable_only=True, include_mapped=False):
                if not (m.base <= r.base < m.base + m.size):
                    continue
                d = self.p.read(r.base, r.size)
                if not d:
                    continue
                a = np.frombuffer(d[:len(d) // 8 * 8], "<u8")
                for i in np.flatnonzero((a > 0x10000) & (a < 0x7FFFFFFFFFFF) & (a % 2 == 0)):
                    ptr = int(a[i])
                    h = self.p.read(ptr, 8)
                    if h and h[2:6] == b"None" and struct.unpack_from("<H", h)[0] >> 6 == 4:
                        nxt = int(a[i + 1]) if i + 1 < a.size else 0
                        if nxt == 0 or self.p.read(nxt, 2):
                            return r.base + int(i) * 8
        raise UEError("FNamePool not found")

    def name(self, idx: int) -> str:
        if idx in self._names:
            return self._names[idx]
        if self._blocks is None:
            self._blocks = self._find_blocks()
        blk = self._u64(self._blocks + 8 * (idx >> 16))
        if not blk:
            return ""
        e = blk + 2 * (idx & 0xFFFF)
        h = self.p.read(e, 2)
        if not h:
            return ""
        hdr = struct.unpack("<H", h)[0]
        n, wide = hdr >> 6, hdr & 1
        raw = self.p.read(e + 2, n * (2 if wide else 1)) or b""
        s = raw.decode("utf-16-le" if wide else "latin-1", "replace")
        self._names[idx] = s
        return s

    def obj_name(self, obj: int) -> str:
        d = self.p.read(obj + OBJ_NAME, 8)
        if not d:
            return ""
        idx, num = struct.unpack("<II", d)
        s = self.name(idx)
        return f"{s}_{num - 1}" if num else s

    def class_of(self, obj: int) -> int:
        k = self._u64(obj + OBJ_CLASS)
        if not k:
            raise UEError(f"no object at {obj:X}")
        return k

    # ------------------------------------------------------------------ layout detection
    @property
    def lay(self) -> dict:
        if self._lay is None:
            self._lay = self._detect()
        return self._lay

    def _detect(self) -> dict:
        eng = self._u64(self._export("GEngine"))
        if not eng:
            raise UEError("GEngine is null (game still starting?)")
        k = self.class_of(eng)                      # GameEngine (or a game subclass)
        lay = {}
        # UStruct::SuperStruct: the pointer in the class whose chain ends at 'Object'
        for off in range(0x28, 0x80, 8):
            cur, chain = k, []
            for _ in range(8):
                cur = self._u64(cur + off)
                if not cur:
                    break
                chain.append(self.obj_name(cur))
            if "Engine" in chain and chain[-1:] == ["Object"]:
                lay["super"] = off
                break
        else:
            raise UEError("UStruct layout not recognised")
        # ChildProperties (FField*), FField::Next / NamePrivate, FProperty::Offset_Internal:
        # find the combination under which UEngine has a property 'GameViewport'
        engine_cls = k
        while self.obj_name(engine_cls) != "Engine":
            engine_cls = self._u64(engine_cls + lay["super"])
        for cp in range(lay["super"] + 8, lay["super"] + 0x30, 8):
            first = self._u64(engine_cls + cp)
            if not first or not self.p.read(first, 8):
                continue
            for nxt, nm in ((0x20, 0x28), (0x18, 0x20), (0x28, 0x30)):
                names, f = [], first
                for _ in range(400):
                    d = self.p.read(f + nm, 8)
                    if not d:
                        break
                    names.append((self.name(struct.unpack_from("<I", d)[0]), f))
                    f = self._u64(f + nxt)
                    if not f:
                        break
                hit = [ff for n, ff in names if n == "GameViewport"]
                if hit:
                    lay.update(children=cp, next=nxt, fname=nm)
                    # Offset_Internal: the int where GEngine + it holds a GameViewportClient
                    for oo in (0x44, 0x4C, 0x50, 0x54, 0x3C):
                        off = struct.unpack("<i", self.p.read(hit[0] + oo, 4))[0]
                        if 0x28 <= off < 0x4000:
                            vp = self._u64(eng + off)
                            if vp and "ViewportClient" in self.obj_name(self.class_of(vp)):
                                lay["offset"] = oo
                                return lay
        raise UEError("FProperty layout not recognised")

    # ------------------------------------------------------------------ properties
    def _own_props(self, st: int) -> dict[str, tuple[int, int]]:
        if st in self._props:
            return self._props[st]
        lay, out = self.lay, {}
        f = self._u64(st + lay["children"])
        for _ in range(4096):
            if not f:
                break
            d = self.p.read(f + lay["fname"], 4)
            if not d:
                break
            n = self.name(struct.unpack("<I", d)[0])
            off = struct.unpack("<i", self.p.read(f + lay["offset"], 4))[0]
            out.setdefault(n, (off, f))
            f = self._u64(f + lay["next"])
        self._props[st] = out
        return out

    def prop(self, cls: int, name: str) -> tuple[int, int]:
        cur, depth = cls, 0
        while cur and depth < 64:
            pr = self._own_props(cur)
            if name in pr:
                return pr[name]
            cur, depth = self._u64(cur + self.lay["super"]), depth + 1
        raise UEError(f"property not found: {name}")

    def props_of(self, obj: int) -> dict[str, int]:
        """Every property name -> offset of an object (tooling)."""
        out, cur = {}, self.class_of(obj)
        while cur:
            for n, (o, _) in self._own_props(cur).items():
                out.setdefault(n, o)
            cur = self._u64(cur + self.lay["super"])
        return out

    # ------------------------------------------------------------------ objects
    def objects(self):
        """Yield every live UObject pointer from GUObjectArray."""
        arr = self._export("GUObjectArray")
        objs, _pre, _mx, num = struct.unpack("<QQii", self.p.read(arr + 0x10, 24))
        item = 0x18
        for c in range((num + CHUNK - 1) // CHUNK):
            chunk = self._u64(objs + 8 * c)
            n = min(CHUNK, num - c * CHUNK)
            d = self.p.read(chunk, n * item) if chunk else None
            if not d:
                continue
            a = np.frombuffer(d, "<u8").reshape(-1, item // 8)[:, 0]
            for o in a[a != 0]:
                yield int(o)

    def find_class(self, name: str) -> int:
        if name in self._classes:
            return self._classes[name]
        with self._lock:
            for o in self.objects():
                k = self._u64(o + OBJ_CLASS)
                if k and self.obj_name(o) == name and self.obj_name(k).endswith("Class"):
                    self._classes[name] = o
                    return o
        raise UEError(f"class not found: {name}")

    def _is_a(self, k: int, target: int) -> bool:
        for _ in range(64):
            if not k:
                return False
            if k == target:
                return True
            k = self._u64(k + self.lay["super"])
        return False

    def instance(self, cls_name: str) -> int:
        target = self.find_class(cls_name)
        for o in self.objects():
            k = self._u64(o + OBJ_CLASS)
            if k and self._is_a(k, target) and not self.obj_name(o).startswith("Default__"):
                return o
        raise UEError(f"no live {cls_name}")

    # ------------------------------------------------------------------ paths
    def resolve(self, path: str) -> int:
        addrs = self.resolve_all(path)
        if len(addrs) != 1:
            raise UEError("path matches several values ([*]); use resolve_all")
        return addrs[0]

    def resolve_all(self, path: str) -> list[int]:
        parts = [s.strip() for s in path.split(">")]
        head, hidx = _split_index(parts[0])
        if head.startswith("@"):
            box = self._instance_box(head[1:])
            addrs = [box]
        else:
            addrs = [self._export(head)]
        if hidx is not None:
            addrs = self._elements(addrs[0], hidx)
        for name in parts[1:]:
            fname, idx = _split_index(name)
            nxt = []
            for a in addrs:
                obj = self._u64(a)
                if not obj:
                    if len(addrs) > 1:
                        continue
                    raise UEError(f"null before '{name}' (not loaded in yet?)")
                if fname == "Outer":
                    fa = obj + OBJ_OUTER
                else:
                    off, _ = self.prop(self.class_of(obj), fname)
                    fa = obj + off
                nxt += self._elements(fa, idx) if idx is not None else [fa]
            addrs = nxt
        return addrs

    def _instance_box(self, cls_name: str) -> int:
        """Paths read a pointer at each step, so an @Class head resolves to a cell in the game
        that holds the instance: its own FUObjectItem in GUObjectArray. Re-found when the
        cached object is gone (level change)."""
        inst = self._insts.get(cls_name)
        if inst:
            cell = _Box.cell(self, inst)
            if self._u64(cell) == inst:
                return cell
        inst = self._insts[cls_name] = self.instance(cls_name)
        return _Box.cell(self, inst)

    def _elements(self, field_addr: int, index: str) -> list[int]:
        data = self._u64(field_addr)
        num = struct.unpack("<i", self.p.read(field_addr + 8, 4))[0]
        if not data or not 0 <= num <= 1 << 20:
            raise UEError("empty array")
        if index == "*":
            return [data + 8 * i for i in range(num)]
        i = int(index)
        if not 0 <= i < num:
            raise UEError(f"index {i} out of range")
        return [data + 8 * i]


class _Box:
    """A tiny buffer in our own process can't be read by read_pointer, so @Class heads resolve
    to the address of a pointer to the instance found inside the game itself: the instance's
    own entry in GUObjectArray (FUObjectItem.Object)."""

    @staticmethod
    def cell(ue: Unreal, inst: int) -> int:
        idx = struct.unpack("<i", ue.p.read(inst + 0xC, 4))[0]  # UObjectBase::InternalIndex
        arr = ue._export("GUObjectArray")
        objs = ue._u64(arr + 0x10)
        chunk = ue._u64(objs + 8 * (idx // CHUNK))
        return chunk + 0x18 * (idx % CHUNK)


def _split_index(s: str):
    m = re.fullmatch(r"(.+?)\[(\*|-?\d+)\]", s)
    return (m.group(1), m.group(2)) if m else (s, None)
