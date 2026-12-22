"""个体独立账本。每个 agent_id 一个 SQLite 文件，物理隔离、互不干扰。"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from . import account as acct, reporting
from .config import AgentSpec, DATA, INITIAL_CENTS
from .universe import ETF_POOL

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fills(
 id INTEGER PRIMARY KEY, ts INTEGER, day TEXT, code TEXT, name TEXT, side TEXT,
 price INTEGER, qty INTEGER, amount INTEGER, fee INTEGER, stamp INTEGER,
 impact INTEGER, pnl INTEGER, cash INTEGER, reason TEXT, strategy TEXT);
CREATE INDEX IF NOT EXISTS fills_ts ON fills(ts);
CREATE TABLE IF NOT EXISTS days(
 day TEXT PRIMARY KEY, base INTEGER, equity INTEGER, pnl INTEGER, cost INTEGER,
 trades INTEGER, win INTEGER, loss INTEGER, max_dd_bp INTEGER);
CREATE TABLE IF NOT EXISTS curve(day TEXT, m INTEGER, equity INTEGER, PRIMARY KEY(day,m)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS bars(
 day TEXT, code TEXT, close INTEGER, high INTEGER, low INTEGER, volume INTEGER,
 PRIMARY KEY(day,code)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS heartbeat(
 id INTEGER PRIMARY KEY, ts INTEGER, day TEXT, minute INTEGER,
 cycles INTEGER, theme TEXT, thought TEXT, action TEXT, equity INTEGER,
 positions INTEGER, detail TEXT);
CREATE INDEX IF NOT EXISTS hb_time ON heartbeat(ts);
CREATE TABLE IF NOT EXISTS reviews(
 id INTEGER PRIMARY KEY, ts INTEGER, day TEXT, agent_id TEXT,
 wins INTEGER, losses INTEGER, win_rate REAL, pnl INTEGER, max_dd_bp INTEGER,
 summary TEXT, tuning TEXT, report TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS review_day ON reviews(day,agent_id);
CREATE TABLE IF NOT EXISTS thoughts(
 id INTEGER PRIMARY KEY, ts INTEGER, code TEXT, kind TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS incidents(
 id INTEGER PRIMARY KEY, message TEXT NOT NULL, started_at INTEGER NOT NULL,
 last_at INTEGER NOT NULL, recovered_at INTEGER, count INTEGER NOT NULL,
 needs_decision INTEGER NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS open_incident ON incidents(message) WHERE recovered_at IS NULL;
CREATE INDEX IF NOT EXISTS incident_history ON incidents(recovered_at, id);
"""


class _ReportConnection(sqlite3.Connection):
    """只供巡检使用。data_version 仅可在同一个连接中比较。"""
    curve_cache = None


def connect(path: Path, read_only: bool = False, *, reusable=False) -> sqlite3.Connection:
    if read_only:
        db = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5,
                             check_same_thread=not reusable,
                             factory=_ReportConnection if reusable else sqlite3.Connection)
        db.execute("PRAGMA query_only=ON")
    else:
        db = sqlite3.connect(path, timeout=5)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    return db


class ReportPool:
    """一个个体最多留一条空闲只读连接。并发请求另开连接，绝不共用事务或等待同业请求。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._enabled = False
        self._idle = None

    def enable(self, enabled: bool):
        with self._lock:
            self._enabled = enabled
            idle, self._idle = self._idle, None
        if idle is not None:
            idle.close()

    @contextmanager
    def transaction(self, path):
        with self._lock:
            reuse = self._enabled
            db, self._idle = self._idle, None
        if db is None:
            db = connect(path, read_only=True, reusable=reuse)
        try:
            db.execute("BEGIN")
            yield db
            db.rollback()  # 释放 WAL 快照后才能归还。异常或关闭期间的连接直接丢弃。
            if reuse:
                with self._lock:
                    if self._enabled and self._idle is None:
                        self._idle, db = db, None
        finally:
            if db is not None:
                db.close()


def report_curve(db, today, *, full=True):
    """报表在已建立的同一读事务中调用。没有提交时可复用当日曲线，保留全天时段。"""
    version = None
    if isinstance(db, _ReportConnection):
        version = db.execute("PRAGMA data_version").fetchone()[0]
        cache = db.curve_cache
        if cache and cache[:2] == (today, version):
            return list(map(list, cache[2])) if full else cache[2]
    # 每次 sqlite3_step 都可能让出 GIL。按分钟排序后一次取完，避免逐点争用。
    sql = ("SELECT m,equity FROM curve WHERE day=? AND m BETWEEN 540 AND 900 "
           "AND equity IS NOT NULL ORDER BY m")
    try:
        packed = db.execute(f"SELECT json_group_array(json_array(m,equity)) FROM ({sql})",
                            (today,)).fetchone()[0]
        # JSON 整数直接解析为 int，不经过浮点数。缓存内部仍使用元组。
        points = list(map(tuple, json.loads(packed or "[]")))
    except sqlite3.OperationalError as exc:
        if not str(exc).startswith(("no such function: json", "JSON cannot hold BLOB")):
            raise
        cursor = db.execute(sql, (today,))
        cursor.row_factory = None
        points = cursor.fetchall()
    if full and version is not None:
        db.curve_cache = (today, version, points)
    return list(map(list, points)) if full else points


def meta(db, key, default=None):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",
               (key, json.dumps(value, ensure_ascii=False, allow_nan=False)))


def record_failure(db, message: str, ts: int, needs_decision: bool) -> None:
    """同一未恢复错误只更新次数和末次发生时间，恢复后复发另开记录。"""
    db.execute("""INSERT INTO incidents(message,started_at,last_at,count,needs_decision)
                  VALUES(?,?,?,1,?)
                  ON CONFLICT(message) WHERE recovered_at IS NULL DO UPDATE SET
                    count=count+1, last_at=excluded.last_at,
                    needs_decision=max(needs_decision,excluded.needs_decision)""",
               (message, ts, ts, int(needs_decision)))


def record_recovery(db, ts: int, decided: bool) -> None:
    db.execute("""UPDATE incidents SET recovered_at=?
                  WHERE recovered_at IS NULL AND (needs_decision=0 OR ?)""",
               (ts, int(decided)))


def current_errors(db) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT * FROM incidents WHERE recovered_at IS NULL ORDER BY last_at DESC,id DESC")]


def incident_report(db) -> dict:
    history = [dict(row) for row in db.execute(
        "SELECT * FROM incidents WHERE recovered_at IS NOT NULL "
        "ORDER BY recovered_at DESC,id DESC LIMIT 20")]
    return dict(current=current_errors(db), history=history, legacy=meta(db, "last_error", ""),
                legacy_evidence=meta(db, "legacy_error_evidence"))


@lru_cache(maxsize=32)
def _legacy_log_bounds(path: Path, message: str):
    """旧版日志没有个体标识。仅提取同类异常的服务时间范围，不能归为个人时间。"""
    stamp = None
    times = []
    try:
        with path.open(encoding="utf8", errors="replace") as log:
            for line in log:
                if line[:4].isdigit() and line[4:5] == "-":
                    stamp = line[:19] if " ERROR tick failed" in line else None
                elif stamp and line.strip() == message:
                    times.append(int(datetime.fromisoformat(stamp).timestamp()))
                    stamp = None
    except (OSError, ValueError, OverflowError):
        return None
    return (min(times), max(times)) if times else None


def preserve_legacy_evidence(db) -> None:
    message = meta(db, "last_error")
    if not message or meta(db, "legacy_error_evidence"):
        return
    bounds = _legacy_log_bounds(DATA / "service.log", message)
    if bounds:
        first, last = bounds
        next_ts = db.execute("SELECT min(ts) FROM heartbeat WHERE ts>?", (last,)).fetchone()[0]
        if next_ts:
            put(db, "legacy_error_evidence", dict(first_log_at=first, last_log_at=last,
                                                  next_heartbeat_at=next_ts))


def load(db) -> acct.Account:
    raw = meta(db, "account")
    return acct.Account.restore(raw) if raw else acct.Account()


def save(db, s: acct.Account) -> None:
    put(db, "account", s.snapshot())


def write_fill(db, f: acct.Fill) -> None:
    db.execute("""INSERT OR REPLACE INTO fills
      (id,ts,day,code,name,side,price,qty,amount,fee,stamp,impact,pnl,cash,reason,strategy)
      VALUES(:id,:ts,:day,:code,:name,:side,:price,:qty,:amount,:fee,:stamp,:impact,
             :pnl,:cash,:reason,:strategy)""", asdict(f))


def verify(db) -> bool:
    """从成交流水独立复算，确认账户无篡改、无串账。"""
    s = load(db)
    rows = [acct.Fill(*[r[k] for k in (
        "id", "ts", "day", "code", "name", "side", "price", "qty", "amount",
        "fee", "stamp", "impact", "pnl", "cash", "reason", "strategy")])
        for r in db.execute("SELECT * FROM fills ORDER BY id")]
    cash, pos, realized, cost = acct.replay(rows)
    if cash != s.cash or realized != s.realized:
        raise ValueError("账户复算不符")
    if set(pos) != set(s.positions):
        raise ValueError("持仓复算不符")
    for c, p in pos.items():
        if p.qty != s.positions[c].qty:
            raise ValueError(f"{c} 份额复算不符")
    return True


def round_trips(db) -> list[dict]:
    """按完整开平仓配对，按清仓时间从早到晚返回，净额含双边费用。"""
    return list(reversed(reporting._Executions(db, 0, trip_limit=None).trips))


def _equities(db):
    return list(db.execute("SELECT day,equity,max_dd_bp FROM days "
                           "WHERE equity IS NOT NULL ORDER BY day"))


def performance(db, days: int = 0, *, cache=None, seq=None, through=None) -> dict:
    trades = reporting.history(db, cache=cache, seq=seq)
    return reporting.performance(_equities(db), trades, days=days, through=through)


def daily_pnl(db, day: str | None = None) -> dict:
    """按前一交易日权益复算，不改写原有日结行。"""
    if day:
        r = db.execute("SELECT * FROM days WHERE day=?", (day,)).fetchone()
    else:
        r = db.execute("SELECT * FROM days ORDER BY day DESC LIMIT 1").fetchone()
    if not r or r["equity"] is None:
        return {}
    d = r["day"]
    base = settlement_base(db, d)
    if base is None:
        base = INITIAL_CENTS
    stats = reporting.history(db)
    return dict(r, base=base, pnl=r["equity"] - base, trades=stats.counts[d],
                cost=stats.fees[d], win=stats.wins[d], loss=stats.losses[d])


def settlement_base(db, day: str) -> int | None:
    """上一交易日结算权益，用作当日盈亏基准。

    只取 day 之前的行：当日盘中会按分钟 upsert 当日行，若直接取「最近一行」，
    服务重启后基准会变成重启前的盯市权益，当日盈亏被凭空截断。
    无历史结算行时返回 None，由 roll_day 用当前盯市权益兜底（首次启动）。
    """
    r = db.execute("SELECT equity FROM days WHERE day < ? AND equity IS NOT NULL ORDER BY day DESC LIMIT 1",
                   (day,)).fetchone()
    return int(r["equity"]) if r else None


def monthly_pnl(db) -> dict[str, int]:
    """按月汇总盈亏（分）。"""
    out: dict[str, int] = {}
    previous = INITIAL_CENTS
    for r in _equities(db):
        month = r["day"][:7]
        out[month] = out.get(month, 0) + r["equity"] - previous
        previous = r["equity"]
    return out


def save_day(db, day: str, s: acct.Account, quotes: dict, *, cache=None) -> None:
    totals = reporting.history(db, cache=cache, seq=s.seq)
    equity = s.marked_equity(quotes)
    db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?,?,?,?,?,?)",
               (day, s.base, equity, equity - s.base, totals.fees[day],
                totals.counts[day], totals.wins[day], totals.losses[day], s.max_drawdown_bp))


def save_curve(db, day: str, m: int, equity: int) -> None:
    # 同一分钟内重启，不能以第二次估值改写已经固定的收盘点。
    sql = ("INSERT OR IGNORE INTO curve VALUES(?,?,?)" if m == 900 else
           "INSERT OR REPLACE INTO curve VALUES(?,?,?)")
    db.execute(sql, (day, m, equity))


def log_heartbeat(db, ts: int, day: str, minute_: int, cycles: int,
                  theme: str, thought: str, action: str, s: acct.Account,
                  quotes: dict, detail: str = "", *, verified: bool = False) -> None:
    cur = db.execute("""INSERT INTO heartbeat
      (ts,day,minute,cycles,theme,thought,action,equity,positions,detail)
      VALUES(?,?,?,?,?,?,?,?,?,?)""",
               (ts, day, minute_, cycles, theme, thought, action,
                s.marked_equity(quotes), len(s.positions), detail))
    if verified:
        # 用首条新口径的 ID 区分历史心跳，不改写已有记录。
        db.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('execution_heartbeat_from',?)",
                   (str(cur.lastrowid),))


def fill_summary(fills: list[acct.Fill]) -> tuple[str, str]:
    """用成交单本身的代码和实际数量展示，不从持仓变化推断。"""
    sides = {f.side for f in fills}
    action = fills[0].side if len(sides) == 1 else "买卖成交"
    text = " ｜ ".join(f"{f.side} {f.code} {f.qty}{'份' if f.code in ETF_POOL else '股'}"
                      for f in fills)
    return action, text


def recent_heartbeat(db, limit: int = 5) -> list[dict]:
    sql = "SELECT * FROM heartbeat ORDER BY ts DESC LIMIT ?"
    try:
        # 同一读快照内一次取回心跳及新旧格式分界，原有成交核实规则不变。
        packed, marker = db.execute(f"""
            SELECT json_group_array(json_object(
                'id',id,'ts',ts,'day',day,'minute',minute,'cycles',cycles,
                'theme',theme,'thought',thought,'action',action,'equity',equity,
                'positions',positions,'detail',detail)),
                (SELECT v FROM meta WHERE k='execution_heartbeat_from')
            FROM ({sql})""", (limit,)).fetchone()
        rows = json.loads(packed or "[]")
        first = json.loads(marker) if marker else None
    except sqlite3.OperationalError as exc:
        # 不要求旧版 SQLite 安装 JSON1，兼容早期心跳表字段。
        if not str(exc).startswith(("no such function: json", "no such column:",
                                    "JSON cannot hold BLOB")):
            raise
        rows = [dict(r) for r in db.execute(sql, (limit,))]
        first = meta(db, "execution_heartbeat_from")
    legacy = [h for h in rows if (first is None or h["id"] < first)
              and h["action"] in ("买入", "卖出")]
    if not legacy:
        return rows
    # 旧版同一轮的成交和心跳均使用 tick 开始的时间戳。30 秒桶内的其它
    # 轮次不能归到当前信号；没有同秒成交时，只对整日无此方向流水的情况作判断。
    by_time = {}
    stamps = {h["ts"] for h in legacy}
    placeholders = ",".join("?" for _ in stamps)
    for row in db.execute(f"SELECT * FROM fills WHERE ts IN ({placeholders}) ORDER BY id",
                          tuple(stamps)):
        by_time.setdefault(row["ts"], []).append(acct.Fill(**dict(row)))
    # 仅未匹配的历史信号需要检查当日是否成交；借已有 fills_ts 做范围查询。
    from .clock import day_bounds
    directions = set()
    for day in {h["day"] for h in legacy if h["ts"] not in by_time}:
        first_ts, end_ts = day_bounds(date.fromisoformat(day))
        directions.update((day, r[0]) for r in db.execute(
            "SELECT DISTINCT side FROM fills WHERE ts >= ? AND ts < ? AND day=?",
            (first_ts, end_ts, day)))
    for h in legacy:
        h["detail"] = " · ".join(filter(None, ["历史信号", h["thought"], h["detail"]]))
        fills = by_time.get(h["ts"])
        if fills:
            h["action"], h["thought"] = fill_summary(fills)
        elif (h["day"], h["action"]) not in directions:
            h["thought"] = f"当日账本无{h['action']}成交，历史信号未记录原因"
            h["action"] = "未成交"
        else:
            h["action"], h["thought"] = "历史信号", "历史信号，未核实成交"
    return rows


def save_bar(db, day: str, code: str, bar) -> None:
    db.execute("INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?)",
               (day, code, bar.close, bar.high, bar.low, bar.volume))


def load_bars(db, code: str, limit: int = 260) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT * FROM bars WHERE code=? ORDER BY day DESC LIMIT ?", (code, limit))]


def save_review(db, rec: dict) -> None:
    db.execute("""INSERT OR REPLACE INTO reviews
      (ts,day,agent_id,wins,losses,win_rate,pnl,max_dd_bp,summary,tuning,report)
      VALUES(:ts,:day,:agent_id,:wins,:losses,:win_rate,:pnl,:max_dd_bp,
             :summary,:tuning,:report)""", rec)


def review_rows(db, limit: int = 10) -> list[dict]:
    return [dict(r) for r in db.execute(
        "SELECT * FROM reviews ORDER BY ts DESC LIMIT ?", (limit,))]


def latest_review(db, limit: int = 10) -> list[dict]:
    notes = review_rows(db, limit)
    if not notes:
        return []
    rows = _equities(db)
    return reporting.reviews_as_of(notes, rows, reporting.history(db),
                                  drawdowns=reporting._past_drawdowns(db, rows)[2])
