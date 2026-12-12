"""Low-level Windows process memory access (ctypes, no extra dependencies).

This is the same set of Win32 APIs Cheat Engine uses for user-mode scanning:
OpenProcess, VirtualQueryEx, ReadProcessMemory, WriteProcessMemory.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import re
import struct
from dataclasses import dataclass

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ACCESS = (PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION
          | PROCESS_QUERY_INFORMATION)

TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPMODULE = 0x8
TH32CS_SNAPMODULE32 = 0x10
INVALID_HANDLE = ctypes.c_void_p(-1).value

MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
MEM_IMAGE = 0x1000000
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100
PAGE_EXECUTE_READWRITE = 0x40
WRITABLE = {0x04, 0x08, 0x40, 0x80}  # RW, WRITECOPY, EXEC_RW, EXEC_WRITECOPY


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("th32ModuleID", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("GlblcntUsage", wt.DWORD),
                ("ProccntUsage", wt.DWORD), ("modBaseAddr", ctypes.c_void_p),
                ("modBaseSize", wt.DWORD), ("hModule", wt.HMODULE),
                ("szModule", ctypes.c_wchar * 256), ("szExePath", ctypes.c_wchar * 260)]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("PartitionId", wt.WORD),
                ("RegionSize", ctypes.c_size_t), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD)]


def _sig(fn, restype, *argtypes):
    fn.restype = restype
    fn.argtypes = argtypes


_sig(k32.OpenProcess, wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
_sig(k32.CloseHandle, wt.BOOL, wt.HANDLE)
_sig(k32.CreateToolhelp32Snapshot, wt.HANDLE, wt.DWORD, wt.DWORD)
_sig(k32.Process32FirstW, wt.BOOL, wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_sig(k32.Process32NextW, wt.BOOL, wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_sig(k32.Module32FirstW, wt.BOOL, wt.HANDLE, ctypes.POINTER(MODULEENTRY32W))
_sig(k32.Module32NextW, wt.BOOL, wt.HANDLE, ctypes.POINTER(MODULEENTRY32W))
_sig(k32.VirtualQueryEx, ctypes.c_size_t, wt.HANDLE, ctypes.c_void_p,
     ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t)
_sig(k32.ReadProcessMemory, wt.BOOL, wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
     ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
_sig(k32.WriteProcessMemory, wt.BOOL, wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
     ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
_sig(k32.VirtualProtectEx, wt.BOOL, wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
     wt.DWORD, ctypes.POINTER(wt.DWORD))
_sig(k32.IsWow64Process, wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.BOOL))
_sig(k32.GetExitCodeProcess, wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
_sig(u32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_sig(u32.EnumWindows, wt.BOOL, WNDENUMPROC, wt.LPARAM)
_sig(u32.GetWindowThreadProcessId, wt.DWORD, wt.HWND, ctypes.POINTER(wt.DWORD))
_sig(u32.IsWindowVisible, wt.BOOL, wt.HWND)
_sig(u32.GetWindowTextLengthW, ctypes.c_int, wt.HWND)
_sig(u32.GetWindowTextW, ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
_sig(u32.GetWindow, wt.HWND, wt.HWND, wt.UINT)


# ---------------------------------------------------------------- value types
# name -> (struct format, size). Byte is unsigned like Cheat Engine.
VALUE_TYPES = {
    "byte": ("<B", 1),
    "2 bytes": ("<h", 2),
    "4 bytes": ("<i", 4),
    "8 bytes": ("<q", 8),
    "float": ("<f", 4),
    "double": ("<d", 8),
}


def pack_value(value_type: str, value) -> bytes:
    if value_type == "aob":
        return parse_aob(str(value))[0]
    fmt, _ = VALUE_TYPES[value_type]
    if value_type in ("float", "double"):
        return struct.pack(fmt, float(value))
    v = int(float(value)) if not isinstance(value, int) else value
    # wrap so e.g. 4294967295 still fits a signed 4-byte slot
    bits = VALUE_TYPES[value_type][1] * 8
    v &= (1 << bits) - 1
    if fmt[-1].islower() and v >= 1 << (bits - 1):
        v -= 1 << bits
    return struct.pack(fmt, v)


def unpack_value(value_type: str, data: bytes):
    fmt, _ = VALUE_TYPES[value_type]
    return struct.unpack(fmt, data)[0]


def parse_aob(text: str) -> tuple[bytes, bytes]:
    """'89 41 ?? 8B' -> (bytes, mask) where mask byte 0 means wildcard."""
    tokens = text.replace(",", " ").split()
    if len(tokens) == 1 and len(tokens[0]) > 2:  # "8941??8B" style
        t = tokens[0]
        tokens = [t[i:i + 2] for i in range(0, len(t), 2)]
    data, mask = bytearray(), bytearray()
    for tok in tokens:
        if tok in ("?", "??", "*", "**"):
            data.append(0)
            mask.append(0)
        else:
            data.append(int(tok, 16))
            mask.append(1)
    if not data:
        raise ValueError("empty byte pattern")
    return bytes(data), bytes(mask)


def aob_regex(text: str) -> re.Pattern:
    data, mask = parse_aob(text)
    parts = [re.escape(bytes([b])) if m else b"." for b, m in zip(data, mask)]
    return re.compile(b"".join(parts), re.DOTALL)


# ---------------------------------------------------------------- processes
def is_admin() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def _window_titles() -> dict[int, str]:
    titles: dict[int, str] = {}

    @WNDENUMPROC
    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, 4):  # GW_OWNER
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wt.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        titles.setdefault(pid.value, buf.value)
        return True

    u32.EnumWindows(cb, 0)
    return titles


def list_processes() -> list[dict]:
    """All processes; ones with a visible window come first (like CE's Applications tab)."""
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE:
        return []
    titles = _window_titles()
    out = []
    me = os.getpid()
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            pid = e.th32ProcessID
            if pid > 4 and pid != me:
                out.append({"pid": pid, "name": e.szExeFile, "title": titles.get(pid, "")})
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    out.sort(key=lambda p: (p["title"] == "", p["name"].lower()))
    return out


def find_process(name: str) -> int | None:
    name = name.lower()
    for p in list_processes():
        if p["name"].lower() == name:
            return p["pid"]
    return None


@dataclass
class Region:
    base: int
    size: int
    protect: int
    type: int


@dataclass
class Module:
    name: str
    base: int
    size: int
    path: str


class MemoryError_(Exception):
    pass


class Process:
    def __init__(self, pid: int, name: str = ""):
        self.pid = pid
        self.name = name
        self.handle = k32.OpenProcess(ACCESS, False, pid)
        if not self.handle:
            err = ctypes.get_last_error()
            hint = " (try running StrikeMod as administrator)" if err == 5 else ""
            raise MemoryError_(f"OpenProcess failed, error {err}{hint}")
        wow = wt.BOOL()
        k32.IsWow64Process(self.handle, ctypes.byref(wow))
        self.is32 = bool(wow.value)
        self.pointer_size = 4 if self.is32 else 8
        self._modules: list[Module] | None = None

    def close(self):
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None

    def alive(self) -> bool:
        code = wt.DWORD()
        return bool(self.handle) and bool(k32.GetExitCodeProcess(self.handle, ctypes.byref(code))) \
            and code.value == 259  # STILL_ACTIVE

    # ---- raw access
    def read(self, address: int, size: int) -> bytes | None:
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.handle, ctypes.c_void_p(address), buf, size,
                                     ctypes.byref(got)):
            if got.value == 0:
                return None
        return buf.raw[:got.value] if got.value != size else buf.raw

    def write(self, address: int, data: bytes) -> bool:
        written = ctypes.c_size_t()
        if k32.WriteProcessMemory(self.handle, ctypes.c_void_p(address), data, len(data),
                                  ctypes.byref(written)):
            return True
        # Code pages are read-only: unprotect, write, restore (needed for byte patches).
        old = wt.DWORD()
        if not k32.VirtualProtectEx(self.handle, ctypes.c_void_p(address), len(data),
                                    PAGE_EXECUTE_READWRITE, ctypes.byref(old)):
            return False
        ok = k32.WriteProcessMemory(self.handle, ctypes.c_void_p(address), data, len(data),
                                    ctypes.byref(written))
        k32.VirtualProtectEx(self.handle, ctypes.c_void_p(address), len(data), old.value,
                             ctypes.byref(wt.DWORD()))
        return bool(ok)

    def read_value(self, address: int, value_type: str, length: int = 0):
        if value_type == "aob":
            data = self.read(address, max(length, 1))
            return None if data is None else data.hex(" ").upper()
        size = VALUE_TYPES[value_type][1]
        data = self.read(address, size)
        if data is None or len(data) < size:
            return None
        return unpack_value(value_type, data)

    def write_value(self, address: int, value_type: str, value) -> bool:
        return self.write(address, pack_value(value_type, value))

    def read_pointer(self, address: int) -> int | None:
        data = self.read(address, self.pointer_size)
        if data is None or len(data) < self.pointer_size:
            return None
        return int.from_bytes(data, "little")

    # ---- layout
    def regions(self, writable_only=True, include_mapped=False):
        mbi = MEMORY_BASIC_INFORMATION()
        addr = 0
        limit = 0x7FFFFFFF if self.is32 else 0x7FFFFFFFFFFF
        while addr < limit:
            if not k32.VirtualQueryEx(self.handle, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                      ctypes.sizeof(mbi)):
                break
            base = mbi.BaseAddress or 0
            size = mbi.RegionSize
            p = mbi.Protect
            if (mbi.State == MEM_COMMIT and not p & PAGE_GUARD and p != PAGE_NOACCESS
                    and (mbi.Type != MEM_MAPPED or include_mapped)
                    and (not writable_only or (p & 0xFF) in WRITABLE)):
                yield Region(base, size, p, mbi.Type)
            nxt = base + size
            if nxt <= addr:
                break
            addr = nxt

    def modules(self, refresh=False) -> list[Module]:
        if self._modules is not None and not refresh:
            return self._modules
        mods = []
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, self.pid)
        if snap != INVALID_HANDLE:
            try:
                e = MODULEENTRY32W()
                e.dwSize = ctypes.sizeof(e)
                ok = k32.Module32FirstW(snap, ctypes.byref(e))
                while ok:
                    mods.append(Module(e.szModule, e.modBaseAddr or 0, e.modBaseSize, e.szExePath))
                    ok = k32.Module32NextW(snap, ctypes.byref(e))
            finally:
                k32.CloseHandle(snap)
        self._modules = mods
        return mods

    def module(self, name: str) -> Module | None:
        n = name.lower()
        for refresh in (False, True):
            for m in self.modules(refresh):
                if m.name.lower() == n:
                    return m
        return None

    def address_label(self, address: int) -> str:
        """'game.exe+1A2B' if inside a module, else plain hex (like CE's green addresses)."""
        for m in self.modules():
            if m.base <= address < m.base + m.size:
                return f"{m.name}+{address - m.base:X}"
        return f"{address:X}"

    # ---- address expressions:  game.exe+1234,  [[game.exe+10]+8]+4C,  7FF6A000
    def mono(self):
        """Unity Mono class/field resolver for this process (see mono.py)."""
        if getattr(self, "_mono", None) is None:
            from .mono import Mono
            self._mono = Mono(self)
        return self._mono

    def unreal(self):
        """Unreal Engine object/property resolver for this process (see unreal.py)."""
        if getattr(self, "_unreal", None) is None:
            from .unreal import Unreal
            self._unreal = Unreal(self)
        return self._unreal

    def il2cpp(self):
        """Unity IL2CPP class/field resolver for this process (see il2cpp.py)."""
        if getattr(self, "_il2cpp", None) is None:
            from .il2cpp import Il2Cpp
            self._il2cpp = Il2Cpp(self)
        return self._il2cpp

    def resolve_all(self, expr: str) -> list[int]:
        """Every address an expression names: one for most, one per element for a
        Mono `list[*]` path. Empty when it can't be resolved yet."""
        e = expr.strip().replace(" ", "")
        if e.lower().startswith("mono:") and "[*]" in e:
            from .mono import MonoError
            try:
                return self.mono().resolve_all(e[5:])
            except MonoError as ex:
                if "not found" in str(ex):
                    raise ValueError(str(ex))
                return []
        if e.lower().startswith("ue:") and "[*]" in e:
            from .unreal import UEError
            try:
                return self.unreal().resolve_all(e[3:])
            except UEError as ex:
                if "not found" in str(ex):
                    raise ValueError(str(ex))
                return []
        a = self.resolve(e)
        return [] if a is None else [a]

    def resolve(self, expr: str) -> int | None:
        expr = expr.strip().replace(" ", "")
        if not expr:
            return None
        if expr.lower().startswith(("il2cpp:", "mono:", "ue:")):
            kind, _, body = expr.partition(":")
            body, extra = _split_tail_offset(body)  # e.g. ...>jetFuel+4 (a field inside a struct)
            a = self._resolve_named(kind.lower(), body)
            return None if a is None else a + extra
        return self._resolve_plain(expr)

    def _resolve_named(self, kind: str, body: str) -> int | None:
        if kind == "ue":
            from .unreal import UEError
            try:
                return self.unreal().resolve(body)
            except UEError as e:
                if "not found" in str(e):
                    raise ValueError(str(e))
                return None
        if kind == "il2cpp":
            from .il2cpp import Il2CppError
            try:
                return self.il2cpp().resolve(body)
            except Il2CppError as e:
                if "not found" in str(e):
                    raise ValueError(str(e))
                return None
        from .mono import MonoError
        try:
            return self.mono().resolve(body)
        except MonoError as e:
            if "not found" in str(e):
                raise ValueError(str(e))
            return None  # null pointer on the way: not loaded in yet

    def _resolve_plain(self, expr: str) -> int | None:
        while "[" in expr:
            j = expr.find("]")
            if j < 0:
                raise ValueError("unbalanced brackets")
            i = expr.rfind("[", 0, j)
            if i < 0:
                raise ValueError("unbalanced brackets")
            inner = self.resolve(expr[i + 1:j])
            if inner is None:
                return None
            ptr = self.read_pointer(inner)
            if ptr is None:
                return None
            expr = expr[:i] + f"{ptr:X}" + expr[j + 1:]
        total = 0
        for sign, term in re.findall(r"([+-]?)([^+-]+)", expr):
            val = self._term(term)
            if val is None:
                return None
            total = total - val if sign == "-" else total + val
        return total

    def creation(self):
        """Bethesda Creation Engine helpers ($player, form(), inv(), av(); see creation.py)."""
        if getattr(self, "_creation", None) is None:
            from .creation import Creation
            self._creation = Creation(self)
        return self._creation

    def _term(self, term: str) -> int | None:
        t = term.strip('"')
        if re.fullmatch(r"(0x)?[0-9a-fA-F]+", t):
            return int(t, 16)
        if t.startswith("$") or "(" in t:
            from .creation import CreationError
            try:
                return self.creation().term(t)
            except CreationError as e:
                if "unknown" in str(e) or "bad term" in str(e) or "profile" in str(e):
                    raise ValueError(str(e))
                return None  # not loaded in yet / item not owned
        m = self.module(t)
        if m is None:
            raise ValueError(f"unknown module or bad number: {t}")
        return m.base

    def aob_scan(self, pattern: str, module: str | None = None) -> list[int]:
        rx = aob_regex(pattern)
        if module:
            m = self.module(module)
            if not m:
                raise ValueError(f"module not found: {module}")
            spans = [(m.base, m.size)]
        else:
            spans = [(r.base, r.size) for r in self.regions(writable_only=False)]
        hits = []
        for base, size in spans:
            data = self.read(base, size)
            if not data:
                continue
            hits.extend(base + mt.start() for mt in rx.finditer(data))
        return hits


VK = {**{f"F{i}": 0x6F + i for i in range(1, 25)},
      **{f"NUM{i}": 0x60 + i for i in range(10)},
      **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
      **{str(d): 0x30 + d for d in range(10)},
      "INSERT": 0x2D, "DELETE": 0x2E, "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21,
      "PAGEDOWN": 0x22, "NUMADD": 0x6B, "NUMSUB": 0x6D, "NUMMUL": 0x6A, "NUMDIV": 0x6F}
MODS = {"CTRL": 0x11, "SHIFT": 0x10, "ALT": 0x12}


def _split_tail_offset(body: str) -> tuple[str, int]:
    """'A.b>c>field+4' -> ('A.b>c>field', 4). Field names never contain + or -."""
    last = body.rsplit(">", 1)[-1]
    m = re.search(r"([+-])(?:0x)?([0-9A-Fa-f]+)$", last)
    if not m or m.start() == 0:
        return body, 0
    n = int(m.group(2), 16)
    return body[:len(body) - len(m.group(0))], -n if m.group(1) == "-" else n


def hotkey_down(combo: str) -> bool:
    """'CTRL+F1' -> True while every key in it is held."""
    keys = [k.strip().upper() for k in combo.split("+") if k.strip()]
    if not keys:
        return False
    for k in keys:
        vk = MODS.get(k) or VK.get(k)
        if vk is None or not u32.GetAsyncKeyState(vk) & 0x8000:
            return False
    return True
