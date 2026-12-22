import os
import tempfile
import unittest

_tmp = tempfile.mkdtemp()
os.environ["PUBTRACKER_DATA_DIR"] = os.path.join(_tmp, "data")
os.environ["PUBTRACKER_CONFIG_DIR"] = os.path.join(_tmp, "cfg")

from pubtracker import db, opendota, screenwatch  # noqa: E402
from pubtracker.tracker import Tracker  # noqa: E402

TOKEN = "t"


def gsi(state=None, mid="111", acc=42, team="radiant", **mp):
    body = {"auth": {"token": TOKEN}, "player": {"accountid": str(acc), "team_name": team}}
    if state:
        body["map"] = {"matchid": mid, "game_state": "DOTA_GAMERULES_STATE_" + state, **mp}
    return body


class FakeTracker(Tracker):
    def __init__(self):
        super().__init__({"token": TOKEN, "port": 0, "auto_open": False})
        self.opened, self.fetched = [], []

    def open_window(self, reason):
        self.opened.append(reason)

    def start_fetch(self, mid):
        self.fetched.append(mid)


class TrackerTest(unittest.TestCase):
    def setUp(self):
        db.init()
        with db.db() as con:
            for t in ("matches", "match_players", "notes", "hero_tiers", "players", "kv", "hidden_players"):
                con.execute(f"DELETE FROM {t}")
        self.t = FakeTracker()

    def test_wrong_token_rejected(self):
        body = gsi("HERO_SELECTION")
        body["auth"]["token"] = "nope"
        self.assertFalse(self.t.handle_gsi(body))
        self.assertEqual(self.t.phase, "idle")

    def test_full_match(self):
        self.t.handle_gsi(gsi("HERO_SELECTION"))
        self.assertEqual((self.t.phase, self.t.opened), ("draft", ["draft"]))
        self.t.handle_gsi(gsi("GAME_IN_PROGRESS"))
        self.assertEqual(self.t.phase, "ingame")
        self.t.handle_gsi(gsi("POST_GAME", win_team="dire"))
        self.assertEqual((self.t.phase, self.t.view_match, self.t.fetched), ("post", "111", ["111"]))
        self.assertEqual(self.t.opened, ["draft", "post"])
        self.t.handle_gsi(gsi(None))       # back to menu: nothing new happens
        self.assertEqual(self.t.opened, ["draft", "post"])
        with db.db() as con:
            m = con.execute("SELECT * FROM matches").fetchone()
        self.assertEqual((m["my_account"], m["my_radiant"], m["radiant_win"], m["status"]), (42, 1, 0, "ended"))

    def test_dodge_in_draft_is_aborted(self):
        self.t.handle_gsi(gsi("HERO_SELECTION"))
        self.t.handle_gsi(gsi(None))
        self.assertEqual(self.t.phase, "idle")
        self.assertEqual(self.t.fetched, [])

    def test_leaving_mid_game_ends_match(self):
        self.t.handle_gsi(gsi("HERO_SELECTION"))
        self.t.handle_gsi(gsi("GAME_IN_PROGRESS"))
        self.t.handle_gsi(gsi(None))
        self.assertEqual(self.t.phase, "post")

    def test_restart_mid_game_stays_quiet(self):
        self.t.handle_gsi(gsi("GAME_IN_PROGRESS"))
        self.assertEqual(self.t.opened, [])
        self.t.handle_gsi(gsi("POST_GAME"))
        self.assertEqual(self.t.opened, ["post"])

    def test_encounters_and_tiers(self):
        def match(mid, rad_win, other_rad):
            return {"match_id": mid, "radiant_win": rad_win, "duration": 1800, "start_time": 1000,
                    "players": [{"player_slot": 0, "account_id": 42, "hero_id": 1, "isRadiant": True},
                                {"player_slot": 128 if not other_rad else 1, "account_id": 7, "personaname": "bob",
                                 "hero_id": 2, "isRadiant": other_rad},
                                {"player_slot": 129, "account_id": db.ANON, "hero_id": 3, "isRadiant": False}]}
        with db.db() as con:
            for mid, rw, orad in (("1", True, True), ("2", False, False), ("3", True, False)):
                db.start_match(con, mid, 42, None)
                db.save_match_details(con, match(mid, rw, orad), 42)
            db.set_tier(con, 7, 2, "30")
            db.set_tier(con, 7, 3, 5)
            db.add_note(con, 7, "  good offlaner ")
            p = db.player_summary(con, 7)
            v = db.match_view(con, "3")
        self.assertEqual(p["encounters"], {"total": 3, "with": 1, "against": 2, "won_with": 1, "won_against": 1})
        self.assertEqual(p["tiers"], [{"hero_id": 2, "tier": 30}, {"hero_id": 3, "tier": 5}])
        self.assertEqual(p["notes"][0]["text"], "good offlaner")
        self.assertEqual([r["account_id"] for r in v["players"]], [42, 7, None])
        self.assertEqual(v["players"][1]["player"]["encounters"]["total"], 2)   # current match excluded
        self.assertTrue(v["players"][0]["me"])

    def test_bad_level_rejected(self):
        with db.db() as con:
            for bad in (0, 31, "S"):
                with self.assertRaises(ValueError):
                    db.set_tier(con, 7, 2, bad)

    def test_delete_player(self):
        with db.db() as con:
            db.set_kv(con, "me", 42)
            db.start_match(con, "1", 42, 1)
            db.save_match_details(con, {"match_id": 1, "radiant_win": True, "duration": 10, "start_time": 1000,
                                        "players": [{"player_slot": 0, "account_id": 42, "isRadiant": True},
                                                    {"player_slot": 1, "account_id": 7, "personaname": "bob", "isRadiant": True}]}, 42)
            db.add_note(con, 7, "x")
            db.set_tier(con, 7, 2, 30)
            db.set_attitude(con, 7, -1)
            db.delete_player(con, 7)
            p = db.player_summary(con, 7)
            self.assertEqual((p["notes"], p["tiers"], p["attitude"]), ([], [], 0))
            self.assertEqual(p["encounters"]["total"], 1)                      # match history kept
            self.assertEqual(db.list_players(con), [])
            self.assertEqual(db.search_local(con, "bob"), [])
            db.add_note(con, 7, "again")                                       # a new note brings him back
            self.assertEqual([x["account_id"] for x in db.list_players(con)], [7])

    def test_screen_names(self):
        known = [(1, "风之小鹿"), (2, "zap."), (3, "M00nW4lk3r"), (4, "Peterson-qwz"), (5, "**"), (6, "Gilbert")]
        lines = ["RADIANT 风之小鹿 Legend", "zap", "M0onW4lk3r 12", "Peterson qwz", "DIRE", "Gil"]
        hits = screenwatch.match_names(lines, known)
        self.assertEqual(sorted(hits), [1, 2, 3, 4])           # "**" too short, "Gil" is not Gilbert
        self.assertEqual(hits[3], "M0onW4lk3r 12")
        self.assertEqual(screenwatch.match_names(["Queen of Pain"], [(7, "Pain")], {screenwatch.norm("Pain")}), {})
        self.assertEqual(screenwatch.match_names(["70k9", "DUC MANH HUNG (3)"], [(8, "7Ok9"), (9, "ĐỨC MẠNH HÙNG (3)")]),
                         {8: "70k9", 9: "DUC MANH HUNG (3)"})
        self.assertEqual(screenwatch.match_names(["YouTube", "You Tube"], [(10, "You")]), {})   # short: whole line only
        self.assertEqual(screenwatch.match_names(["You"], [(10, "You")]), {10: "You"})
        self.assertTrue(screenwatch.own_window("Pubtracker  Драфт  встречались 3"))
        self.assertFalse(screenwatch.own_window("RADIANT DIRE zap."))

    def test_parse_player_ref(self):
        self.assertEqual(opendota.parse_player_ref("https://www.dotabuff.com/players/172603677"), 172603677)
        self.assertEqual(opendota.parse_player_ref("https://steamcommunity.com/profiles/76561198132869405/"), 172603677)
        self.assertEqual(opendota.parse_player_ref("[U:1:172603677]"), 172603677)
        self.assertEqual(opendota.parse_player_ref("76561198132869405"), 172603677)
        self.assertIsNone(opendota.parse_player_ref("dendi"))


if __name__ == "__main__":
    unittest.main()
