"""Thin OpenDota client (free tier, no key: 60 requests/minute)."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

BASE = "https://api.opendota.com/api"
CDN = "https://cdn.cloudflare.steamstatic.com"
UA = "pubtracker/0.1"
STEAM64_BASE = 76561197960265728

_cache = {}
_lock = threading.Lock()


class OpenDotaError(Exception):
    pass


def _request(path, method="GET", timeout=15):
    req = urllib.request.Request(BASE + path, method=method, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise OpenDotaError(f"OpenDota HTTP {e.code}") from e
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise OpenDotaError(f"OpenDota недоступен: {e}") from e


def cached(key, ttl, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def match(match_id):
    return _request(f"/matches/{int(match_id)}")


def request_parse(match_id):
    """Ask OpenDota to fetch the match sooner. Best effort."""
    try:
        _request(f"/request/{int(match_id)}", method="POST")
    except OpenDotaError:
        pass


def player(account_id):
    return cached(("player", account_id), 3600, lambda: _request(f"/players/{int(account_id)}"))


def player_heroes(account_id):
    def load():
        rows = _request(f"/players/{int(account_id)}/heroes") or []
        rows = [r for r in rows if r.get("games")]
        rows.sort(key=lambda r: r["games"], reverse=True)
        return [{"hero_id": int(r["hero_id"]), "games": r["games"], "win": r["win"],
                 "last_played": r.get("last_played")} for r in rows[:12]]
    return cached(("heroes", account_id), 3600, load)


def search(q):
    rows = _request("/search?" + urllib.parse.urlencode({"q": q})) or []
    return [{"account_id": r["account_id"], "name": r.get("personaname"), "avatar": r.get("avatarfull"),
             "last_match_time": r.get("last_match_time")} for r in rows[:15]]


def heroes():
    """id -> {id, name, img}; cached on disk, the list changes only with new heroes."""
    path = config.DATA_DIR / "heroes.json"

    def load():
        if path.exists() and time.time() - path.stat().st_mtime < 7 * 86400:
            return json.loads(path.read_text())
        try:
            raw = _request("/constants/heroes") or {}
        except OpenDotaError:
            if path.exists():
                return json.loads(path.read_text())
            raise
        out = sorted(({"id": h["id"], "name": h["localized_name"],
                       "img": CDN + h["img"].split("?")[0] if h.get("img") else None}
                      for h in raw.values()), key=lambda h: h["name"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out, ensure_ascii=False))
        return out
    return cached("heroes", 86400, load)


def parse_player_ref(text):
    """Account id from a number, Steam64, [U:1:x], or an OpenDota/Dotabuff/STRATZ/Steam profile link."""
    text = (text or "").strip()
    m = re.search(r"\[U:1:(\d+)\]", text) or re.search(r"/(?:players|player)/(\d+)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"/profiles/(\d{17})", text)
    if m:
        return int(m.group(1)) - STEAM64_BASE
    if text.isdigit():
        n = int(text)
        return n - STEAM64_BASE if n > STEAM64_BASE else n
    return None
