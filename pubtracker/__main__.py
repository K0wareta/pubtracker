"""python3 -m pubtracker [--open] [--install-gsi]"""
import argparse
import logging
import sys
from pathlib import Path

from . import config, db
from .logwatch import LogWatcher
from .screenwatch import ScreenWatcher
from .server import serve
from .tracker import Tracker

GSI_NAME = "gamestate_integration_pubtracker.cfg"


def gsi_config(cfg):
    return f'''"Pubtracker"
{{
    "uri"        "http://127.0.0.1:{cfg['port']}/gsi"
    "timeout"    "5.0"
    "buffer"     "0.1"
    "throttle"   "0.5"
    "heartbeat"  "30.0"
    "data"
    {{
        "provider"  "1"
        "map"       "1"
        "player"    "1"
    }}
    "auth"
    {{
        "token"     "{cfg['token']}"
    }}
}}
'''


def install_gsi(cfg):
    if not cfg.get("dota_path"):
        sys.exit("Папка Dota 2 не найдена. Впиши dota_path (…/dota 2 beta/game/dota) в " + str(config.CONFIG_FILE))
    target = Path(cfg["dota_path"]) / "cfg/gamestate_integration" / GSI_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(gsi_config(cfg))
    print("GSI-конфиг записан:", target)


def main():
    ap = argparse.ArgumentParser(prog="pubtracker")
    ap.add_argument("--install-gsi", action="store_true", help="записать GSI-конфиг в папку Dota и выйти")
    ap.add_argument("--open", action="store_true", help="открыть окно сразу после запуска")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = config.load()
    if args.install_gsi:
        install_gsi(cfg)
        return
    db.init()
    tracker = Tracker(cfg)
    if cfg.get("screen_ocr"):
        ScreenWatcher(tracker).start()
    if cfg.get("logwatch_experiment"):
        LogWatcher(tracker, cfg.get("dota_path")).start()
    try:
        httpd = serve(tracker, cfg["port"])
    except OSError as e:
        sys.exit(f"Порт {cfg['port']} занят (pubtracker уже запущен?): {e}")
    logging.info("pubtracker on http://127.0.0.1:%s/  dota=%s", cfg["port"], cfg.get("dota_path"))
    if args.open:
        tracker.open_window("manual")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
