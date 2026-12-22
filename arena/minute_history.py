"""模拟盘的独立分时补录。后台按公开证券代码拉取，盘中页面只查本地分钟库。"""
from __future__ import annotations

import logging
import re
import threading
from contextlib import closing
from datetime import timedelta

from . import clock, minute_archive, minute_sources, store

log = logging.getLogger("intraday")


def targets(paths, today):
    """仅查询近几天有实际成交的日期和代码，避免为每条成交流水发请求。"""
    since = today - timedelta(days=8)
    wanted = {}
    start, _ = clock.day_bounds(since)
    for path in paths:
        if not path.is_file():
            continue
        with closing(store.connect(path, read_only=True)) as db:
            for code, day in db.execute("SELECT DISTINCT code,day FROM fills WHERE ts >= ?", (start,)):
                if re.fullmatch(r"[0-9]{6}", code or "") and since.isoformat() <= day <= today.isoformat():
                    wanted.setdefault(code, set()).add(day)
    return wanted


def backfill(paths, today, shutdown=None):
    """对当前供应商可查范围内的成交日去重补录，完整的已归档分时无需再请求。"""
    shutdown = shutdown or threading.Event()
    wanted = targets(paths, today)
    failed = []
    fetched, saved = 0, 0
    for code, days in wanted.items():
        if shutdown.is_set():
            break
        missing = set()
        try:
            for day in days:
                item = minute_archive.load(code, day)
                if len(item["points"]) < 242 or not item["prev"]:
                    missing.add(day)
            if not missing:
                continue
            if fetched and shutdown.wait(.20):
                break
            fetched += 1
            for row in minute_sources.fetch_days(code):
                day = row["day"]
                if row["code"] != code or day not in missing or not row["points"]:
                    continue
                minute_archive.save_history(row)
                saved += 1
                missing.remove(day)
            failed.extend((code, day) for day in sorted(missing))
        except Exception:
            log.exception("minute history failed for %s", code)
            failed.extend((code, day) for day in sorted(days))
    log.info("minute history: fetched=%d saved=%d unavailable=%d", fetched, saved, len(failed))
    return dict(fetched=fetched, saved=saved, unavailable=failed)


def keeper(shutdown, agents):
    """收盘后及次日开盘前补录，和交易、日线、HTTP 请求各自独立。"""
    last = None
    while not shutdown.wait(30):
        try:
            now = clock.clock()
            m = clock.minute(now)
            if 540 <= m < 910:
                continue
            end = now.date() if m >= 910 else now.date() - timedelta(days=1)
            if last == end or any(not a.db_path.exists() for a in agents):
                continue
            last = end
            backfill([a.db_path for a in agents], end, shutdown)
        except Exception:
            log.exception("minute archive backfill deferred")
