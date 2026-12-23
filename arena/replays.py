"""资金曲线回放数据与七个工作日保留策略。只读 SQLite，不调用任何行情接口。"""
from __future__ import annotations

import json
import logging
import sqlite3
import stat
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import clock, config, store

OUTPUT = config.ROOT / "资金曲线视频"
START = 9 * 60
CLOSE = 15 * 60
KEEP = 7
log = logging.getLogger(__name__)


def remember_closure(day: date) -> None:
    """让独立归档进程也能识别守护线程已经确认的休市日。"""
    path = config.DATA / "market-closures" / day.isoformat()
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        path.touch(exist_ok=False)


def is_workday(day: date) -> bool:
    """只查内存日历和本地休市记录，供回放、候选和持仓页面共用。"""
    if day.weekday() >= 5:
        return False
    cached, _ = clock.cached_calendar_day(day)
    if cached is not None:
        return cached
    if (config.DATA / "market-closures" / day.isoformat()).is_file():
        return False
    if day.year == 2026:
        md = day.month * 100 + day.day
        return not any(a <= md <= b for a, b in clock.HOLIDAYS_2026)
    return True


def workdays(today: date, count: int = KEEP) -> list[date]:
    """按北京时间日期倒序，跳过周末、已知的交易所休市日。"""
    out = []
    day = today
    while len(out) < count:
        if is_workday(day):
            out.append(day)
        day -= timedelta(days=1)
    return out


def _specs() -> list[config.AgentSpec]:
    # load_specs() 会自动补写配置，AgentSpec.db_path() 会新建目录。回放端仅读取。
    cfg = config.DATA / "agents.json"
    if not cfg.is_file():
        return [s for s in config.DEFAULT_AGENTS if s.enabled]
    return [config.AgentSpec(**s) for s in json.loads(cfg.read_text(encoding="utf-8"))
            if s.get("enabled", True)]


def _read_series(spec: config.AgentSpec, day: str, end: int) -> dict | None:
    path = config.AGENTS_DIR / spec.id / "paper.sqlite3"
    if not path.is_file():
        return None
    with closing(store.connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        points = {m: v for m, v in db.execute(
            "SELECT m, equity FROM curve WHERE day=? AND m BETWEEN ? AND ? ORDER BY m",
            (day, START, end)) if v is not None}
        if not points:
            return None
        # 早期版本在盘中重启时会重置 days.base。只按昨日收盘权益计算日初。
        base = next((v for stamp, v in db.execute(
            "SELECT day, equity FROM days WHERE day < ? AND equity IS NOT NULL ORDER BY day DESC",
            (day,)) if is_workday(date.fromisoformat(stamp))), config.INITIAL_CENTS)
    return dict(id=spec.id, name=spec.name, color=spec.color, base=base, points=points)


def load_day(day: date) -> dict | None:
    """北京时间 09:00–15:00，保留盘前与午休。points.get(m) 为 None 代表无采样。"""
    now = clock.clock()
    if day > now.date() or not is_workday(day):
        return None
    end = min(CLOSE, clock.minute(now)) if day == now.date() else CLOSE
    if end <= START:
        return None
    iso = day.isoformat()
    series = []
    try:
        for spec in _specs():
            row = _read_series(spec, iso, end)
            if row:
                series.append(row)
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        # 锁超时或配置正在更新时等下轮重试，不输出缺少个体的错误榜单。
        log.warning("replay read failed %s: %s", iso, exc)
        return None
    if not series:
        return None
    if end < CLOSE:
        common = set.intersection(*(set(row["points"]) for row in series))
        if not common:
            return None
        end = max(common)
        for row in series:
            row["points"] = {m: v for m, v in row["points"].items() if m <= end}
    if not any(len(s["points"]) >= 2 for s in series):
        return None  # 仅有 15:00 初始化补点，无法形成曲线
    return dict(day=iso, end=end, series=series)


def path_for(day: date, wide: bool = False) -> Path:
    suffix = "_横屏" if wide else ""
    return OUTPUT / f"资金曲线_{day.isoformat()}{suffix}.mp4"


def _marker(day: date, wide: bool = False) -> Path:
    suffix = ".wide" if wide else ""
    return OUTPUT / ".replays" / f"{day.isoformat()}{suffix}.json"


def _linked(path: Path) -> bool:
    info = path.lstat()
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def _identity(day: date, wide: bool = False) -> dict:
    path = path_for(day, wide)
    if _linked(OUTPUT) or _linked(path):
        raise ValueError("不可登记链接文件")
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError("视频文件无效")
    return dict(name=path.name, size=info.st_size, mtime_ns=info.st_mtime_ns, inode=info.st_ino)


def mark_generated(day: date, end: int = CLOSE, wide: bool = False) -> None:
    """在 MP4 成功写入并替换完成后调用。独立标识防止清理误删外来同名文件。"""
    if not isinstance(end, int) or not START <= end <= CLOSE:
        raise ValueError("结束分钟必须在 09:00 至 15:00 之间")
    record = dict(file=_identity(day, wide), end=end)
    target = _marker(day, wide)
    target.parent.mkdir(exist_ok=True)
    if _linked(target.parent):
        raise ValueError("标识目录不能是链接")
    with NamedTemporaryFile(dir=target.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(json.dumps(record).encode("utf8"))
    try:
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def video_end(day: date, wide: bool = False) -> int:
    """已登记视频的截至分钟；文件不存在、被替换或未登记时返回 0。"""
    marker = _marker(day, wide)
    try:
        if _linked(marker.parent) or _linked(marker):
            return 0
        record = json.loads(marker.read_text(encoding="utf8"))
        end = record["end"]
        if isinstance(end, int) and START <= end <= CLOSE and record["file"] == _identity(day, wide):
            return end
    except (OSError, KeyError, ValueError, TypeError):
        pass
    return 0


def is_generated(day: date, wide: bool = False) -> bool:
    return bool(video_end(day, wide))


def list_videos() -> list[str]:
    return [d.isoformat() for d in workdays(clock.clock().date()) if is_generated(d)]


def prune(today: date) -> None:
    """仅清理过期且仍与本软件登记信息一致的视频。保留所有账本及外来文件。"""
    markers = OUTPUT / ".replays"
    if not markers.is_dir() or _linked(OUTPUT) or _linked(markers):
        return
    cutoff = workdays(today)[-1]
    for path in markers.glob("????-??-??*.json"):
        wide = path.name.endswith(".wide.json")
        try:
            day = date.fromisoformat(path.name[:10])
        except ValueError:
            continue
        if day >= cutoff or path != _marker(day, wide) or not is_generated(day, wide):
            continue
        try:
            path_for(day, wide).unlink()
            path.unlink()
        except OSError as exc:
            log.warning("replay cleanup deferred %s: %s", day, exc)

