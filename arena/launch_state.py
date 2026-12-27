"""区分已载入的程序和可直接刷新的网页。指纹仅包含分发的源码。"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import time

from .config import ROOT


def _digest(paths, root):
    digest = sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def engine_revision(root: Path = ROOT, *, validate=False) -> str:
    files = [root / "app.py", root / "run_service.py", *(root / "arena").rglob("*.py")]
    if validate:
        for path in files:
            compile(path.read_bytes(), str(path), "exec")
    return _digest(files, root)


def web_revision(root: Path = ROOT) -> str:
    return _digest((p for p in (root / "web").iterdir()
                    if p.suffix in {".js", ".css", ".html", ".webp"} and p.is_file()), root)


class LaunchState:
    def __init__(self):
        # 旧进程始终报告自己启动时的代码，不能拿已覆盖的磁盘文件冒充新版。
        self.revision = engine_revision()
        self.refresh = web_revision()
        self.last_page = None

    def html(self, content: bytes) -> bytes:
        mark = f'{self.revision}:{self.refresh}'
        return content.replace(b'data-launch=""', f'data-launch="{mark}"'.encode(), 1)

    def status(self, *, page=False, check=False):
        if check:
            self.refresh = web_revision()
        now = time.monotonic()
        if page:
            self.last_page = now
        visible = self.last_page is not None and now - self.last_page < 4
        if check:
            # 启动器需要下一次前台应答，刚关闭的标签页不能阻止重新打开。
            self.last_page = None
        return dict(revision=self.revision, refresh=self.refresh, visible=visible)
