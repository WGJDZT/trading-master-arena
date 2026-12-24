"""双击启动本机股市基咪斗桌面盯盘。"""
import logging
from logging.handlers import RotatingFileHandler
import sys

from arena.config import DATA
from arena.watch_ui import main

if __name__ == "__main__":
    DATA.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(DATA / "watch-window.log", maxBytes=100000,
                                                      backupCount=1, encoding="utf-8")],
                        format="%(asctime)s %(message)s", level=logging.WARNING)
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "")
    except Exception:
        logging.exception("window startup")
        raise
