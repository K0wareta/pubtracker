"""Play a fake match against a running pubtracker: draft -> game -> post-game.

    python3 tools/fake_gsi.py MATCH_ID [--account ID] [--team radiant|dire] [--step 3]
Use a real finished match id to see the post-game screen fill from OpenDota.
"""
import argparse
import json
import time
import urllib.request

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pubtracker import config  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("match_id")
ap.add_argument("--account", type=int, default=None)
ap.add_argument("--team", default="radiant")
ap.add_argument("--win", default="radiant")
ap.add_argument("--step", type=float, default=3)
args = ap.parse_args()
cfg = config.load()


def send(state, extra=None):
    body = {"auth": {"token": cfg["token"]}, "provider": {"name": "Dota 2", "appid": 570},
            "player": {"accountid": str(args.account) if args.account else None, "team_name": args.team}}
    if state:
        body["map"] = {"matchid": args.match_id, "game_state": state, **(extra or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/gsi", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    print(state or "(menu)", urllib.request.urlopen(req).read().decode())
    time.sleep(args.step)


for st in ["DOTA_GAMERULES_STATE_HERO_SELECTION", "DOTA_GAMERULES_STATE_STRATEGY_TIME",
           "DOTA_GAMERULES_STATE_PRE_GAME", "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"]:
    send(st)
send("DOTA_GAMERULES_STATE_POST_GAME", {"win_team": args.win})
send(None)
