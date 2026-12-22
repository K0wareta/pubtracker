"""Before the game: screenshot the loading and draft screens, read the nicknames, match them to your notes.

Dota does not tell anyone who is in the lobby, but it shows the nicknames on screen. While the match is
in a draft state we capture the active window with Spectacle every few seconds, OCR it with Tesseract
and look the text up among the names of players already in the database. Hits become candidates on
the draft screen ("на экране: «text»").

A frame is taken only while Dota is the active window (asked from KWin, or from X11 with xprop), so
nothing else on the desktop is captured; a frame that still shows Pubtracker's own window is thrown away,
otherwise our own player list would "find" everyone. Frames and OCR text of the last matches are kept
in the debug folder to tune recognition.
"""
import difflib
import logging
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from . import config, db, opendota

log = logging.getLogger("pubtracker")

FIRST_SHOT_DELAY = 3      # seconds after the match is detected
SHOT_INTERVAL = 5
MAX_SHOTS = 15            # per match: loading screen + draft is about 1.5-2 minutes
KEEP_MATCHES = 2          # debug frames are kept for this many latest matches
MIN_SIZE = (1024, 600)    # smaller active windows are not the game
WANTED_LANGS = ("eng", "rus", "chi_sim")
INK_LEVELS = (120, 170)   # brightest channel at or above this is text; two passes: dark player colours
                          # need the low one, the high one drops dim captions that stick to the names
OWN_MARKERS = ("pubtracker", "встречались", "заметок")   # text that means our own window is in the frame


CONFUSABLE = str.maketrans({"o": "0", "i": "1", "l": "1", "đ": "d", "ð": "d", "ø": "0", "ł": "1"})


def active_window_class():
    """resourceClass / WM_CLASS of the focused window, "" when it cannot be told."""
    if shutil.which("gdbus") and shutil.which("journalctl"):
        tag = "PUBTRACKER_ACTIVE_" + secrets.token_hex(4)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(f'const w = workspace.activeWindow; print("{tag} " + (w ? w.resourceClass : ""));')
        script = Path(f.name)
        since = time.time() - 1
        try:
            out = _run(["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/Scripting",
                        "--method", "org.kde.kwin.Scripting.loadScript", str(script), tag])
            sid = re.search(r"(-?\d+)", out or "")
            if sid and int(sid[1]) >= 0:
                _run(["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path",
                      f"/Scripting/Script{sid[1]}", "--method", "org.kde.kwin.Script.run"])
                for _ in range(10):
                    time.sleep(0.1)
                    found = re.search(tag + r" (.*)", _run(["journalctl", "--user", "--no-pager", "-o", "cat",
                                                             f"--since=@{since:.0f}", "-g", tag]) or "")
                    if found:
                        return found[1].strip()
        finally:
            _run(["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/Scripting",
                  "--method", "org.kde.kwin.Scripting.unloadScript", tag])
            script.unlink(missing_ok=True)
    if shutil.which("xprop"):   # not KDE: works when the focused window is an X11 one (Dota under XWayland)
        wid = re.search(r"(0x[0-9a-f]+)", _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"]) or "")
        if wid:
            cls = re.findall(r'"([^"]*)"', _run(["xprop", "-id", wid[1], "WM_CLASS"]) or "")
            return " ".join(cls)
    return ""


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def norm(s):
    """Lowercase letters and digits only, no accents, O=0 and I=l=1: what survives OCR of a nickname."""
    s = unicodedata.normalize("NFKD", s or "").casefold()
    s = "".join(ch for ch in s if ch.isalnum() and not unicodedata.combining(ch))
    return s.translate(CONFUSABLE)


def ratio(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def screen_words():
    """Words the draft screen shows anyway: a nickname equal to one of them proves nothing."""
    words = {"radiant", "dire", "pick", "ban", "draft", "allpick", "ranked", "turbo"}
    try:
        for h in opendota.heroes():
            words.add(norm(h["name"]))
            words.update(norm(w) for w in h["name"].split())
    except opendota.OpenDotaError:
        pass
    return {norm(w) for w in words}


def match_names(lines, known, stop=frozenset()):
    """lines: OCR text lines; known: [(account_id, name)]; stop: normalized words that never count.
    Returns {account_id: line it was seen in}."""
    pieces = []
    for line in lines:
        words = line.split()
        # the whole line and every run of up to 3 words: a nickname may share its line with other text
        for i in range(len(words)):
            for j in range(i + 1, min(i + 3, len(words)) + 1):
                pieces.append((norm(" ".join(words[i:j])), line.strip()))
    whole = {norm(line): line.strip() for line in lines}
    pieces = [(p, line) for p, line in pieces if len(p) >= 4]
    hits = {}
    for acc, name in known:
        n = norm(name)
        if len(n) < 3 or acc in hits or n in stop:
            continue
        if len(n) == 3:   # too short to look for inside other text: only a line of its own counts
            if n in whole:
                hits[acc] = whole[n]
            continue
        for p, line in pieces:
            if (p == n or (len(n) >= 5 and n in p)
                    or (len(n) >= 4 and abs(len(p) - len(n)) <= 2 and ratio(p, n) >= 0.85)
                    or (len(p) >= 6 and p in n and len(p) >= 0.6 * len(n))):   # OCR split the name in two
                hits[acc] = line
                break
    return hits


def known_players(con, me):
    rows = con.execute("""
        SELECT account_id, name FROM players WHERE name IS NOT NULL
        UNION SELECT account_id, name FROM match_players WHERE account_id IS NOT NULL AND name IS NOT NULL""").fetchall()
    hidden = {r[0] for r in con.execute("SELECT account_id FROM hidden_players")}
    return [(a, n) for a, n in rows if a != me and a not in hidden]


def own_window(text):
    t = norm(text)
    return any(m in t for m in OWN_MARKERS)


class ScreenWatcher(threading.Thread):
    def __init__(self, tracker):
        super().__init__(daemon=True, name="screenwatch")
        self.tracker = tracker
        self.match = None
        self.shots = 0
        self.next_at = 0.0
        self.langs = None
        self.pil = None
        self.stop = frozenset()

    def available(self):
        if not shutil.which("spectacle") or not shutil.which("tesseract"):
            log.warning("screen OCR is off: needs spectacle and tesseract")
            return False
        try:
            out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        have = set(out.split())
        self.langs = "+".join(l for l in WANTED_LANGS if l in have) or "eng"
        missing = [l for l in WANTED_LANGS if l not in have]
        if missing:
            log.info("tesseract has no %s: those nicknames will be read badly", ",".join(missing))
        try:
            from PIL import Image, ImageChops   # optional: binarize light-on-dark game text
            self.pil = (Image, ImageChops)
        except ImportError:
            pass
        return True

    def run(self):
        if not self.available():
            return
        self.stop = frozenset(screen_words())
        while True:
            try:
                self.tick()
            except Exception:   # never let OCR kill the app
                log.exception("screenwatch")
            time.sleep(1)

    def tick(self):
        t = self.tracker
        mid = t.match_id if t.phase == "draft" else None
        if not mid:
            return
        if mid != self.match:
            self.match, self.shots, self.next_at = mid, 0, time.time() + FIRST_SHOT_DELAY
            self.cleanup()
        if self.shots >= MAX_SHOTS or time.time() < self.next_at:
            return
        self.next_at = time.time() + SHOT_INTERVAL
        cls = active_window_class()
        if "dota" not in cls.lower():
            return self.log(mid, self.shots, f"активное окно не Dota ({cls or 'не определить'}), не снимаю")
        self.shots += 1
        self.shoot(mid, self.shots)

    def shoot(self, mid, n):
        folder = config.DEBUG_DIR / "screens" / mid
        folder.mkdir(parents=True, exist_ok=True)
        img = folder / f"{n:02d}.png"
        subprocess.run(["spectacle", "-b", "-n", "-a", "-o", str(img)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        if not img.exists():
            return self.log(mid, n, "скриншот не получился")
        text = self.ocr(img)
        if text is None:
            return
        if own_window(text):
            img.unlink(missing_ok=True)
            return self.log(mid, n, "в кадре окно Pubtracker, пропускаю")
        lines = [l for l in text.splitlines() if l.strip()]
        me = self.tracker.me
        with db.db() as con:
            hits = match_names(lines, known_players(con, me), self.stop)
        self.log(mid, n, f"строк {len(lines)}, найдено {len(hits)}: " + "; ".join(f"{a}={l!r}" for a, l in hits.items())
                 + "\n    " + " | ".join(lines)[:3000])
        for acc, line in hits.items():
            if acc != me:
                self.tracker.add_candidate(acc, f"на экране: «{line[:40]}»")

    def ocr(self, img):
        if self.pil:
            Image, ImageChops = self.pil
            with Image.open(img) as im:
                if im.width < MIN_SIZE[0] or im.height < MIN_SIZE[1]:
                    img.unlink(missing_ok=True)
                    self.log(self.match, self.shots, f"активное окно {im.width}x{im.height} — не игра, пропускаю")
                    return None
                # game text is light or brightly coloured on dark panels: a pixel is "ink" when any channel is
                # bright. Tesseract's own threshold merges grey panels with the text, so binarize here.
                r, g, b = im.convert("RGB").resize((im.width * 2, im.height * 2), Image.LANCZOS).split()
                bright = ImageChops.lighter(ImageChops.lighter(r, g), b)
            texts = []
            for level in INK_LEVELS:
                with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
                    bright.point(lambda v: 0 if v >= level else 255).save(tmp.name)
                    texts.append(self.tesseract(tmp.name))
            return None if all(t is None for t in texts) else "\n".join(t or "" for t in texts)
        return self.tesseract(str(img))

    def tesseract(self, path):
        try:
            return subprocess.run(["tesseract", path, "stdout", "-l", self.langs, "--psm", "11"],
                                  capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("tesseract failed: %s", e)
            return None

    def log(self, mid, n, line):
        config.DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.DEBUG_DIR / f"screen-{mid}.log", "a") as f:
            f.write(time.strftime("%H:%M:%S ") + f"#{n} {line}\n")

    def cleanup(self):
        """Keep frames of the latest matches only: they are big and may show other windows."""
        root = config.DEBUG_DIR / "screens"
        if not root.exists():
            return
        dirs = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[KEEP_MATCHES:]:
            shutil.rmtree(d, ignore_errors=True)
