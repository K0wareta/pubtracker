"""SQLite storage: players, notes, Dota Plus hero levels, matches you played."""
import sqlite3
import time
from contextlib import contextmanager

from . import config

ANON = 4294967295  # account id OpenDota/Steam give to hidden profiles

SCHEMA = """
CREATE TABLE IF NOT EXISTS players(
    account_id INTEGER PRIMARY KEY,
    name TEXT, avatar TEXT, rank_tier INTEGER,
    attitude INTEGER NOT NULL DEFAULT 0,          -- -1 avoid, 0 neutral, 1 good
    updated_at INTEGER);
CREATE TABLE IF NOT EXISTS notes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    match_id TEXT, hero_id INTEGER,
    text TEXT NOT NULL,
    created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS notes_acc ON notes(account_id);
CREATE TABLE IF NOT EXISTS hero_tiers(
    account_id INTEGER NOT NULL, hero_id INTEGER NOT NULL,
    tier TEXT NOT NULL, updated_at INTEGER NOT NULL,   -- Dota Plus hero level 1..30
    PRIMARY KEY(account_id, hero_id));
CREATE TABLE IF NOT EXISTS matches(
    match_id TEXT PRIMARY KEY,
    started_at INTEGER, ended_at INTEGER,
    my_account INTEGER, my_radiant INTEGER,
    radiant_win INTEGER, duration INTEGER,
    status TEXT NOT NULL DEFAULT 'live');          -- live | ended | ready | notfound | aborted
CREATE TABLE IF NOT EXISTS match_players(
    match_id TEXT NOT NULL, slot INTEGER NOT NULL,
    account_id INTEGER, name TEXT, hero_id INTEGER, is_radiant INTEGER,
    kills INTEGER, deaths INTEGER, assists INTEGER, rank_tier INTEGER,
    PRIMARY KEY(match_id, slot));
CREATE INDEX IF NOT EXISTS mp_acc ON match_players(account_id);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS hidden_players(          -- deleted by you; back on the list if met again later
    account_id INTEGER PRIMARY KEY, hidden_at INTEGER NOT NULL);
"""

MAX_LEVEL = 30  # Dota Plus hero level


def now():
    return int(time.time())


@contextmanager
def db():
    con = sqlite3.connect(config.DB_FILE, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript(SCHEMA)


def clean_account(acc):
    try:
        acc = int(acc)
    except (TypeError, ValueError):
        return None
    return None if acc <= 0 or acc == ANON else acc


# ---------- key/value ----------

def get_kv(con, key, default=None):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_kv(con, key, value):
    con.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))


def get_me(con):
    return clean_account(get_kv(con, "me"))


# ---------- players ----------

def upsert_player(con, account_id, name=None, avatar=None, rank_tier=None):
    account_id = clean_account(account_id)
    if not account_id:
        return None
    con.execute("""
        INSERT INTO players(account_id, name, avatar, rank_tier, updated_at) VALUES(?,?,?,?,?)
        ON CONFLICT(account_id) DO UPDATE SET
            name=coalesce(excluded.name, name),
            avatar=coalesce(excluded.avatar, avatar),
            rank_tier=coalesce(excluded.rank_tier, rank_tier),
            updated_at=excluded.updated_at""",
                (account_id, name, avatar, rank_tier, now()))
    return account_id


def unhide(con, account_id):
    con.execute("DELETE FROM hidden_players WHERE account_id=?", (account_id,))


def delete_player(con, account_id):
    """Forget a player: notes, levels and attitude go, the player leaves the lists. Match history stays."""
    account_id = clean_account(account_id)
    if not account_id:
        return
    for t in ("notes", "hero_tiers", "players"):
        con.execute(f"DELETE FROM {t} WHERE account_id=?", (account_id,))
    con.execute("INSERT OR REPLACE INTO hidden_players(account_id, hidden_at) VALUES(?,?)", (account_id, now()))


def set_attitude(con, account_id, attitude):
    upsert_player(con, account_id)
    unhide(con, account_id)
    con.execute("UPDATE players SET attitude=? WHERE account_id=?", (max(-1, min(1, int(attitude))), account_id))


def add_note(con, account_id, text, match_id=None, hero_id=None):
    upsert_player(con, account_id)
    unhide(con, account_id)
    cur = con.execute("INSERT INTO notes(account_id, match_id, hero_id, text, created_at) VALUES(?,?,?,?,?)",
                      (account_id, match_id, hero_id, text.strip(), now()))
    return cur.lastrowid


def delete_note(con, note_id):
    con.execute("DELETE FROM notes WHERE id=?", (note_id,))


def set_tier(con, account_id, hero_id, tier):
    """tier is the Dota Plus hero level, 1..30; empty removes it."""
    upsert_player(con, account_id)
    unhide(con, account_id)
    if tier is None or tier == "":
        con.execute("DELETE FROM hero_tiers WHERE account_id=? AND hero_id=?", (account_id, hero_id))
        return
    try:
        tier = int(tier)
    except (TypeError, ValueError):
        raise ValueError(f"level must be 1..{MAX_LEVEL}")
    if not 1 <= tier <= MAX_LEVEL:
        raise ValueError(f"level must be 1..{MAX_LEVEL}")
    con.execute("""INSERT INTO hero_tiers(account_id, hero_id, tier, updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(account_id, hero_id) DO UPDATE SET tier=excluded.tier, updated_at=excluded.updated_at""",
                (account_id, hero_id, tier, now()))


def player_summary(con, account_id, exclude_match=None, full=True):
    """Everything known about one player. full=False gives the compact version for lists."""
    account_id = clean_account(account_id)
    if not account_id:
        return None
    row = con.execute("SELECT * FROM players WHERE account_id=?", (account_id,)).fetchone()
    p = dict(row) if row else {"account_id": account_id, "name": None, "avatar": None,
                                "rank_tier": None, "attitude": 0, "updated_at": None}
    if not p["name"]:
        r = con.execute("SELECT name FROM match_players WHERE account_id=? AND name IS NOT NULL "
                        "ORDER BY rowid DESC LIMIT 1", (account_id,)).fetchone()
        p["name"] = r["name"] if r else None
    notes = [dict(r) for r in con.execute(
        "SELECT id, match_id, hero_id, text, created_at FROM notes WHERE account_id=? ORDER BY created_at DESC, id DESC",
        (account_id,))]
    p["notes_count"] = len(notes)
    p["last_note"] = notes[0] if notes else None
    p["tiers"] = [dict(r) for r in con.execute(
        "SELECT hero_id, CAST(tier AS INTEGER) AS tier FROM hero_tiers WHERE account_id=? "
        "ORDER BY CAST(tier AS INTEGER) DESC, updated_at DESC", (account_id,))]

    games = [dict(r) for r in con.execute("""
        SELECT mp.match_id, mp.hero_id, mp.is_radiant, mp.kills, mp.deaths, mp.assists,
               m.my_radiant, m.radiant_win, coalesce(m.ended_at, m.started_at) AS at
        FROM match_players mp JOIN matches m ON m.match_id = mp.match_id
        WHERE mp.account_id=? AND m.my_account IS NOT NULL AND mp.account_id != m.my_account
        ORDER BY at DESC""", (account_id,)) if r["match_id"] != exclude_match]
    enc = {"total": len(games), "with": 0, "against": 0, "won_with": 0, "won_against": 0}
    for g in games:
        g["ally"] = g["my_radiant"] is not None and g["is_radiant"] == g["my_radiant"]
        g["i_won"] = None if g["radiant_win"] is None or g["my_radiant"] is None else bool(g["radiant_win"]) == bool(g["my_radiant"])
        key = "with" if g["ally"] else "against"
        enc[key] += 1
        if g["i_won"]:
            enc["won_" + key] += 1
    p["encounters"] = enc
    p["last_seen"] = games[0]["at"] if games else None
    if full:
        p["notes"] = notes
        p["games"] = games[:20]
    return p


def list_players(con, limit=60):
    """Players worth showing on the home screen: noted or rated first, then recently met."""
    me = get_me(con)
    ids = [r[0] for r in con.execute("""
        SELECT x.account_id, max(x.t) AS t FROM (
            SELECT account_id, created_at AS t FROM notes
            UNION ALL SELECT account_id, updated_at FROM hero_tiers
            UNION ALL SELECT account_id, updated_at FROM players WHERE attitude != 0
            UNION ALL SELECT mp.account_id, coalesce(m.ended_at, m.started_at)
                FROM match_players mp JOIN matches m USING(match_id) WHERE mp.account_id IS NOT NULL
        ) x LEFT JOIN hidden_players h ON h.account_id = x.account_id
        WHERE x.account_id IS NOT NULL AND x.account_id != coalesce(?, -1)
        GROUP BY x.account_id
        HAVING max(x.t) > coalesce(max(h.hidden_at), 0)
        ORDER BY t DESC LIMIT ?""", (me, limit))]
    return [player_summary(con, a, full=False) for a in ids]


def search_local(con, q, limit=20):
    like = f"%{q}%"
    ids = [r[0] for r in con.execute("""
        SELECT DISTINCT account_id FROM (
            SELECT account_id FROM players WHERE name LIKE ?
            UNION SELECT account_id FROM match_players WHERE name LIKE ? AND account_id IS NOT NULL
            UNION SELECT account_id FROM notes WHERE text LIKE ?)
        WHERE account_id NOT IN (SELECT account_id FROM hidden_players)
        LIMIT ?""", (like, like, like, limit))]
    return [player_summary(con, a, full=False) for a in ids]


# ---------- matches ----------

def start_match(con, match_id, my_account, my_radiant):
    con.execute("""INSERT INTO matches(match_id, started_at, my_account, my_radiant, status) VALUES(?,?,?,?, 'live')
                   ON CONFLICT(match_id) DO UPDATE SET my_account=coalesce(excluded.my_account, my_account),
                                                       my_radiant=coalesce(excluded.my_radiant, my_radiant)""",
                (match_id, now(), my_account, my_radiant))


def update_match(con, match_id, **fields):
    if not fields:
        return
    con.execute("INSERT OR IGNORE INTO matches(match_id, started_at) VALUES(?,?)", (match_id, now()))
    sets = ", ".join(f"{k}=?" for k in fields)
    con.execute(f"UPDATE matches SET {sets} WHERE match_id=?", (*fields.values(), match_id))


def save_match_details(con, data, my_account=None):
    """Store an OpenDota /matches/{id} response."""
    mid = str(data["match_id"])
    players = data.get("players") or []
    my_radiant = None
    for pl in players:
        acc = clean_account(pl.get("account_id"))
        is_rad = pl.get("isRadiant")
        if is_rad is None:
            is_rad = pl.get("player_slot", 0) < 128
        if my_account and acc == my_account:
            my_radiant = int(bool(is_rad))
        con.execute("""INSERT OR REPLACE INTO match_players
            (match_id, slot, account_id, name, hero_id, is_radiant, kills, deaths, assists, rank_tier)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (mid, pl.get("player_slot", 0), acc, pl.get("personaname"), pl.get("hero_id"), int(bool(is_rad)),
                     pl.get("kills"), pl.get("deaths"), pl.get("assists"), pl.get("rank_tier")))
        if acc:
            upsert_player(con, acc, name=pl.get("personaname"), rank_tier=pl.get("rank_tier"))
    con.execute("INSERT OR IGNORE INTO matches(match_id, started_at) VALUES(?,?)", (mid, data.get("start_time") or now()))
    rw = data.get("radiant_win")
    con.execute("""UPDATE matches SET status='ready', duration=?, radiant_win=coalesce(?, radiant_win),
                      my_account=coalesce(my_account, ?), my_radiant=coalesce(?, my_radiant),
                      ended_at=coalesce(ended_at, ?) WHERE match_id=?""",
                (data.get("duration"), None if rw is None else int(bool(rw)), my_account, my_radiant,
                 (data.get("start_time") or 0) + (data.get("duration") or 0) or None, mid))


def match_view(con, match_id):
    m = con.execute("SELECT * FROM matches WHERE match_id=?", (match_id,)).fetchone()
    if not m:
        return None
    m = dict(m)
    rows = [dict(r) for r in con.execute("SELECT * FROM match_players WHERE match_id=? ORDER BY slot", (match_id,))]
    for r in rows:
        r["me"] = bool(m["my_account"]) and r["account_id"] == m["my_account"]
        r["ally"] = m["my_radiant"] is not None and r["is_radiant"] == m["my_radiant"]
        r["player"] = None if r["me"] else player_summary(con, r["account_id"], exclude_match=match_id, full=False)
    m["players"] = rows
    return m


def recent_matches(con, limit=15):
    return [dict(r) for r in con.execute(
        "SELECT * FROM matches WHERE status != 'aborted' ORDER BY coalesce(ended_at, started_at) DESC LIMIT ?", (limit,))]
