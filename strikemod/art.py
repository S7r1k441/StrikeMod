"""Game art loaded at runtime, so official artwork is never shipped with the app.

Order for each image (cover / hero / logo):
  1. %APPDATA%/StrikeMod/art/<appid>/      (our own cache)
  2. the user's Steam library cache        (<Steam>/appcache/librarycache/<appid>/)
  3. Steam's public CDN, then cached in (1)
Images go to the UI as data: URIs, because the page is served from the app folder
and can't load files from elsewhere on disk.
"""
from __future__ import annotations

import base64
import json
import os
import threading
import urllib.parse
import urllib.request
import winreg

from .licensing import APP_DIR

ART_DIR = os.path.join(APP_DIR, "art")
KINDS = {  # kind -> (cache name, Steam cache file names, store asset keys, plain CDN file names)
    "cover": ("cover.jpg", ("library_600x900.jpg", "library_capsule.jpg"),
              ("library_capsule_2x", "library_capsule"), ("library_600x900_2x.jpg", "library_600x900.jpg")),
    "hero": ("hero.jpg", ("library_hero.jpg",), ("library_hero",), ("library_hero.jpg",)),
    "logo": ("logo.png", ("logo.png",), (), ("logo.png",)),
}
ASSET_HOST = "https://shared.cloudflare.steamstatic.com/store_item_assets/"
CDN = ("https://shared.cloudflare.steamstatic.com/store_item_assets/steam/apps/{appid}/{file}",
       "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{file}")
STORE_API = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1?input_json="
STORE_QUERY = ('{"ids":[{"appid":%s}],"context":{"language":"english","country_code":"US"},'
               '"data_request":{"include_assets":true}}')
MIME = {".jpg": "image/jpeg", ".png": "image/png"}

_lock = threading.Lock()
_memo: dict[str, dict] = {}


def steam_dirs() -> list[str]:
    out = []
    for hive, key, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                           (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(hive, key) as k:
                p = os.path.normpath(winreg.QueryValueEx(k, val)[0])
                if os.path.isdir(p) and p not in out:
                    out.append(p)
        except OSError:
            pass
    return out


def _from_steam_cache(appid: str, names: tuple[str, ...]) -> str | None:
    for steam in steam_dirs():
        root = os.path.join(steam, "appcache", "librarycache", appid)
        if not os.path.isdir(root):
            continue
        for name in names:  # newer Steam clients keep files in hash-named subfolders
            for dirpath, _, files in os.walk(root):
                if name in files:
                    return os.path.join(dirpath, name)
    return None


_assets: dict[str, dict] = {}


def _store_assets(appid: str) -> dict:
    """Asset paths from Steam's public store API (newer games keep art under hashed folders)."""
    if appid not in _assets:
        try:
            req = urllib.request.Request(STORE_API + urllib.parse.quote(STORE_QUERY % appid), headers={"User-Agent": "StrikeMod"})
            with urllib.request.urlopen(req, timeout=8) as r:
                _assets[appid] = json.load(r)["response"]["store_items"][0].get("assets", {})
        except Exception:
            _assets[appid] = {}
    return _assets[appid]


def _urls(appid: str, kind: str) -> list[str]:
    _, _, keys, plain = KINDS[kind]
    a = _store_assets(appid) if keys else {}
    fmt = a.get("asset_url_format", "")
    out = [ASSET_HOST + fmt.replace("${FILENAME}", a[k]) for k in keys if fmt and a.get(k)]
    return out + [tpl.format(appid=appid, file=f) for f in plain for tpl in CDN]


def _download(urls: list[str], dest: str) -> str | None:
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "StrikeMod"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = r.read()
            if len(data) > 1024:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(data)
                return dest
        except Exception:
            continue
    return None


def _store_header(appid: str) -> str | None:
    """Last resort for the cover: the store page's header image (exists for every game)."""
    try:
        url = f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "StrikeMod"}),
                                    timeout=8) as r:
            return json.load(r)[appid]["data"]["header_image"]
    except Exception:
        return None


def _data_uri(path: str) -> str:
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return f"data:{MIME.get(os.path.splitext(path)[1].lower(), 'image/jpeg')};base64,{b64}"


def find(appid: str, kind: str) -> str | None:
    cache_name, steam_names = KINDS[kind][:2]
    cached = os.path.join(ART_DIR, appid, cache_name)
    if os.path.isfile(cached):
        return cached
    return _from_steam_cache(appid, steam_names) or _download(_urls(appid, kind), cached)


def for_app(appid) -> dict:
    """{'cover': data-uri|url|'', 'hero': ..., 'logo': ...}"""
    appid = str(appid)
    with _lock:
        if appid in _memo:
            return _memo[appid]
    out = {}
    for kind in KINDS:
        path = find(appid, kind)
        out[kind] = _data_uri(path) if path else ""
    if not out["cover"]:
        out["cover_wide"] = _store_header(appid) or ""
    with _lock:
        _memo[appid] = out
    return out
