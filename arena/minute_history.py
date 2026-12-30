"""模拟盘的独立分时补录。后台按公开证券代码拉取，盘中页面只查本地分钟库。"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
from contextlib import closing
from datetime import timedelta

from . import clock, databank, minute_archive, minute_sources, standby, store

log = logging.getLogger("intraday")
_WINDOW = timedelta(days=8)
_SOURCE_DAYS = 5


def targets(paths, today):
    """只取近期成交或仍持仓的代码。以结算日和成交日确定已知交易日，跨个体去重。"""
    since = today - _WINDOW
    start, _ = clock.day_bounds(since)
    _, end = clock.day_bounds(today)
    codes, dates = set(), set()
    for path in paths:
        if not path.is_file():
            continue
        with closing(store.connect(path, read_only=True)) as db:
            db.execute("BEGIN")
            dates.update(day for day, in db.execute("SELECT day FROM days WHERE day BETWEEN ? AND ?",
                                                    (since.isoformat(), today.isoformat())))
            for code, day in db.execute("SELECT DISTINCT code,day FROM fills WHERE ts>=? AND ts<?",
                                        (start, end)):
                if re.fullmatch(r"[0-9]{6}", code or "") and since.isoformat() <= day <= today.isoformat():
                    codes.add(code)
                    dates.add(day)
            positions = store.meta(db, "account", {}).get("positions", {})
            codes.update(c for c, pos in positions.items()
                         if re.fullmatch(r"[0-9]{6}", c) and pos.get("qty", 0) > 0)
    # 刚启动的竞技场可能只有几天结算记录。从本地日线补足更早交易日，不猜休市日。
    if codes and len(dates) < _SOURCE_DAYS and databank.DB.is_file():
        try:
            with closing(store.connect(databank.DB, read_only=True)) as db:
                dates.update(day for day, in db.execute(
                    "SELECT DISTINCT day FROM bars WHERE day BETWEEN ? AND ? ORDER BY day DESC LIMIT ?",
                    (since.isoformat(), today.isoformat(), _SOURCE_DAYS)))
        except (OSError, sqlite3.Error):
            log.warning("本地日线日期不可用，按已知结算日和成交日补录")
    recent = sorted(dates)[-_SOURCE_DAYS:]
    return {code: set(recent) for code in sorted(codes)}


def _complete(item):
    return len(item["points"]) >= 242 and bool(item.get("prev"))


def backfill(paths, today, shutdown=None):
    """每个代码至多一次五日请求，补齐成交前后及持仓期间没有买卖点的分时。"""
    scheduled = shutdown is not None
    shutdown = shutdown or threading.Event()
    wanted = targets(paths, today)
    since, end = (today - _WINDOW).isoformat(), today.isoformat()
    failed = []
    fetched, saved = 0, 0
    for code, days in wanted.items():
        if shutdown.is_set():
            break
        try:
            local = {day: minute_archive.load(code, day) for day in days}
            missing = {day for day, item in local.items() if not _complete(item)}
            if days and not missing:
                continue
            if fetched and shutdown.wait(.20):
                break
            # 开盘前启动的长队列到 09:00 停止，避免把后台请求带入运行时段。
            if scheduled and 540 <= clock.minute(clock.clock()) < 910:
                break
            fetched += 1
            # 刚启用的个体可能没有更早的结算日。只保存同一证券实际返回的邻日。
            rows = {r["day"]: r for r in minute_sources.fetch_days(code)
                    if r["code"] == code and since <= r["day"] <= end and r["points"]}
            for day in sorted(rows)[-_SOURCE_DAYS:]:
                row = rows[day]
                old = local.get(day) or minute_archive.load(code, day)
                missing.discard(day)
                if _complete(old):
                    continue
                # 停牌或缺分钟时供应商可能连续返回同一份残缺记录，避免重复写库。
                if old.get("source") == row.get("source") and (
                        not row.get("prev") or row["prev"] == old.get("prev")):
                    prices = dict(old["points"])
                    if all(prices.get(m) == px for m, px in row["points"]):
                        continue
                minute_archive.save_history(row)
                saved += 1
            failed.extend((code, day) for day in sorted(missing))
        except Exception:
            log.exception("minute history failed for %s", code)
            failed.extend((code, day) for day in sorted(days))
    log.info("minute history: fetched=%d saved=%d unavailable=%d", fetched, saved, len(failed))
    return dict(fetched=fetched, saved=saved, unavailable=failed)


def keeper(shutdown, agents):
    """收盘后及次日开盘前补录，和交易、日线、HTTP 请求各自独立。"""
    last = None
    while not shutdown.wait(30) and standby.working(shutdown, "history"):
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
