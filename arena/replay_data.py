"""独立的分钟权益存档。只由回放任务写入，导出和读取无需打开交易账本。"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import replays


_SCHEMA = """
CREATE TABLE IF NOT EXISTS replay_days (
    day TEXT PRIMARY KEY, end_minute INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS replay_agents (
    day TEXT NOT NULL REFERENCES replay_days(day) ON DELETE CASCADE,
    id TEXT NOT NULL, seq INTEGER NOT NULL, name TEXT NOT NULL,
    color TEXT NOT NULL, base_cents INTEGER NOT NULL,
    PRIMARY KEY (day, id)
);
CREATE TABLE IF NOT EXISTS replay_points (
    day TEXT NOT NULL, id TEXT NOT NULL, minute INTEGER NOT NULL,
    equity_cents INTEGER NOT NULL,
    PRIMARY KEY (day, id, minute),
    FOREIGN KEY (day, id) REFERENCES replay_agents(day, id) ON DELETE CASCADE
) WITHOUT ROWID;
"""


def _path() -> Path:
    path = replays.OUTPUT / "分钟数据.sqlite3"
    if ((path.parent.exists() and replays._linked(path.parent))
            or path.is_symlink() or (path.exists() and path.stat().st_nlink > 1)):
        raise ValueError("存档不能指向其他文件")
    return path


def _initialized(db: sqlite3.Connection) -> bool:
    """首次建库事务提交前，读者只能看到空库。拒绝改动其他同名数据库。"""
    tables = {name for name, in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")}
    if tables and tables != {"replay_days", "replay_agents", "replay_points"}:
        raise ValueError("分钟数据.sqlite3 不是回放存档")
    return bool(tables)


def save(data: dict) -> None:
    """按天原子更新，重试时不允许较早的盘中快照覆盖较晚的快照。"""
    iso, end, series = data["day"], data["end"], data["series"]
    if (date.fromisoformat(iso).isoformat() != iso or not series
            or not replays.START <= end <= replays.CLOSE):
        raise ValueError("无效的回放日期或时段")
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        if _initialized(db):
            db.execute("BEGIN IMMEDIATE")
        else:
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
        old = db.execute("SELECT end_minute FROM replay_days WHERE day=?", (iso,)).fetchone()
        if old and old[0] > end:
            return
        db.execute("DELETE FROM replay_days WHERE day=?", (iso,))
        db.execute("INSERT INTO replay_days(day,end_minute) VALUES (?, ?)", (iso, end))
        for seq, s in enumerate(series):
            db.execute("INSERT INTO replay_agents VALUES (?, ?, ?, ?, ?, ?)",
                       (iso, s["id"], seq, s["name"], s["color"], s["base"]))
            db.executemany("INSERT INTO replay_points VALUES (?, ?, ?, ?)",
                           ((iso, s["id"], m, v) for m, v in s["points"].items()
                            if replays.START <= m <= end and v is not None))


def _reader(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.3)


def load(day: date) -> dict | None:
    """复原指定日期的个体顺序、名称、颜色、基数和实测分钟点。"""
    path = _path()
    if not path.is_file():
        return None
    iso = day.isoformat()
    with closing(_reader(path)) as db:
        db.execute("BEGIN")
        if not _initialized(db):
            return None
        row = db.execute("SELECT end_minute FROM replay_days WHERE day=?", (iso,)).fetchone()
        if not row:
            return None
        agents = {i: dict(id=i, name=name, color=color, base=base, points={})
                  for i, name, color, base in db.execute(
                      "SELECT id, name, color, base_cents FROM replay_agents "
                      "WHERE day=? ORDER BY seq", (iso,))}
        for i, m, equity in db.execute(
                "SELECT id, minute, equity_cents FROM replay_points "
                "WHERE day=? ORDER BY id, minute", (iso,)):
            agents[i]["points"][m] = equity
    return dict(day=iso, end=row[0], series=list(agents.values()))


def highlights(day: date, end: int, value: dict | None = None) -> dict | None:
    """复盘摘要随分钟表一起保留。仅独立归档任务传入 value，旧存档按需升级。"""
    path = _path()
    if not path.is_file():
        return None
    with closing(_reader(path) if value is None else sqlite3.connect(path, timeout=1)) as db, db:
        if not _initialized(db):
            return None
        if value is not None:
            db.execute("BEGIN IMMEDIATE")
        cols = {r[1] for r in db.execute("PRAGMA table_info(replay_days)")}
        key = (day.isoformat(), end)
        if value is None:
            if "highlights" not in cols:
                return None
            row = db.execute("SELECT highlights FROM replay_days WHERE day=? AND end_minute=?", key).fetchone()
            return json.loads(row[0]) if row and row[0] else None
        if "highlights" not in cols:
            db.execute("ALTER TABLE replay_days ADD COLUMN highlights TEXT")
        db.execute("UPDATE replay_days SET highlights=? WHERE day=? AND end_minute=?",
                   (json.dumps(value, ensure_ascii=False), *key))
        return value


def cutoffs() -> dict[str, int]:
    path = _path()
    if not path.is_file():
        return {}
    with closing(_reader(path)) as db:
        if not _initialized(db):
            return {}
        return dict(db.execute("SELECT day,end_minute FROM replay_days ORDER BY day DESC"))


def days() -> list[str]:
    return list(cutoffs())


def coverage() -> dict[str, dict]:
    """一次查询全部存档，统计从 09:00 到各自截至分钟（含）缺失的分钟和权益格。"""
    path = _path()
    if not path.is_file():
        return {}
    with closing(_reader(path)) as db:
        if not _initialized(db):
            return {}
        # 只计算全员齐全的分钟，再从应有时长中扣除，以覆盖所有人都缺失的分钟。
        rows = db.execute("""
            WITH agents AS (
                SELECT day, COUNT(*) AS total FROM replay_agents GROUP BY day
            ), minutes AS (
                SELECT day, minute, COUNT(*) AS present FROM replay_points GROUP BY day, minute
            )
            SELECT d.day, d.end_minute, a.total,
                   COUNT(CASE WHEN m.present = a.total THEN 1 END), COALESCE(SUM(m.present), 0)
            FROM replay_days d JOIN agents a ON a.day = d.day
            LEFT JOIN minutes m ON m.day = d.day AND m.minute BETWEEN ? AND d.end_minute
            GROUP BY d.day, d.end_minute, a.total ORDER BY d.day DESC
        """, (replays.START,))
        result = {}
        for day, end, agents, complete, observed in rows:
            duration = end - replays.START + 1
            result[day] = dict(end=end, missing_minutes=duration - complete,
                               missing_cells=duration * agents - observed, agent_count=agents)
        return result


def prune(today: date) -> None:
    path = _path()
    if not path.is_file():
        return
    keep = [d.isoformat() for d in replays.workdays(today)]
    slots = ",".join("?" for _ in keep)
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute("PRAGMA foreign_keys = ON")
        if _initialized(db):
            db.execute(f"DELETE FROM replay_days WHERE day NOT IN ({slots})", keep)


def export_csv(day: date) -> bytes:
    """北京时间宽表，缺失分钟留空。没有该日存档时返回空字节串。"""
    data = load(day)
    if not data:
        return b""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    series = data["series"]
    # 固定文字前缀也防止自定义名称被表格软件当成公式。
    writer.writerow(["日期", "北京时间", *(f"权益（元）·{s['name']}" for s in series)])
    for m in range(replays.START, data["end"] + 1):
        values = (s["points"].get(m) for s in series)
        writer.writerow([data["day"], f"{m // 60:02d}:{m % 60:02d}",
                         *("" if v is None else f"{Decimal(v) / 100:.2f}" for v in values)])
    return out.getvalue().encode("utf-8-sig")
