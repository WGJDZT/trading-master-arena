"""盘后逐个只读备份。每个 SQLite 文件独立可恢复，versions.json 最后发布。"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from . import clock, config, standby, store


OUTPUT = config.ROOT / "账本备份"
log = logging.getLogger(__name__)


def _finished(db, key, day):
    return (store.meta(db, "settled") == day and store.meta(db, "reviewed") == day
            and store.meta(db, "account", {}).get("day") == day
            and db.execute("SELECT 1 FROM days WHERE day=? AND equity IS NOT NULL",
                           (day,)).fetchone() is not None
            and db.execute("SELECT 1 FROM reviews WHERE day=? AND agent_id=?",
                           (day, key)).fetchone() is not None)


@contextmanager
def _publish(path):
    """同目录临时文件。仅发布已关闭、已验证的文件，不替换同名内容。"""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="." + path.name + ".",
                                     suffix=".part", delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        yield staged
        if os.name == "nt":
            staged.rename(path)  # Windows 上目标已存在会失败
        else:
            os.link(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _verify(path, key, day):
    with closing(store.connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("快照完整性检查失败")
        if not _finished(db, key, day) or not store.verify(db):
            raise ValueError("快照日结、复盘或账本核对失败")
        params = store.meta(db, "params")
        if not isinstance(params, dict):
            raise ValueError("缺少复盘后的策略参数")
        return params


def _snapshot(source, dest, key, day, shutdown):
    if dest.is_symlink():
        raise ValueError("备份目标不能是链接")
    if dest.exists():
        return _verify(dest, key, day)
    deadline = time.monotonic() + 30

    def progress(status, remaining, total):
        if shutdown is not None and shutdown.is_set():
            raise InterruptedError("服务正在关闭")
        if time.monotonic() > deadline:
            raise TimeoutError("快照超时，稍后重试")

    with _publish(dest) as staged:
        with closing(store.connect(source, read_only=True)) as src, \
                closing(sqlite3.connect(staged)) as dst:
            src.execute("PRAGMA busy_timeout=200")
            # 在线备份会一起读取已提交到 WAL 的内容，不复制正在变化的数据库文件。
            src.backup(dst, pages=128, progress=progress, sleep=0.05)
            # 快照不依赖额外的 WAL 文件。只改写临时副本。
            dst.execute("PRAGMA journal_mode=DELETE")
        params = _verify(staged, key, day)
    return params


def _versions(path, day, ts, records):
    if path.is_symlink():
        raise ValueError("版本记录不能是链接")
    if path.exists():
        # 同一天升级或重启后，保留首次成功备份时使用的版本号。
        old = json.loads(path.read_text(encoding="utf-8"))
        saved = old["agents"]
        if (old["day"] != day or set(saved) != set(records)
                or any(not saved[k]["version"] or saved[k]["params"] != v["params"]
                       or saved[k]["strategy"] != v["strategy"] for k, v in records.items())):
            raise ValueError("已有版本记录与备份不匹配，已保留原文件")
        return
    payload = dict(day=day, ts=ts, agents=records)
    with _publish(path) as staged:
        with staged.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.flush()
            os.fsync(f.fileno())


def run_once(agents, *, now=None, shutdown=None, publish=None):
    """由独立线程调用。仅接受已启用的运行个体，绝不调用会创建目录的 spec.db_path()。"""
    now = now or clock.clock()
    day = now.date().isoformat()
    folder = OUTPUT / day
    agents = list(agents)
    errors, pending, records = {}, [], {}

    def status(state):
        result = dict(day=day, state=state, ok=len(records), total=len(agents),
                      errors=errors.copy(), pending=list(pending), ts=int(now.timestamp()),
                      directory=str(folder))
        if publish:
            publish(result)
        return result

    if (clock.minute(now) < max(config.CLOSE_SETTLE, config.REVIEW_MINUTE)
            or now.weekday() >= 5 or clock.cached_calendar_day(now.date())[0] is False):
        return status("idle")
    if not agents:
        return status("waiting")

    # 先逐一检查全体复盘进度，未齐时不创建备份目录，也不持有多份读事务。
    seen = set()
    for a in agents:
        key = a.spec.id
        try:
            if (not re.fullmatch(r"[\w-]+", key) or key.casefold() in seen
                    or Path(key).is_reserved()):
                raise ValueError("个体标识无效或重复")
            seen.add(key.casefold())
            with closing(store.connect(a.db_path, read_only=True)) as db:
                db.execute("PRAGMA busy_timeout=200")
                db.execute("BEGIN")
                if not _finished(db, key, day):
                    pending.append(key)
        except Exception as exc:
            errors[key] = str(exc)
    if errors or pending:
        return status("error" if errors else "waiting")

    try:
        if folder.resolve().parent != OUTPUT.resolve() or OUTPUT.is_symlink():
            raise ValueError("备份目录无效")
        folder.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as exc:
        errors["directory"] = str(exc)
        return status("error")
    status("running")
    for a in agents:
        if shutdown is not None and shutdown.is_set():
            return status("waiting")
        key = a.spec.id
        try:
            params = _snapshot(a.db_path, folder / (key + ".sqlite3"), key, day, shutdown)
            records[key] = dict(name=a.spec.name, strategy=a.spec.strategy,
                                version=a.strategy.version, params=params)
        except Exception as exc:
            errors[key] = str(exc)
        status("running")
    if not errors:
        try:
            _versions(folder / "versions.json", day, int(now.timestamp()), records)
        except Exception as exc:
            errors["versions"] = str(exc)
    return status("error" if errors else "ready")


def keeper(shutdown, master):
    """盘后自动重试。只向看板发布普通值，不占用交易线程、主锁或 HTTP 连接。"""
    def publish(result):
        master.diag["ledger_backup"] = result

    completed = ""
    while standby.working(shutdown, "backup"):
        now = clock.clock()
        if now.date().isoformat() != completed:
            try:
                result = run_once(master.agents, now=now, shutdown=shutdown, publish=publish)
                if result["state"] == "ready":
                    completed = result["day"]
                    log.info("ledger backup %s verified=%d", completed, result["ok"])
                elif result["state"] == "error":
                    log.warning("ledger backup deferred: %s", result["errors"])
            except Exception:
                log.exception("ledger backup deferred")
        shutdown.wait(60)
