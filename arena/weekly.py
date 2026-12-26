"""按自然周汇总参赛账户的日结和完整平仓，仅在打开周复盘时读取。"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta

from . import clock, reporting, store
from .config import INITIAL_CENTS


def monday(value: str) -> str:
    if value == "":
        return ""
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError("日期格式应为 YYYY-MM-DD")
    return (day - timedelta(days=day.weekday())).isoformat()


def historical_name(header, day, fallback):
    # 账户可能中途更换选手，只认对应日期的复盘标题。
    title = (header or "").partition("\n")[0].strip()
    suffix = f" · {day} 复盘"
    if title.startswith("# ") and title.endswith(suffix):
        return title[2:-len(suffix)].strip() or fallback
    return fallback


def _settlements(db, spec, today):
    # days 在盘中也更新。优先采用收盘标记或已提交的笔记，兼容无标记的旧库。
    settled = store.meta(db, "settled")
    rows = db.execute("""
        SELECT d.day, d.equity, r.day IS NOT NULL AS note, substr(r.report,1,120) AS header
        FROM days d LEFT JOIN reviews r ON r.day=d.day AND r.agent_id=?
        WHERE d.equity IS NOT NULL AND
              (d.day<=? OR r.day IS NOT NULL OR (? IS NULL AND d.day<?))
        ORDER BY d.day""", (spec.id, settled, settled, today))
    weeks = {}
    base = INITIAL_CENTS
    for row in rows:
        day, equity = row["day"], row["equity"]
        weeks.setdefault(monday(day), []).append(dict(
            day=day, base=base, equity=equity, pnl=equity - base,
            note=bool(row["note"]), name=historical_name(row["header"], day, spec.name)))
        base = equity
    return weeks


def _rounds(db, days):
    # 从首笔成交配对，跨周分批卖出只在归零当日算一轮。按流水所属日筛选，
    # 避免依赖系统时区，也不混入未结算日的成交。
    history = reporting._Executions(db, 0, trip_limit=None)
    for row in days:
        row.update(fees=history.fees[row["day"]], trades=history.counts[row["day"]])
    placeholders = ",".join("?" for _ in days)
    exits = {r[0] for r in db.execute(
        f"SELECT id FROM fills WHERE side='卖出' AND day IN ({placeholders})",
        [r["day"] for r in days])}
    trips = [t for t in history.trips if t["id"] in exits]

    def extreme(sign):
        trip = max((t for t in trips if sign * t["pnl"] > 0),
                   key=lambda t: sign * t["pnl"], default=None)
        if trip:
            return {k: trip[k] for k in ("code", "name", "entry", "exit", "pnl", "reason")}

    return dict(closed=len(trips), wins=sum(t["pnl"] > 0 for t in trips),
                flat=sum(t["pnl"] == 0 for t in trips), realized=sum(t["pnl"] for t in trips),
                best=extreme(1), worst=extreme(-1))


def _empty(spec, unavailable=False):
    return dict(id=spec.id, name=spec.name, days=[], unavailable=unavailable,
                closed=0, wins=0, flat=0, realized=0, best=None, worst=None)


def read(master, week=""):
    """空日期选择最近有日结的周；指定周没有记录则返回空日期列表。金额均为分。"""
    requested = monday(week)
    today = clock.clock().date().isoformat()
    weeks, agents, unavailable = set(), [], []
    participants = tuple(master.agents)
    for agent in participants:
        spec = agent.spec
        item = _empty(spec)
        try:
            with agent.report_pool.transaction(agent.db_path) as db:
                by_week = _settlements(db, spec, today)
                weeks.update(by_week)
                days = by_week.get(requested or max(weeks, default=""))
                if days:
                    item.update(name=days[-1]["name"], days=days, **_rounds(db, days))
        except (OSError, sqlite3.Error, ValueError, TypeError, ArithmeticError):
            logging.exception("weekly review unavailable for %s", spec.id)
            item = _empty(spec, unavailable=True)
            unavailable.append(spec.id)
        agents.append(item)

    current = requested or max(weeks, default="")
    # 各个体异步结算，后读的账本可能才有新一周。不可把前一周的数据挪到本周。
    for i, item in enumerate(agents):
        if item["days"] and monday(item["days"][0]["day"]) != current:
            agents[i] = _empty(participants[i].spec)
    dates = sorted({row["day"] for item in agents for row in item["days"]})
    return dict(weeks=sorted(weeks, reverse=True), current=current, days=dates,
                agents=agents, unavailable=unavailable)
