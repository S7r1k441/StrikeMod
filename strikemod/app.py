"""pywebview bridge: every public method here is callable from JS as
window.pywebview.api.<name>(...). Each returns {ok, data} or {ok:false, error}."""
from __future__ import annotations

import ctypes
import functools
import os
import sys
import traceback

import webview

from .engine import Engine
from .memory import list_processes
from .scanner import FIRST_SCAN_TYPES, NEXT_SCAN_TYPES

UI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")
VERSION = "0.2.0"


def api(fn):
    @functools.wraps(fn)
    def wrap(self, *a, **kw):
        try:
            return {"ok": True, "data": fn(self, *a, **kw)}
        except PermissionError as e:  # "PRO:..." -> UI shows the upgrade dialog
            return {"ok": False, "error": str(e), "upgrade": str(e).startswith("PRO:")}
        except Exception as e:
            traceback.print_exc()
            return {"ok": False, "error": str(e) or e.__class__.__name__}
    return wrap


class Api:
    def __init__(self):
        self._engine = Engine()  # underscore: keep pywebview from exposing internals

    # ---- app
    @api
    def info(self):
        return {"version": VERSION, "scan_types": {"first": FIRST_SCAN_TYPES, "next": NEXT_SCAN_TYPES}}

    @api
    def status(self):
        return self._engine.status()

    @api
    def relaunch_admin(self):
        if "__compiled__" in globals() or getattr(sys, "frozen", False):  # release exe
            args, cwd = sys.argv[1:], None
        else:  # dev: python -m strikemod.app (relative imports need -m)
            args, cwd = ["-m", "strikemod.app", *sys.argv[1:]], os.path.dirname(UI_DIR)
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable,
                                            " ".join(f'"{a}"' for a in args), cwd, 1)
        os._exit(0)

    # ---- processes
    @api
    def processes(self):
        return list_processes()

    @api
    def attach(self, pid, name):
        self._engine.attach(int(pid), name)
        return self._engine.status()

    @api
    def detach(self):
        self._engine.detach()

    # ---- scanner
    @api
    def first_scan(self, value_type, scan_type, value1="", value2="", writable_only=True,
                   fast_scan=True):
        self._engine.licenses.require("scanner")
        self._engine.scanner.start(self._engine._need_proc(), True, value_type=value_type,
                                   scan_type=scan_type, value1=value1, value2=value2,
                                   writable_only=writable_only, fast_scan=fast_scan)

    @api
    def next_scan(self, scan_type, value1="", value2=""):
        self._engine.scanner.start(self._engine._need_proc(), False, scan_type=scan_type,
                                   value1=value1, value2=value2)

    @api
    def new_scan(self):
        self._engine.scanner.reset()

    @api
    def cancel_scan(self):
        self._engine.scanner.cancel()

    @api
    def scan_status(self):
        return self._engine.scanner.status()

    @api
    def scan_results(self, offset=0, limit=200):
        return self._engine.scanner.results(self._engine.proc, int(offset), int(limit))

    @api
    def write_address(self, address, value_type, value):
        p = self._engine._need_proc()
        if not p.write_value(int(address, 16), value_type, value):
            raise RuntimeError("Write failed")

    # ---- cheat table
    @api
    def table(self):
        return self._engine.table_values()

    @api
    def table_add(self, address, value_type, description="", length=0):
        return self._engine.table_add(address, value_type, description, length)

    @api
    def table_update(self, entry_id, fields):
        self._engine.table_update(int(entry_id), fields)

    @api
    def table_remove(self, entry_id):
        self._engine.table_remove(int(entry_id))

    @api
    def table_clear(self):
        self._engine.table_clear()

    @api
    def table_set_value(self, entry_id, value):
        self._engine.table_set_value(int(entry_id), value)

    @api
    def table_freeze(self, entry_id, frozen):
        self._engine.table_freeze(int(entry_id), bool(frozen))

    @api
    def list_tables(self):
        return self._engine.list_tables()

    @api
    def save_table(self, name):
        return self._engine.save_table(name)

    @api
    def load_table(self, name):
        return self._engine.load_table(name)

    @api
    def export_trainer(self, name, process=""):
        return self._engine.export_trainer(name, process)

    # ---- trainers
    @api
    def trainers(self):
        return self._engine.list_trainers()

    @api
    def open_trainer(self, trainer_id):
        return self._engine.open_trainer(trainer_id)

    @api
    def trainer_view(self):
        return self._engine.trainer_view()

    @api
    def close_trainer(self):
        self._engine.close_trainer()

    @api
    def trainer_toggle(self, cheat_id, on):
        self._engine.trainer_toggle(cheat_id, bool(on))

    @api
    def trainer_set(self, cheat_id, value, apply=True):
        self._engine.trainer_set(cheat_id, value, bool(apply))

    @api
    def art(self, trainer_id):
        return self._engine.trainer_art(trainer_id)

    @api
    def trainer_hotkey(self, cheat_id, combo):
        self._engine.trainer_hotkey(cheat_id, combo)

    # ---- account
    @api
    def license(self):
        return self._engine.licenses.info()

    @api
    def activate(self, key):
        return self._engine.licenses.activate(key)

    @api
    def deactivate(self):
        return self._engine.licenses.deactivate()


def main():
    debug = "--debug" in sys.argv
    window = webview.create_window("StrikeMod", os.path.join(UI_DIR, "index.html"), js_api=Api(),
                                   width=1280, height=800, min_size=(1020, 640),
                                   background_color="#0b0c10")
    webview.start(debug=debug)


if __name__ == "__main__":
    main()
