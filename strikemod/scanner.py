"""Cheat-Engine-style value scanner, vectorized with numpy.

First scan:  exact / bigger / smaller / between / unknown initial value / AOB
Next scan:   exact / not / bigger / smaller / between / increased / decreased /
             increased by / decreased by / changed / unchanged
"""
from __future__ import annotations

import threading
import time

import numpy as np

from .memory import Process, VALUE_TYPES, parse_aob, aob_regex

DTYPES = {"byte": np.dtype("u1"), "2 bytes": np.dtype("<i2"), "4 bytes": np.dtype("<i4"),
          "8 bytes": np.dtype("<i8"), "float": np.dtype("<f4"), "double": np.dtype("<f8")}

FIRST_SCAN_TYPES = ["exact", "bigger", "smaller", "between", "unknown"]
NEXT_SCAN_TYPES = ["exact", "not", "bigger", "smaller", "between", "increased", "decreased",
                   "increased_by", "decreased_by", "changed", "unchanged"]
NEEDS_VALUE = {"exact", "not", "bigger", "smaller", "between", "increased_by", "decreased_by"}

CHUNK = 32 * 1024 * 1024
MAX_RESULTS = 25_000_000
CLUSTER_GAP = 64 * 1024


class ScanCancelled(Exception):
    pass


def _parse_number(text: str, value_type: str):
    t = str(text).strip()
    if not t:
        raise ValueError("enter a value")
    if value_type in ("float", "double"):
        return float(t)
    if t.lower().startswith(("0x", "-0x")):
        return int(t, 16)
    return int(float(t))


def _float_tolerance(text: str) -> float:
    """CE 'rounded' matching: '100' matches 99.5..100.5, '1.25' matches 1.245..1.255."""
    t = str(text).strip()
    decimals = len(t.split(".", 1)[1]) if "." in t else 0
    return 0.5 * 10 ** -decimals


class Scanner:
    def __init__(self):
        self.value_type = "4 bytes"
        self.addresses: np.ndarray | None = None
        self.values: np.ndarray | None = None
        self.snapshot: list[tuple[int, bytes]] | None = None  # unknown-initial-value mode
        self.aob: tuple[bytes, bytes] | None = None
        self.count = 0
        self.scan_no = 0
        self.progress = 0.0
        self.running = False
        self.error = ""
        self.message = ""
        self.elapsed = 0.0
        self._cancel = False
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- control
    def reset(self):
        with self._lock:
            self.addresses = self.values = self.snapshot = self.aob = None
            self.count = self.scan_no = 0
            self.progress = 0.0
            self.error = self.message = ""

    def cancel(self):
        self._cancel = True

    def status(self) -> dict:
        return {"running": self.running, "progress": round(self.progress, 3), "count": self.count,
                "scan_no": self.scan_no, "error": self.error, "message": self.message,
                "value_type": self.value_type, "elapsed": round(self.elapsed, 2),
                "snapshot": self.snapshot is not None}

    def start(self, proc: Process, first: bool, **kw):
        if self.running:
            raise RuntimeError("a scan is already running")
        self.running, self._cancel = True, False
        self.error, self.message, self.progress = "", "", 0.0

        def run():
            t0 = time.perf_counter()
            try:
                (self._first if first else self._next)(proc, **kw)
                self.scan_no += 1
            except ScanCancelled:
                self.message = "Scan cancelled"
            except Exception as e:  # surfaced in the UI
                self.error = str(e)
            finally:
                self.elapsed = time.perf_counter() - t0
                self.progress = 1.0
                self.running = False

        threading.Thread(target=run, daemon=True).start()

    # ---------------------------------------------------------------- compare
    def _compare(self, cur, prev, scan_type, v1, v2, t1):
        is_float = cur.dtype.kind == "f"
        if scan_type == "unknown":
            return np.ones(cur.shape, bool)
        if scan_type in ("exact", "not"):
            if is_float:
                tol = _float_tolerance(t1)
                m = (cur >= v1 - tol) & (cur < v1 + tol)
            else:
                m = cur == v1
            return ~m if scan_type == "not" else m
        if scan_type == "bigger":
            return cur > v1
        if scan_type == "smaller":
            return cur < v1
        if scan_type == "between":
            lo, hi = min(v1, v2), max(v1, v2)
            return (cur >= lo) & (cur <= hi)
        if prev is None:
            raise ValueError("this scan type needs a previous scan")
        if scan_type == "increased":
            return cur > prev
        if scan_type == "decreased":
            return cur < prev
        if scan_type == "changed":
            return cur != prev
        if scan_type == "unchanged":
            return cur == prev
        if scan_type in ("increased_by", "decreased_by"):
            if is_float:
                d = cur.astype(np.float64) - prev
                d = d if scan_type == "increased_by" else -d
                tol = _float_tolerance(t1)
                return (d >= v1 - tol) & (d < v1 + tol)
            d = cur.astype(np.int64) - prev.astype(np.int64)
            return (d if scan_type == "increased_by" else -d) == v1
        raise ValueError(f"unknown scan type {scan_type}")

    def _values(self, scan_type, t1, t2):
        v1 = v2 = None
        if scan_type in NEEDS_VALUE:
            v1 = _parse_number(t1, self.value_type)
            if scan_type == "between":
                v2 = _parse_number(t2, self.value_type)
        return v1, v2

    def _tick(self, done, total):
        if self._cancel:
            raise ScanCancelled()
        self.progress = done / total if total else 1.0

    # ---------------------------------------------------------------- first scan
    def _first(self, proc: Process, value_type: str, scan_type: str, value1="", value2="",
               writable_only=True, fast_scan=True):
        self.reset()
        self.value_type = value_type
        regions = list(proc.regions(writable_only=writable_only))
        total = sum(r.size for r in regions) or 1
        done = 0

        if value_type == "aob":
            self._first_aob(proc, regions, total, value1)
            return

        dtype = DTYPES[value_type]
        size = dtype.itemsize
        align = (4 if dtype.kind == "f" else size) if fast_scan else 1
        align = min(align, size)
        v1, v2 = self._values(scan_type, value1, value2)

        if scan_type == "unknown":
            snap, count = [], 0
            for r in regions:
                for off in range(0, r.size, CHUNK):
                    n = min(CHUNK, r.size - off)
                    data = proc.read(r.base + off, n)
                    done += n
                    self._tick(done, total)
                    if data:
                        snap.append((r.base + off, data))
                        count += max(0, (len(data) - size) // align + 1)
            self.snapshot, self.count = snap, count
            self._align = align
            return

        addr_parts, val_parts, count = [], [], 0
        for r in regions:
            for off in range(0, r.size, CHUNK):
                n = min(CHUNK, r.size - off)
                base = r.base + off
                data = proc.read(base, n)
                done += n
                self._tick(done, total)
                if not data or len(data) < size:
                    continue
                for o in range(0, size, align):
                    cnt = (len(data) - o) // size
                    if cnt <= 0:
                        continue
                    view = np.frombuffer(data, dtype, count=cnt, offset=o)
                    idx = np.flatnonzero(self._compare(view, None, scan_type, v1, v2, value1))
                    if idx.size:
                        addr_parts.append(np.uint64(base + o) + idx.astype(np.uint64) * np.uint64(size))
                        val_parts.append(view[idx].copy())
                        count += idx.size
                        if count > MAX_RESULTS:
                            raise ValueError(f"over {MAX_RESULTS:,} results: use a more specific "
                                             "value or the 'unknown initial value' scan")
        self._store(addr_parts, val_parts, dtype)

    def _first_aob(self, proc, regions, total, pattern):
        self.aob = parse_aob(pattern)
        rx = aob_regex(pattern)
        hits, done = [], 0
        plen = len(self.aob[0])
        for r in regions:
            for off in range(0, r.size, CHUNK):
                n = min(CHUNK + plen - 1, r.size - off)  # overlap so matches can't straddle
                data = proc.read(r.base + off, n)
                done += min(CHUNK, r.size - off)
                self._tick(done, total)
                if data:
                    hits.extend(r.base + off + m.start() for m in rx.finditer(data)
                                if m.start() < CHUNK)
        self.addresses = np.array(sorted(set(hits)), dtype=np.uint64)
        self.values = None
        self.count = len(self.addresses)

    def _store(self, addr_parts, val_parts, dtype):
        if addr_parts:
            a = np.concatenate(addr_parts)
            v = np.concatenate(val_parts)
            order = np.argsort(a, kind="stable")
            self.addresses, self.values = a[order], v[order]
        else:
            self.addresses, self.values = np.empty(0, np.uint64), np.empty(0, dtype)
        self.count = int(self.addresses.size)

    # ---------------------------------------------------------------- next scan
    def _next(self, proc: Process, scan_type: str, value1="", value2=""):
        if self.snapshot is None and self.addresses is None:
            raise ValueError("do a first scan first")
        if self.value_type == "aob":
            self._next_aob(proc)
            return
        dtype = DTYPES[self.value_type]
        size = dtype.itemsize
        v1, v2 = self._values(scan_type, value1, value2)

        if self.snapshot is not None:
            total = sum(len(d) for _, d in self.snapshot) or 1
            done, addr_parts, val_parts, count = 0, [], [], 0
            for base, old in self.snapshot:
                new = proc.read(base, len(old))
                done += len(old)
                self._tick(done, total)
                if not new:
                    continue
                n = min(len(new), len(old))
                for o in range(0, size, self._align):
                    cnt = (n - o) // size
                    if cnt <= 0:
                        continue
                    cur = np.frombuffer(new, dtype, count=cnt, offset=o)
                    prev = np.frombuffer(old, dtype, count=cnt, offset=o)
                    idx = np.flatnonzero(self._compare(cur, prev, scan_type, v1, v2, value1))
                    if idx.size:
                        addr_parts.append(np.uint64(base + o) + idx.astype(np.uint64) * np.uint64(size))
                        val_parts.append(cur[idx].copy())
                        count += idx.size
                        if count > MAX_RESULTS:
                            raise ValueError(f"over {MAX_RESULTS:,} results: try 'changed' or "
                                             "'unchanged' to narrow it down first")
            self.snapshot = None
            self._store(addr_parts, val_parts, dtype)
            return

        addrs, prevs = self.addresses, self.values
        keep_a, keep_v = [], []
        clusters = self._clusters(addrs, size)
        done = 0
        for lo, hi in clusters:
            a = addrs[lo:hi]
            cur, ok = self._gather(proc, a, size, dtype)
            done += hi - lo
            self._tick(done, len(addrs))
            if cur is None:
                continue
            m = ok & self._compare(cur, prevs[lo:hi], scan_type, v1, v2, value1)
            keep_a.append(a[m])
            keep_v.append(cur[m])
        self._store(keep_a, keep_v, dtype)

    def _next_aob(self, proc):
        data, mask = self.aob
        pat = np.frombuffer(data, np.uint8)
        msk = np.frombuffer(mask, np.uint8).astype(bool)
        keep = []
        for lo, hi in self._clusters(self.addresses, len(data)):
            a = self.addresses[lo:hi]
            raw, ok = self._gather(proc, a, len(data), None)
            if raw is None:
                continue
            m = ok & np.all((raw == pat) | ~msk, axis=1)
            keep.append(a[m])
        self.addresses = np.concatenate(keep) if keep else np.empty(0, np.uint64)
        self.count = int(self.addresses.size)

    @staticmethod
    def _clusters(addrs: np.ndarray, size: int):
        """Split sorted addresses into spans that are cheap to read in one go."""
        if addrs.size == 0:
            return []
        breaks = np.flatnonzero(np.diff(addrs) > CLUSTER_GAP) + 1
        bounds = np.concatenate(([0], breaks, [addrs.size]))
        out = []
        for lo, hi in zip(bounds[:-1], bounds[1:]):
            lo, hi = int(lo), int(hi)
            while lo < hi:  # cap a single read at CHUNK bytes
                limit = addrs[lo] + np.uint64(CHUNK)
                cut = int(np.searchsorted(addrs[lo:hi], limit, side="left")) + lo
                cut = max(cut, lo + 1)
                out.append((lo, cut))
                lo = cut
        return out

    @staticmethod
    def _gather(proc: Process, a: np.ndarray, size: int, dtype):
        """Read `size` bytes at each address in `a` (sorted, one cluster).
        Returns (values or raw (n,size) bytes, ok-mask)."""
        start = int(a[0])
        span = int(a[-1]) - start + size
        data = proc.read(start, span)
        offs = (a - np.uint64(start)).astype(np.int64)
        if data is not None and len(data) == span:
            buf = np.frombuffer(data, np.uint8)
            ok = np.ones(a.size, bool)
        else:
            # Part of the span is gone (freed memory): fall back to page-by-page reads.
            buf = np.zeros(span, np.uint8)
            ok = np.zeros(a.size, bool)
            pages = np.unique((a >> np.uint64(12)).astype(np.int64))
            for pg in pages:
                pstart = max(int(pg) << 12, start)
                pend = min((int(pg) + 1) << 12, start + span) + size
                pend = min(pend, start + span)
                d = proc.read(pstart, pend - pstart)
                if d:
                    buf[pstart - start:pstart - start + len(d)] = np.frombuffer(d, np.uint8)
                    sel = (offs >= pstart - start) & (offs + size <= pstart - start + len(d))
                    ok |= sel
            if not ok.any():
                return None, ok
        raw = buf[offs[:, None] + np.arange(size)]
        if dtype is None:
            return raw, ok
        return np.ascontiguousarray(raw).view(dtype).reshape(-1), ok

    # ---------------------------------------------------------------- results
    def results(self, proc: Process | None, offset=0, limit=200) -> list[dict]:
        if self.addresses is None:
            return []
        rows = []
        a = self.addresses[offset:offset + limit]
        prev = self.values[offset:offset + limit] if self.values is not None else None
        aob_len = len(self.aob[0]) if self.aob else 0
        for i, addr in enumerate(a):
            addr = int(addr)
            cur = proc.read_value(addr, self.value_type, aob_len) if proc else None
            p = None
            if prev is not None:
                p = prev[i].item()
            rows.append({"address": f"{addr:X}",
                         "label": proc.address_label(addr) if proc else f"{addr:X}",
                         "value": _fmt(cur), "previous": _fmt(p)})
        return rows


def _fmt(v):
    if v is None:
        return "??"
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e15 else f"{v:.4e}"
    return str(v)
