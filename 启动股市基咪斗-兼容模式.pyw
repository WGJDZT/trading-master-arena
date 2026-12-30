"""可选的 Windows 入口。使用 python.exe 隐藏启动，不调用或修改登录任务。"""
from contextlib import closing
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys


def launch():
    from arena import launcher as app

    with app.instance_lock(app.DATA / "launch.lock") as acquired:
        if not acquired:
            return
        revision = app.engine_revision()
        current = app._health()
        if not current and app._running():
            current = app._wait(app._health, 60, "已有后台尚未响应，未重复启动。")
        if current:
            state = app._get(app.STATE)
            if current["version"] == app.VERSION and app._same_engine(state.get("revision"), revision):
                app.wake_if_needed(app._get(app.STATE, check=True))
                return

        python = Path(sys.executable).with_name("python.exe")
        if not python.is_file():
            raise FileNotFoundError("当前 Python 安装目录中未找到 python.exe。")
        app._preflight(python, revision)
        if current:
            stop = app.DATA / "stop.request"
            if not app._running() or stop.exists():
                raise RuntimeError("后台正在切换，请稍后重试。")
            stop.touch(exist_ok=False)
            app._wait(lambda: not app._running(), 150, "原后台仍在收尾，未强行结束进程。")

        # 复用启动器的 CREATE_NO_WINDOW 路径，不借用可能仍绑定 pythonw.exe 的登录任务。
        app._start(python, scheduled=False)
        health = app._wait(app._health, 120, "后台尚未响应，请检查运行日志。")
        active = app._get(app.STATE)
        if health["version"] != app.VERSION or active.get("revision") != revision:
            raise RuntimeError("运行中的版本与本目录不一致，请检查更新文件。")
        app.wake_if_needed(active)


def main():
    data = Path(__file__).resolve().parent / "data"
    data.mkdir(exist_ok=True)
    log = logging.Logger("compat", level=logging.INFO)
    with closing(RotatingFileHandler(data / "launcher-compat.log", maxBytes=100_000,
                                     backupCount=1, encoding="utf-8")) as handler:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        try:
            launch()
        except Exception:
            log.exception("兼容启动失败")
            return 1
        log.info("兼容启动检查完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
