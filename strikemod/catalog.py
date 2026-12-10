"""Where game trainers come from.

LocalCatalog reads trainers/*.json next to the app (and %APPDATA%/StrikeMod/trainers
for user-made ones). RemoteCatalog is the subscription version: the server lists
games for everyone but only sends a Pro trainer's cheat data to active subscribers.
See trainers/_TEMPLATE.md for the file format.
"""
from __future__ import annotations

import json
import os
import re

from .licensing import APP_DIR

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILTIN_DIR = os.path.join(ROOT, "trainers")
USER_DIR = os.path.join(APP_DIR, "trainers")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "trainer"


class LocalCatalog:
    def __init__(self):
        self._cache: dict[str, dict] = {}

    def list(self) -> list[dict]:
        self._cache.clear()
        for folder, origin in ((BUILTIN_DIR, "builtin"), (USER_DIR, "user")):
            if not os.path.isdir(folder):
                continue
            for fn in sorted(os.listdir(folder)):
                if not fn.endswith(".json"):
                    continue
                path = os.path.join(folder, fn)
                try:
                    with open(path, encoding="utf-8") as f:
                        t = json.load(f)
                except Exception as e:
                    print(f"[catalog] skipping {fn}: {e}")
                    continue
                t.setdefault("id", slugify(t.get("name", fn[:-5])))
                t.setdefault("tier", "free")
                t.setdefault("cheats", [])
                t["origin"], t["path"] = origin, path
                self._cache[t["id"]] = t
        return list(self._cache.values())

    def get(self, trainer_id: str) -> dict | None:
        if trainer_id not in self._cache:
            self.list()
        return self._cache.get(trainer_id)

    def save_user_trainer(self, trainer: dict) -> str:
        os.makedirs(USER_DIR, exist_ok=True)
        trainer.setdefault("id", slugify(trainer["name"]))
        path = os.path.join(USER_DIR, trainer["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(trainer, f, indent=2)
        return path


class RemoteCatalog(LocalCatalog):
    """GET {base}/v1/trainers -> metadata list; GET {base}/v1/trainers/{id} with the
    entitlement token -> full cheat data (403 for Pro trainers without Pro)."""

    def __init__(self, base_url: str, token_getter):
        super().__init__()
        self.base_url, self.token_getter = base_url.rstrip("/"), token_getter

    def list(self) -> list[dict]:
        raise NotImplementedError("trainer server not set up yet")
