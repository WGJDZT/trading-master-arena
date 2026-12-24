"""Windows 纯后台启动。失败时只记本地日志，不弹出窗口。"""
import logging
from contextlib import closing
from logging.handlers import RotatingFileHandler
from pathlib import Path


def main():
    data = Path(__file__).resolve().parent / "data"
    data.mkdir(exist_ok=True)
    log = logging.Logger("launcher", level=logging.INFO)
    with closing(RotatingFileHandler(data / "launcher.log", maxBytes=100_000,
                                     backupCount=1, encoding="utf-8")) as handler:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        try:
            from arena.launcher import launch
            launch()
            log.info("后台启动检查完成")
        except Exception:
            log.exception("后台启动失败")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
