"""Windows 双击入口。更新时先让原引擎完成写入并释放锁，再启动新引擎。"""
from __future__ import annotations

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree

from app import instance_lock
from .config import DATA, HOST, PORT, ROOT
from .launch_state import engine_revision
from .master import VERSION

TASK = "TradingMaster-8788"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATE = "/api/launch-state"


def _task(action, *extra):
    tool = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    return subprocess.run([str(tool), action, "/TN", TASK, *extra],
                          capture_output=True, timeout=10, creationflags=HIDDEN)


def scheduled_python():
    """只复用本目录自己安装的登录任务。下载的其他副本不能唤起它。"""
    if os.name != "nt":
        return None
    try:
        result = _task("/Query", "/XML")
        if result.returncode:
            return None
        xml = result.stdout
        doc = ElementTree.fromstring(xml.decode("utf-16" if xml.startswith(b"\xff\xfe") else "mbcs"))
        actions = doc.findall("./{*}Actions/*")
        if len(actions) != 1 or not actions[0].tag.endswith("}Exec"):
            return None
        action = actions[0]
        exe = Path(action.findtext("{*}Command", ""))
        if (exe.name.lower() == "pythonw.exe" and exe.is_absolute() and exe.is_file()
                and Path(action.findtext("{*}WorkingDirectory", "")) == ROOT
                and action.findtext("{*}Arguments") == f'-X utf8 "{ROOT / "run_service.py"}"'):
            return exe
    except (OSError, subprocess.TimeoutExpired, ElementTree.ParseError, UnicodeError):
        pass
    return None


def _get(path, *, check=False):
    conn = HTTPConnection(HOST, PORT, timeout=3)
    try:
        conn.request("GET", path, headers={"X-Arena-Launcher": "check"} if check else {})
        response = conn.getresponse()
        if path == STATE and response.status == 404:
            return {}  # 旧版本没有刷新协议
        if response.status != 200:
            raise RuntimeError("看板响应异常，请稍后重试。")
        info = json.loads(response.read(16384))
        if not isinstance(info, dict):
            raise RuntimeError("本机端口响应不符合预期。")
        if path == STATE and not (info.get("revision") and info.get("refresh")):
            raise RuntimeError("无法确认当前后台版本。")
        return info
    finally:
        conn.close()


def wake_if_needed(state):
    """只在用户双击并核实版本后调用。健康检查、普通刷新均不能唤醒。"""
    if (state.get("power") or {}).get("mode") not in ("standby", "manual"):
        return
    conn = HTTPConnection(HOST, PORT, timeout=5)
    try:
        conn.request("POST", "/api/power", body=b'{"action":"wake"}', headers={
            "Origin": f"http://{HOST}:{PORT}", "X-Arena-Power": "manual",
            "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read(4096)).get("mode") not in (
                "manual", "auto", "starting"):
            raise RuntimeError("后台未能唤醒，请稍后重试。")
    finally:
        conn.close()


def _running():
    with instance_lock(DATA / "service.lock") as acquired:
        return not acquired


def _health():
    try:
        info = _get("/health")
    except ConnectionRefusedError:
        return None
    if info.get("service") != "trading-master" or not info.get("version") or not _running():
        raise RuntimeError(f"端口 {PORT} 已被其他程序或另一份看板占用，请检查启动目录。")
    return info


def _wait(predicate, seconds, error):
    end = time.monotonic() + seconds
    while True:
        result = predicate()
        if result:
            return result
        if time.monotonic() >= end:
            raise RuntimeError(error)
        time.sleep(0.25)


def _preflight(pythonw, revision):
    # 使用实际启动引擎的解释器检查导入、语法和静态资源，不运行交易循环。
    source = (
        "from arena.server import FILES, WEB\n"
        "from arena.launch_state import engine_revision\n"
        "import app, run_service\n"
        "if not all((WEB / name).is_file() for name, _ in FILES.values()): raise SystemExit(1)\n"
        "if not (WEB / 'standby.html').is_file(): raise SystemExit(1)\n"
        "if engine_revision(validate=True) != " + repr(revision) + ": raise SystemExit(1)"
    )
    result = subprocess.run([str(pythonw), "-B", "-X", "utf8", "-c", source], cwd=ROOT,
                            capture_output=True, timeout=45, creationflags=HIDDEN)
    if result.returncode:
        raise RuntimeError("新版自检失败。请确认程序文件完整且 Python 版本不低于 3.10。")


def _start(pythonw, scheduled):
    if scheduled:
        try:
            # 旧任务可能刚刚释放引擎锁，任务计划程序仍在结束守护进程。
            for _ in range(2):
                if _task("/Run").returncode:
                    break
                time.sleep(1)
                if _running():
                    return
        except (OSError, subprocess.TimeoutExpired):
            if _running():
                return
    subprocess.Popen([str(pythonw), "-X", "utf8", str(ROOT / "run_service.py")],
                     cwd=ROOT, creationflags=HIDDEN, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _same_engine(running, installed):
    if running == installed:
        return True
    # v1.30 的服务指纹包含启动器本身。仅当发布时已核实只有启动器
    # 变化，且运行中和磁盘上的两份指纹都匹配时，允许继续复用原引擎。
    if not running:
        return False
    try:
        pair = json.loads((DATA / "launcher-update.json").read_bytes())
        return pair == {"running": running, "installed": installed}
    except (OSError, ValueError):
        return False


def launch():
    DATA.mkdir(exist_ok=True)
    with instance_lock(DATA / "launch.lock") as acquired:
        if not acquired:
            return
        revision = engine_revision()
        current = _health()
        if not current and _running():
            current = _wait(_health, 60, "已有后台尚未响应，未重复启动。")
        state = _get(STATE) if current else {}
        if not current or current["version"] != VERSION or not _same_engine(state.get("revision"), revision):
            task_python = scheduled_python()
            pythonw = task_python or Path(sys.executable).with_name("pythonw.exe")
            _preflight(pythonw, revision)
            if current:
                if not _running() or (DATA / "stop.request").exists():
                    raise RuntimeError("后台正在切换，请稍后重试。")
                (DATA / "stop.request").touch(exist_ok=False)
                _wait(lambda: not _running(), 150, "原后台仍在收尾，未强行结束进程。")
            _start(pythonw, task_python is not None)
            health = _wait(_health, 120, "后台尚未响应，请检查 data 目录下的运行日志。")
            active = _get(STATE)
            if health["version"] != VERSION or active.get("revision") != revision:
                raise RuntimeError("运行中的版本与本目录不一致，请确认更新已完成。")
        else:
            # 已打开的看板自行检测变化。没有打开看板时也保持静默。
            active = _get(STATE, check=True)
        wake_if_needed(active)
