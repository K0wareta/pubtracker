"""Match lifecycle from Dota 2 Game State Integration, OpenDota fetch, and the popup window."""
import logging
import shutil
import subprocess
import threading
import time

from . import config, db, opendota

log = logging.getLogger("pubtracker")

DRAFT_STATES = {
    "DOTA_GAMERULES_STATE_INIT",
    "DOTA_GAMERULES_STATE_WAIT_FOR_PLAYERS_TO_LOAD",
    "DOTA_GAMERULES_STATE_WAIT_FOR_MAP_TO_LOAD",
    "DOTA_GAMERULES_STATE_CUSTOM_GAME_SETUP",
    "DOTA_GAMERULES_STATE_PLAYER_DRAFT",
    "DOTA_GAMERULES_STATE_HERO_SELECTION",
    "DOTA_GAMERULES_STATE_STRATEGY_TIME",
    "DOTA_GAMERULES_STATE_TEAM_SHOWCASE",
}
GAME_STATES = {"DOTA_GAMERULES_STATE_PRE_GAME", "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"}
POST_STATES = {"DOTA_GAMERULES_STATE_POST_GAME", "DOTA_GAMERULES_STATE_DISCONNECT"}

# when OpenDota is asked for the match after it ends (seconds after the previous try)
FETCH_DELAYS = [5, 20, 30, 45, 60, 90, 120, 180, 240, 300, 300, 600, 900]


class Tracker:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.version = 0
        self.phase = "idle"            # idle | draft | ingame | post
        self.match_id = None           # the match being played
        self.view_match = None         # the match the post-game screen shows
        self.game_state = None
        self.fetch = {}                # match_id -> {"status": ..., "error": ..., "next_at": ...}
        self.candidates = {}           # account_id -> {"source", "seen_at"}  (experimental lobby detection)
        self.last_client_poll = 0.0
        self.last_window_open = 0.0
        self.last_gsi = 0.0
        with db.db() as con:
            self.me = db.get_me(con)

    # ---------- shared state ----------

    def bump(self):
        self.version += 1

    def snapshot(self):
        with self.lock:
            self.last_client_poll = time.time()
            return {
                "version": self.version,
                "phase": self.phase,
                "match_id": self.match_id,
                "view_match": self.view_match,
                "game_state": self.game_state,
                "me": self.me,
                "fetch": self.fetch.get(self.view_match) if self.view_match else None,
                "candidates": list(self.candidates.items()),
                "gsi_seen": int(self.last_gsi) or None,
            }

    # ---------- GSI ----------

    def handle_gsi(self, payload):
        if (payload.get("auth") or {}).get("token") != self.cfg["token"]:
            return False
        with self.lock:
            self.last_gsi = time.time()
            player = payload.get("player") or {}
            acc = db.clean_account(player.get("accountid"))
            if acc and acc != self.me:
                self.me = acc
                with db.db() as con:
                    db.set_kv(con, "me", acc)
                self.bump()

            mp = payload.get("map") or {}
            state = mp.get("game_state")
            mid = str(mp.get("matchid") or "")
            team = player.get("team_name")
            my_radiant = {"radiant": 1, "dire": 0}.get(team)

            if mid and mid != "0" and state:
                if mid != self.match_id:
                    self._new_match(mid, state, my_radiant)
                elif my_radiant is not None:
                    with db.db() as con:
                        db.update_match(con, mid, my_radiant=my_radiant)
                if state != self.game_state:
                    self.game_state = state
                    self.bump()
                if state in POST_STATES and self.phase != "post":
                    win = mp.get("win_team")
                    self._end_match({"radiant": 1, "dire": 0}.get(win))
                elif state in GAME_STATES and self.phase == "draft":
                    self.phase = "ingame"
                    self.bump()
            elif self.match_id and self.phase in ("draft", "ingame"):
                # the map is gone: we left the game before the post-game screen
                if self.phase == "draft" and self.game_state in DRAFT_STATES:
                    self._abort_match()
                else:
                    self._end_match(None)
        return True

    def _new_match(self, mid, state, my_radiant):
        log.info("match %s detected in state %s", mid, state)
        self.match_id = mid
        self.game_state = state
        self.candidates = {}
        with db.db() as con:
            db.start_match(con, mid, self.me, my_radiant)
        if state in POST_STATES:
            self.phase = "ingame"   # _end_match follows right away
        elif state in DRAFT_STATES:
            self.phase = "draft"
            self.open_window("draft")
        else:
            self.phase = "ingame"   # tracker restarted mid-game: stay quiet until the end
        self.bump()

    def _abort_match(self):
        log.info("match %s aborted during draft", self.match_id)
        with db.db() as con:
            db.update_match(con, self.match_id, status="aborted", ended_at=db.now())
        self.phase = "idle"
        self.match_id = None
        self.game_state = None
        self.bump()

    def _end_match(self, radiant_win):
        mid = self.match_id
        log.info("match %s ended (radiant_win=%s)", mid, radiant_win)
        with db.db() as con:
            db.update_match(con, mid, status="ended", ended_at=db.now(),
                            **({"radiant_win": radiant_win} if radiant_win is not None else {}))
        self.phase = "post"
        self.view_match = mid
        self.match_id = None
        self.start_fetch(mid)
        self.open_window("post")
        self.bump()

    def dismiss(self):
        """Back to the home screen after commenting."""
        with self.lock:
            if self.phase == "post":
                self.phase = "idle"
                self.view_match = None
                self.bump()

    def show_match(self, mid):
        """Open the post-game screen for any match (manual load)."""
        with self.lock:
            self.view_match = mid
            if self.phase in ("idle", "post"):
                self.phase = "post"
            self.bump()
        self.start_fetch(mid)

    # ---------- OpenDota fetch ----------

    def start_fetch(self, mid):
        with self.lock:
            cur = self.fetch.get(mid)
            if cur and cur["status"] in ("waiting", "ready"):
                return
            self.fetch[mid] = {"status": "waiting", "error": None, "attempt": 0, "next_at": None}
        threading.Thread(target=self._fetch_loop, args=(mid,), daemon=True, name=f"fetch-{mid}").start()

    def _set_fetch(self, mid, **kw):
        with self.lock:
            self.fetch[mid].update(kw)
            self.bump()

    def _fetch_loop(self, mid):
        requested = False
        for i, delay in enumerate(FETCH_DELAYS):
            self._set_fetch(mid, attempt=i + 1, next_at=int(time.time() + delay))
            time.sleep(delay)
            try:
                data = opendota.match(mid)
            except opendota.OpenDotaError as e:
                self._set_fetch(mid, error=str(e))
                continue
            players = (data or {}).get("players") or []
            if len(players) >= 2 and all(p.get("hero_id") for p in players):
                with db.db() as con:
                    db.save_match_details(con, data, self.me)
                log.info("match %s loaded from OpenDota", mid)
                self._set_fetch(mid, status="ready", error=None, next_at=None)
                return
            if not requested:
                opendota.request_parse(mid)
                requested = True
            self._set_fetch(mid, error="OpenDota ещё не знает этот матч")
        with db.db() as con:
            db.update_match(con, mid, status="notfound")
        self._set_fetch(mid, status="notfound", next_at=None)

    def retry_fetch(self, mid):
        with self.lock:
            if (self.fetch.get(mid) or {}).get("status") == "waiting":
                return
            self.fetch.pop(mid, None)
        self.start_fetch(mid)

    # ---------- experimental lobby detection ----------

    def add_candidate(self, account_id, source):
        with self.lock:
            if not self.match_id or account_id == self.me or account_id in self.candidates:
                return
            self.candidates[account_id] = {"source": source, "seen_at": int(time.time())}
            log.info("candidate %s from %s", account_id, source)
            self.bump()

    # ---------- window ----------

    def window_open(self):
        return time.time() - self.last_client_poll < 6

    def open_window(self, reason):
        if not self.cfg.get("auto_open", True):
            return
        url = f"http://127.0.0.1:{self.cfg['port']}/"
        text = {"draft": "Матч найден — открыл заметки об игроках",
                "post": "Матч окончен — оставь комментарии об игроках"}.get(reason)
        if text:
            notify(text)
        if self.window_open() or time.time() - self.last_window_open < 15:
            return   # the page already open switches by itself
        self.last_window_open = time.time()
        browser = self.cfg.get("browser") or config.find_browser()
        try:
            if browser:
                cmd = [browser, f"--app={url}", "--window-size=1280,860", "--class=pubtracker"]
            else:
                cmd = ["xdg-open", url]
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            log.warning("cannot open window: %s", e)


def notify(text):
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-a", "Pubtracker", "-i", "input-gaming", "Pubtracker", text],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass
