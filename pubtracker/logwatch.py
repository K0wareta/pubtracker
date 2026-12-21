"""Experiment: look for lobby players' Steam IDs in files Dota writes during a match.

Valve stopped writing lobby IDs to server_log.txt in 2022. Two places still might leak them:
  * console.log, written when Dota runs with the -condebug launch option;
  * rich_presence_persistent_data.txt, Steam IDs whose event badges the client looked up.
Everything found while a match is live becomes a "candidate"; each match's hits are also kept
in the debug folder so we can see later whether the experiment works.
"""
import logging
import re
import threading
import time
from pathlib import Path

from . import config
from .opendota import STEAM64_BASE

log = logging.getLogger("pubtracker")

ID_PATTERNS = [
    re.compile(r"\[U:1:(\d{3,10})\]"),
    re.compile(r"\b(7656119\d{10})\b"),
]


def ids_in(text):
    out = []
    for pat in ID_PATTERNS:
        for m in pat.finditer(text):
            n = int(m.group(1))
            out.append(n - STEAM64_BASE if n > STEAM64_BASE else n)
    return out


class LogWatcher(threading.Thread):
    def __init__(self, tracker, dota_path):
        super().__init__(daemon=True, name="logwatch")
        self.tracker = tracker
        self.dota = Path(dota_path) if dota_path else None
        self.console_pos = None
        self.rp_mtime = None
        self.rp_ids = set()

    def run(self):
        if not self.dota:
            log.warning("Dota folder not found: lobby detection experiment is off")
            return
        console = self.dota / "console.log"
        rp = self.dota / "rich_presence_persistent_data.txt"
        if console.exists():
            self.console_pos = console.stat().st_size   # old lines are not about this match
        if rp.exists():
            self.rp_mtime = rp.stat().st_mtime
            self.rp_ids = set(ids_in(rp.read_text(errors="ignore")))
        while True:
            try:
                self.poll_console(console)
                self.poll_rich_presence(rp)
            except Exception:   # never let the experiment kill the app
                log.exception("logwatch")
            time.sleep(1)

    def record(self, line):
        mid = self.tracker.match_id
        if not mid:
            return
        config.DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.DEBUG_DIR / f"match-{mid}.log", "a") as f:
            f.write(time.strftime("%H:%M:%S ") + line.rstrip()[:500] + "\n")

    def poll_console(self, path):
        if not path.exists():
            return
        size = path.stat().st_size
        if self.console_pos is None or size < self.console_pos:
            self.console_pos = 0          # file recreated at game start
        if size == self.console_pos:
            return
        with open(path, "rb") as f:
            f.seek(self.console_pos)
            chunk = f.read(size - self.console_pos)
        self.console_pos = size
        for line in chunk.decode(errors="ignore").splitlines():
            found = ids_in(line)
            if found and self.tracker.match_id:
                self.record("console: " + line)
                for acc in found:
                    self.tracker.add_candidate(acc, "console.log")

    def poll_rich_presence(self, path):
        if not path.exists():
            return
        mtime = path.stat().st_mtime
        if mtime == self.rp_mtime:
            return
        self.rp_mtime = mtime
        ids = set(ids_in(path.read_text(errors="ignore")))
        new = ids - self.rp_ids
        self.rp_ids = ids
        if new and self.tracker.match_id:
            self.record(f"rich_presence: new ids {sorted(new)}")
            for acc in new:
                self.tracker.add_candidate(acc, "rich presence")
