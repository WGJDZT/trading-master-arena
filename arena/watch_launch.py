"""仅允许在本机打开固定的桌面盯盘程序。客户端不传路径或命令。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import Lock
import time

from .config import DATA, HOST, PORT, ROOT

SETTINGS = DATA / "watch-window.json"
WAKE = DATA / "watch-wake.json"
LOCK_FILE = DATA / "watch.lock"
_launch_lock = Lock()
_last = 0.0


def trusted_request(headers, port):
    host = headers.get("Host", "")
    return (port == PORT and host in {f"{HOST}:{PORT}", f"localhost:{PORT}"}
            and headers.get("Origin") == "http://" + host
            and headers.get("X-Desktop-Watch") == "open"
            and headers.get("Content-Type", "").split(";")[0].strip() == "application/json")


def write_json(path, values):
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def launch(key, master):
    global _last
    if (not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,40}", key)
            or not any(a.spec.id == key for a in master.agents)):
        raise ValueError("unknown agent")
    if os.name != "nt":
        return False
    with _launch_lock:
        if time.monotonic() - _last < 0.8:
            return False
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        script = ROOT / "watch_window.pyw"
        if not pythonw.is_file() or not script.is_file():
            return False
        subprocess.Popen([str(pythonw), "-E", "-s", "-B", "-X", "utf8", str(script), key],
                         cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
        _last = time.monotonic()
        return True
