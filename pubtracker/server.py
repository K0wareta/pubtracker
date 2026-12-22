"""HTTP server on 127.0.0.1: receives GSI from Dota and serves the window's page and JSON API."""
import json
import logging
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, db, opendota

log = logging.getLogger("pubtracker")
MAX_BODY = 1 << 20


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def route(method, pattern):
    def deco(fn):
        fn.route = (method, re.compile(f"^{pattern}$"))
        return fn
    return deco


class Api:
    """Route handlers. Each gets (tracker, match, query, body) and returns JSON-able data."""

    @route("GET", "/api/state")
    def state(t, m, q, body):
        return t.snapshot()

    @route("GET", "/api/heroes")
    def heroes(t, m, q, body):
        try:
            return opendota.heroes()
        except opendota.OpenDotaError as e:
            raise ApiError(502, str(e))

    @route("GET", "/api/home")
    def home(t, m, q, body):
        with db.db() as con:
            return {"players": db.list_players(con), "matches": db.recent_matches(con)}

    @route("GET", r"/api/match/(\d+)")
    def match(t, m, q, body):
        with db.db() as con:
            view = db.match_view(con, m[1])
        if not view:
            raise ApiError(404, "матч не найден")
        return view

    @route("POST", r"/api/match/(\d+)/load")
    def load_match(t, m, q, body):
        with db.db() as con:
            db.update_match(con, m[1], my_account=t.me)
        t.show_match(m[1])
        return {"ok": True}

    @route("POST", r"/api/match/(\d+)/retry")
    def retry(t, m, q, body):
        t.retry_fetch(m[1])
        return {"ok": True}

    @route("POST", "/api/dismiss")
    def dismiss(t, m, q, body):
        t.dismiss()
        return {"ok": True}

    @route("GET", r"/api/player/(\d+)")
    def player(t, m, q, body):
        acc = int(m[1])
        with db.db() as con:
            p = db.player_summary(con, acc)
        p["opendota_error"] = None
        try:
            od = opendota.player(acc) or {}
            prof = od.get("profile") or {}
            rank = od.get("rank_tier")
            if prof or rank:
                with db.db() as con:
                    db.upsert_player(con, acc, name=prof.get("personaname"), avatar=prof.get("avatarfull"),
                                     rank_tier=rank)
                p["name"] = prof.get("personaname") or p["name"]
                p["avatar"] = prof.get("avatarfull") or p["avatar"]
            p["rank_tier"] = rank or p["rank_tier"]
            p["top_heroes"] = opendota.player_heroes(acc)
        except opendota.OpenDotaError as e:
            p["top_heroes"] = []
            p["opendota_error"] = str(e)
        return p

    @route("DELETE", r"/api/player/(\d+)")
    def delete_player(t, m, q, body):
        with db.db() as con:
            db.delete_player(con, int(m[1]))
        return {"ok": True}

    @route("POST", r"/api/player/(\d+)/note")
    def add_note(t, m, q, body):
        text = (body.get("text") or "").strip()
        if not text:
            raise ApiError(400, "пустой комментарий")
        with db.db() as con:
            nid = db.add_note(con, int(m[1]), text[:4000], body.get("match_id"), body.get("hero_id"))
        return {"id": nid}

    @route("DELETE", r"/api/note/(\d+)")
    def delete_note(t, m, q, body):
        with db.db() as con:
            db.delete_note(con, int(m[1]))
        return {"ok": True}

    @route("PUT", r"/api/player/(\d+)/tier")
    def tier(t, m, q, body):
        try:
            with db.db() as con:
                db.set_tier(con, int(m[1]), int(body["hero_id"]), body.get("tier"))
        except (KeyError, ValueError) as e:
            raise ApiError(400, str(e))
        return {"ok": True}

    @route("PUT", r"/api/player/(\d+)/attitude")
    def attitude(t, m, q, body):
        with db.db() as con:
            db.set_attitude(con, int(m[1]), body.get("attitude", 0))
        return {"ok": True}

    @route("GET", "/api/search")
    def search(t, m, q, body):
        text = (q.get("q") or [""])[0].strip()
        if not text:
            return {"ref": None, "local": [], "remote": [], "remote_error": None}
        ref = opendota.parse_player_ref(text)
        with db.db() as con:
            local = db.search_local(con, text)
            ref_p = db.player_summary(con, ref, full=False) if ref else None
        remote, err = [], None
        if not ref and len(text) >= 3:
            try:
                known = {p["account_id"] for p in local}
                remote = [r for r in opendota.search(text) if r["account_id"] not in known]
            except opendota.OpenDotaError as e:
                err = str(e)
        return {"ref": ref_p, "local": local, "remote": remote, "remote_error": err}


ROUTES = [getattr(Api, n) for n in dir(Api) if hasattr(getattr(Api, n), "route")]


def make_handler(tracker):
    class Handler(BaseHTTPRequestHandler):
        server_version = "pubtracker"

        def log_message(self, fmt, *args):
            log.debug("%s " + fmt, self.address_string(), *args)

        def send_json(self, status, data):
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def read_body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ApiError(413, "too large")
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode())
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ApiError(400, "bad json")

        def dispatch(self, method):
            url = urlparse(self.path)
            try:
                if method == "POST" and url.path == "/gsi":
                    ok = tracker.handle_gsi(self.read_body())
                    return self.send_json(200 if ok else 403, {"ok": ok})
                if url.path.startswith("/api/"):
                    # the page is same-origin; refuse writes from other sites in the browser
                    if method != "GET" and self.headers.get("Origin") not in (None, f"http://127.0.0.1:{self.server.server_port}"):
                        raise ApiError(403, "forbidden origin")
                    for fn in ROUTES:
                        rm, rx = fn.route
                        match = rx.match(url.path)
                        if rm == method and match:
                            body = self.read_body() if method in ("POST", "PUT") else {}
                            return self.send_json(200, fn(tracker, match, parse_qs(url.query), body))
                    raise ApiError(404, "not found")
                if method == "GET":
                    return self.static(url.path)
                raise ApiError(405, "method not allowed")
            except ApiError as e:
                self.send_json(e.status, {"error": str(e)})
            except Exception as e:
                log.exception("request failed")
                self.send_json(500, {"error": str(e)})

        def static(self, path):
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            file = (config.STATIC_DIR / name).resolve()
            if config.STATIC_DIR.resolve() not in file.parents or not file.is_file():
                raise ApiError(404, "not found")
            raw = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", (mimetypes.guess_type(file.name)[0] or "application/octet-stream")
                             + ("; charset=utf-8" if file.suffix in (".html", ".js", ".css") else ""))
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")

        def do_PUT(self):
            self.dispatch("PUT")

        def do_DELETE(self):
            self.dispatch("DELETE")

    return Handler


def serve(tracker, port):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(tracker))
    httpd.daemon_threads = True
    return httpd
