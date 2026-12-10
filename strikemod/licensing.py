"""Plans, entitlements and license activation.

Everything in the app asks `licenses.allows("feature")` instead of checking a plan
name, so pricing changes only touch PLANS below.

Today: OfflineKeyProvider validates signed keys locally (good for development,
beta testers and giveaways). Before selling, switch to RemoteProvider, backed by
your own server and a payment processor (Stripe, Paddle, Lemon Squeezy...):
  1. Checkout -> payment webhook -> your server creates/extends a subscription.
  2. App calls POST /v1/activate {key, machine_id} -> signed entitlement token
     with an expiry. App re-checks periodically (refresh) and caches it offline
     for a grace period.
  3. Pro trainers are served by the server only to active subscribers (see
     catalog.RemoteCatalog), so they can't be unlocked by patching the client.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import time
import uuid
from dataclasses import dataclass, asdict
from datetime import date, datetime

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "StrikeMod")
LICENSE_FILE = os.path.join(APP_DIR, "license.json")

FEATURES = {
    "scanner": "Memory scanner (any game)",
    "cheat_table": "Cheat table, edit and freeze values",
    "save_tables": "Save and load cheat tables",
    "trainers": "Built-in game trainers",
    "pro_trainers": "Pro-only trainers and cheats",
    "hotkeys": "Hotkeys for cheats",
    "export_trainer": "Turn a cheat table into a trainer",
    "cloud_sync": "Sync tables across devices (planned)",
}

PLANS = {
    "free": {"name": "Free", "price": "$0",
             "features": ["scanner", "cheat_table", "save_tables", "trainers"]},
    "pro": {"name": "Pro", "price": "$5.99/mo",
            "features": list(FEATURES)},
}


@dataclass
class License:
    plan: str = "free"
    key: str = ""
    email: str = ""
    expires: str = ""          # ISO date; "" = never
    activated_at: float = 0.0
    source: str = "none"       # none | offline | remote

    def active(self) -> bool:
        if self.plan == "free":
            return True
        return not self.expires or date.fromisoformat(self.expires) >= date.today()

    def effective_plan(self) -> str:
        return self.plan if self.active() else "free"


def machine_id() -> str:
    raw = f"{platform.node()}|{uuid.getnode()}|{platform.machine()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


# ------------------------------------------------------------------ providers
class OfflineKeyProvider:
    """Keys look like SMK-<payload>-<sig>; payload = 'plan|expiry'.
    Make them with tools/make_key.py. The secret lives in the client, so this is
    NOT secure against crackers: it's a stand-in until RemoteProvider exists."""
    SECRET = os.environ.get("STRIKEMOD_KEY_SECRET", "dev-only-change-me").encode()

    @classmethod
    def make_key(cls, plan: str, expires: str = "") -> str:
        payload = base64.b32encode(f"{plan}|{expires}".encode()).decode().rstrip("=")
        sig = hmac.new(cls.SECRET, payload.encode(), hashlib.sha256).hexdigest()[:12].upper()
        return f"SMK-{payload}-{sig}"

    def activate(self, key: str) -> License:
        key = key.strip().upper()
        try:
            prefix, payload, sig = key.split("-")
            assert prefix == "SMK"
        except Exception:
            raise ValueError("That doesn't look like a StrikeMod key")
        good = hmac.new(self.SECRET, payload.encode(), hashlib.sha256).hexdigest()[:12].upper()
        if not hmac.compare_digest(good, sig):
            raise ValueError("Invalid license key")
        pad = "=" * (-len(payload) % 8)
        plan, expires = base64.b32decode(payload + pad).decode().split("|")
        if plan not in PLANS:
            raise ValueError("Unknown plan in key")
        lic = License(plan=plan, key=key, expires=expires, activated_at=time.time(),
                      source="offline")
        if not lic.active():
            raise ValueError(f"This key expired on {expires}")
        return lic

    def refresh(self, lic: License) -> License:
        return lic


class RemoteProvider:
    """Plug your licensing server in here when you're ready to sell."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def activate(self, key: str) -> License:
        # import urllib.request
        # body = json.dumps({"key": key, "machine_id": machine_id()}).encode()
        # resp = urllib.request.urlopen(f"{self.base_url}/v1/activate", body, timeout=10)
        # data = json.load(resp)  # verify the server's signature on `data` here
        # return License(plan=data["plan"], key=key, email=data.get("email", ""),
        #                expires=data["expires"], activated_at=time.time(), source="remote")
        raise NotImplementedError("licensing server not set up yet")

    def refresh(self, lic: License) -> License:
        raise NotImplementedError


# ------------------------------------------------------------------ manager
class LicenseManager:
    def __init__(self, provider=None):
        self.provider = provider or OfflineKeyProvider()
        self.license = self._load()

    def _load(self) -> License:
        try:
            with open(LICENSE_FILE, encoding="utf-8") as f:
                return License(**json.load(f))
        except Exception:
            return License()

    def _save(self):
        os.makedirs(APP_DIR, exist_ok=True)
        with open(LICENSE_FILE, "w", encoding="utf-8") as f:
            json.dump(asdict(self.license), f, indent=2)

    @property
    def plan(self) -> str:
        return self.license.effective_plan()

    def allows(self, feature: str) -> bool:
        return feature in PLANS[self.plan]["features"]

    def require(self, feature: str):
        if not self.allows(feature):
            raise PermissionError(f"PRO:{FEATURES.get(feature, feature)} needs StrikeMod Pro")

    def activate(self, key: str) -> dict:
        self.license = self.provider.activate(key)
        self._save()
        return self.info()

    def deactivate(self) -> dict:
        self.license = License()
        self._save()
        return self.info()

    def info(self) -> dict:
        lic = self.license
        return {"plan": self.plan, "plan_name": PLANS[self.plan]["name"],
                "expires": lic.expires, "expired": not lic.active(),
                "key": (lic.key[:8] + "…" + lic.key[-4:]) if lic.key else "",
                "features": {f: {"label": label, "allowed": self.allows(f)}
                             for f, label in FEATURES.items()},
                "plans": PLANS, "machine_id": machine_id(),
                "since": datetime.fromtimestamp(lic.activated_at).strftime("%Y-%m-%d")
                if lic.activated_at else ""}
