"""Paths and settings. Everything lives in the user's home: no secrets leave the machine."""
import json
import os
import re
import secrets
import shutil
from pathlib import Path

APP = "pubtracker"
HOME = Path.home()
DATA_DIR = Path(os.environ.get("PUBTRACKER_DATA_DIR")
                or Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / APP)
CONFIG_DIR = Path(os.environ.get("PUBTRACKER_CONFIG_DIR")
                  or Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / APP)
CONFIG_FILE = CONFIG_DIR / "config.json"
DB_FILE = DATA_DIR / "pubtracker.db"
DEBUG_DIR = DATA_DIR / "debug"
STATIC_DIR = Path(__file__).parent / "static"

DEFAULTS = {
    "port": 47170,
    "token": None,        # shared secret between Dota GSI and this server
    "dota_path": None,    # .../steamapps/common/dota 2 beta/game/dota
    "browser": None,      # command for the window; auto-detected when empty
    "auto_open": True,    # open the window by itself at draft and after the match
    "screen_ocr": True,   # read nicknames from the loading and draft screens
    "logwatch_experiment": False,   # look for lobby ids in console.log / rich presence (does not work)
}

STEAM_ROOTS = [
    HOME / ".steam/debian-installation",
    HOME / ".steam/steam",
    HOME / ".local/share/Steam",
    HOME / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
]
DOTA_SUBDIR = Path("steamapps/common/dota 2 beta/game/dota")


def find_dota():
    libraries = []
    for root in STEAM_ROOTS:
        libraries.append(root)
        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.exists():
            libraries += [Path(p) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="ignore"))]
    for lib in libraries:
        cand = lib / DOTA_SUBDIR
        if (cand / "gameinfo.gi").exists():
            return str(cand.resolve())
    return None


def find_browser():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        if shutil.which(name):
            return name
    return None


def save(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    CONFIG_FILE.chmod(0o600)


def load():
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        cfg.update(json.loads(CONFIG_FILE.read_text()))
    changed = False
    if not cfg["token"]:
        cfg["token"] = secrets.token_hex(16)
        changed = True
    if not cfg["dota_path"]:
        found = find_dota()
        if found:
            cfg["dota_path"] = found
            changed = True
    if changed:
        save(cfg)
    return cfg
