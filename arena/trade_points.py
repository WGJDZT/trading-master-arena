"""成交图。账本和共享日线分开只读，行情不可用时仍展示真实成交。"""
from __future__ import annotations

import sqlite3
from bisect import bisect_left
from collections import OrderedDict
from contextlib import contextmanager
from datetime import date, datetime
from functools import lru_cache
from threading import Lock

from . import clock, databank, minute_archive, reporting, store


_bars_reader = minute_archive.ChartReader()


def set_read_reuse(enabled: bool):
    _bars_reader.enable(enabled)
    minute_archive._reader.enable(enabled)


class _Index:
    """按个体增量索引成交 ID 和净损益，翻页时只取该页的完整记录。"""

    def __init__(self):
        self.lock = Lock()
        self.executions = None
        self.by_code = {}
        self.names = {}
        self.net = {}
        self.by_day = {}
        self.recent = OrderedDict()

    def update(self, db, seq):
        prev = self.executions
        if prev and seq == prev.last_id:
            return
        if prev and seq < prev.last_id:
            self.by_code.clear()
            self.names.clear()
            self.net.clear()
            self.by_day.clear()
            self.recent.clear()
            prev = None
        # 与看板使用同一套按分分摊成本的逻辑。即使买入和卖出分在两页，
        # 也能正确计算部分卖出、回补、清仓的双边费用。
        current = reporting._Executions(db, limit=None, previous=prev)
        while current.fills:
            fill = current.fills.pop()
            self._remember(fill)
            code = fill["code"]
            self.net[fill["id"]] = fill["pnl"]
            if code:
                self.names[code] = fill["name"]
                self.by_code.setdefault(code, []).append(fill["id"])
                self.by_day.setdefault(code, {}).setdefault(fill["day"], []).append(fill["id"])
        self.executions = current

    def _remember(self, fill):
        self.recent[fill["id"]] = fill
        if len(self.recent) > 512:
            self.recent.popitem(last=False)

    def rows(self, db, ids):
        # 初读成本重算已有完整行，不再二次查库。较早的缺失行按主键分批补取。
        found = {i: self.recent[i] for i in ids if i in self.recent}
        missing = [i for i in ids if i not in found]
        for start in range(0, len(missing), 500):
            batch = missing[start:start + 500]
            marks = ",".join("?" for _ in batch)
            for row in db.execute(f"SELECT * FROM fills WHERE id IN ({marks})", batch):
                f = dict(row, pnl_raw=row["pnl"], pnl=self.net[row["id"]])
                self._remember(f)
                found[f["id"]] = f
        return [found[i].copy() for i in ids]

    def for_day(self, db, code, day):
        ids = self.by_day.get(code, {}).get(day, ())
        if not ids:
            return []
        start, end = clock.day_bounds(date.fromisoformat(day))
        return [f for f in self.rows(db, ids) if start <= f["ts"] < end]

    def page(self, db, code, before, ticket=0):
        codes = sorted(self.by_code, key=lambda c: self.by_code[c][-1], reverse=True)
        symbols = [dict(code=c, name=self.names[c], count=len(self.by_code[c])) for c in codes]
        if code and code not in self.by_code:
            raise ValueError("该个体没有此标的的成交")
        if not code and ticket:
            if ticket not in self.net:
                raise ValueError("未找到对应的成交流水")
            code = self.rows(db, [ticket])[0]["code"]
        if not code and codes:
            code = codes[0]
        entries = self.by_code.get(code, [])
        end = bisect_left(entries, before) if before else len(entries)
        if ticket:
            i = bisect_left(entries, ticket)
            if before or i == len(entries) or entries[i] != ticket:
                raise ValueError("成交流水与当前标的不符")
            # 默认命中最新页；从较早的流水跳转时，让目标成交和其后 99 笔一起可见。
            if i < end - 200:
                end = max(200, i + 100)
        fills = self.rows(db, entries[max(0, end - 200):end])
        return dict(code=code, name=self.names.get(code, ""), symbols=symbols,
                    fills=fills, has_more=end > 200)


@lru_cache(maxsize=24)
def _index(path, inode):
    # 每个账本独立加锁，替换数据库文件时不复用旧的索引。
    return _Index()


def _read_bars(db, code, last_day):
    rows = db.execute(
        "SELECT day,open,high,low,close FROM bars WHERE code=? AND day<=? "
        "ORDER BY day DESC LIMIT 60", (code, last_day)).fetchall()
    try:
        refresh = store.meta(db, "refresh", {})
        asof = int(refresh.get("updated") or 0)
        stamp = datetime.fromtimestamp(asof, clock.CN) if asof > 0 else None
        day = refresh.get("day") or (stamp.date().isoformat() if stamp else "")
    except (sqlite3.Error, TypeError, ValueError, OverflowError, OSError, AttributeError):
        day, asof, stamp = "", 0, None
    if not day:
        day = db.execute("SELECT max(day) FROM bars").fetchone()[0]
    closed = stamp and stamp.date().isoformat() == day and stamp.hour >= 15
    bars = [dict(r, partial=r["day"] == day and not closed) for r in reversed(rows)]
    return bars, asof


def _bars(code, last_day):
    try:
        rows, asof = _bars_reader.read(databank.DB, (code, last_day), _read_bars)
        return [r.copy() for r in rows], asof
    except (sqlite3.Error, OSError):
        return [], 0


@contextmanager
def _ledger(master, agent_id):
    agent = next((a for a in master.agents if a.spec.id == agent_id), None)
    if agent is None:
        raise KeyError(agent_id)
    path = agent.db_path
    index = _index(path, path.stat().st_ino)
    pool = getattr(agent, "report_pool", None) or store.ReportPool()
    with index.lock, pool.transaction(path) as db:
        seq = store.meta(db, "account", {}).get("seq")
        if seq is None:
            seq = db.execute("SELECT coalesce(max(id),0) FROM fills").fetchone()[0]
        index.update(db, seq)
        yield db, index, seq


def _series(master, agent_id, code, day, seq, fills, now):
    # 先释放交易账本，再读取独立行情库。HTTP 请求不发起外网访问。
    series = minute_archive.load(code, day)
    if series.get("day") != day or series.get("code") != code:
        raise ValueError("分时数据与成交不符")
    series = minute_archive.with_quote(series, getattr(master, "quote_cache", None), now)
    return dict(series, id=agent_id, fills=fills, fill_seq=seq)


def read(master, agent_id: str, code: str = "", before: int = 0, ticket: int = 0,
         *, include: str = "", today: bool = False) -> dict:
    if (not isinstance(code, str) or type(before) is not int or before < 0
            or type(ticket) is not int or ticket < 0):
        raise ValueError("标的或成交游标无效")
    now = clock.clock()
    current = now.date().isoformat()
    with _ledger(master, agent_id) as (db, index, seq):
        result = index.page(db, code, before, ticket)
        fills, code = result["fills"], result["code"]
        if include == "intraday" and fills:
            # 成交流水指定的日期优先于持仓入口的今日默认值。目录与标记不限于本页。
            day = current if today else fills[-1]["day"]
            if ticket:
                day = next(f["day"] for f in fills if f["id"] == ticket)
            trade_days = sorted(index.by_day[code])
            daily = index.for_day(db, code, day)
    bars, asof = _bars(code, fills[-1]["day"]) if fills else ([], 0)
    result.update(id=agent_id, fill_seq=seq, bars=bars, bars_asof=asof)
    if include == "intraday":
        result["intraday"] = None
        if fills:
            archived = {d for d in minute_archive.available_days(code) if d <= current}
            result.update(today=current, trade_days=trade_days,
                          days=sorted(archived.union(trade_days, [current])))
            result["intraday"] = _series(master, agent_id, code, day, seq, daily, now)
    return result


def ledger_page(master, agent_id, before=0):
    with _ledger(master, agent_id) as (db, index, seq):
        rows = db.execute("SELECT * FROM fills WHERE id < ? ORDER BY id DESC LIMIT 61",
                          (before or 2**63 - 1,)).fetchall()
        fills = [dict(r, pnl_raw=r["pnl"], pnl=index.net[r["id"]]) for r in rows[:60]]
    return dict(id=agent_id, fill_seq=seq, fills=fills, has_more=len(rows) > 60)


def intraday(master, agent_id, code, day, *, context=False):
    if day != date.fromisoformat(day).isoformat() or not code:
        raise ValueError("请指定交易日和标的")
    now = clock.clock()
    if context and day > now.date().isoformat():
        raise ValueError("分时日期不能晚于今天")
    with _ledger(master, agent_id) as (db, index, seq):
        if code not in index.by_code:
            raise KeyError("该个体没有此标的的成交")
        fills = index.for_day(db, code, day)
    if not fills and not context:
        raise KeyError("当日无该标的成交")
    return _series(master, agent_id, code, day, seq, fills, now)
