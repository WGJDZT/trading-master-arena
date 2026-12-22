"""Windows 计划任务入口。仅进程非正常退出时重启，不因行情波动或看板超时中断交易。"""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import subprocess
import sys
import time


def main():
    root = Path(__file__).resolve().parent
    data = root / "data"
    data.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[RotatingFileHandler(data / "supervisor.log", maxBytes=500_000,
                                                      backupCount=2, encoding="utf8")])
    # 只为正式引擎提高一档。整机繁忙时缩短 HTTP 与个体线程被同时抢占的时间。
    # 守护进程、离线脚本和其他应用继续使用原优先级。
    engine_priority = getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0)
    delay = 5
    while True:
        started = time.monotonic()
        try:
            with subprocess.Popen([sys.executable, "-X", "utf8", str(root / "app.py"),
                                   "--background"], cwd=root,
                                  creationflags=engine_priority) as child:
                logging.info("engine started pid=%d", child.pid)
                code = child.wait()
            if code == 0:
                logging.info("engine stopped normally")
                return
            logging.error("engine exited pid=%d code=%d", child.pid, code)
        except OSError:
            logging.exception("engine launch failed")
        if time.monotonic() - started >= 300:
            delay = 5
        logging.warning("retry in %d seconds", delay)
        time.sleep(delay)
        delay = min(delay * 2, 60)


if __name__ == "__main__":
    main()
