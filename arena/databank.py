"""共享只读行情仓库：全市场分层前复权日线缓存。

个体之间仍然物理隔离（各自 SQLite 账本），只有「公共市场历史数据」是共享的：
由主体单点刷新，所有个体以只读方式读取，避免 12 个个体重复打行情接口被限流。
该库不存任何个体资金/持仓/成交信息。

覆盖分层（优化点）：full=全市场、active=按成交额活跃池 TOP N + 个体持仓 +
策略指定 universe。全市场 3000+ 只逐个拉日线需要数千次请求，默认 active
以保证启动速度与接口礼貌；可在 config.BARS_COVERAGE 切换为 full。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Callable

from . import clock, market, standby, universe
from .config import BARS_COVERAGE, BARS_TOP, QUANT_DIR, STOCK_POOL

DB = QUANT_DIR / "bars.sqlite3"
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bars(
 day TEXT, code TEXT, open INTEGER, close INTEGER, high INTEGER, low INTEGER,
 volume INTEGER, PRIMARY KEY(day,code)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS bars_code_day ON bars(code, day DESC);
"""

log = logging.getLogger("databank")
_PROBE_SIZE = 8
_bars_lock = threading.Lock()
_bars_cache: dict[str, list[dict]] | None = None
_bars_key = ""


def connect(read_only: bool = True) -> sqlite3.Connection:
    if read_only:
        db = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        db.execute("PRAGMA query_only=ON")
    else:
        QUANT_DIR.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(DB, timeout=10)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
    db.row_factory = sqlite3.Row
    return db


def ensure() -> None:
    with closing(connect(False)):
        pass


def invalidate() -> None:
    global _bars_cache, _bars_key
    with _bars_lock:
        _bars_cache, _bars_key = None, ""


def _meta(db, key, default=None):
    row = db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


_published: dict = {}


def published_status() -> dict:
    """页面只读维护线程已发布的统计，启动初期尚无数据时显示未就绪。"""
    return dict(_published, pool=len(STOCK_POOL)) if _published else dict(
        day="", codes=0, bars=0, updated=0, fails=0, ready=False,
        coverage=BARS_COVERAGE, requested=0, pool=len(STOCK_POOL))


def status() -> dict:
    global _published
    result = _read_status()
    _published = result.copy()
    return result


def _read_status() -> dict:
    if not DB.exists():
        return dict(day="", codes=0, bars=0, updated=0, fails=0, ready=False,
                    coverage=BARS_COVERAGE, requested=0, pool=len(STOCK_POOL))
    try:
        with closing(connect()) as db:
            m = _meta(db, "refresh", {})
            bars = db.execute("SELECT count(*) FROM bars").fetchone()[0]
        return dict(day=m.get("day", ""), codes=m.get("codes", 0), bars=bars,
                    updated=m.get("updated", 0), fails=m.get("fails", 0),
                    coverage=m.get("coverage", BARS_COVERAGE),
                    requested=m.get("requested", 0), pool=len(STOCK_POOL),
                    ready=bars > 0)
    except (sqlite3.Error, ValueError):
        return dict(day="", codes=0, bars=0, updated=0, fails=0, ready=False,
                    coverage=BARS_COVERAGE, requested=0, pool=len(STOCK_POOL))


def plan(quotes: dict | None = None, extra_codes: list[str] | None = None,
         coverage: str | None = None) -> list[str]:
    """本轮日线覆盖清单。ETF 池与个体持仓/策略 universe 恒包含。"""
    cov = coverage or BARS_COVERAGE
    qs = quotes if quotes is not None else {}
    if cov == "full":
        base = list(STOCK_POOL)
    else:
        base = market.active_ranking(qs, BARS_TOP)
        if not base:
            base = list(STOCK_POOL)[:BARS_TOP]
    wanted = set(base) | set(universe.ETF_POOL) | set(extra_codes or [])
    return [c for c in sorted(wanted) if c in STOCK_POOL or c in universe.ETF_POOL]


def refresh(day: str | None = None, codes: list[str] | None = None,
            force: bool = False, fetch=clock.download, workers: int = 10,
            quotes: dict | None = None, extra_codes: list[str] | None = None,
            coverage: str | None = None) -> dict:
    """刷新分层日线。成功覆盖 >=60% 标的才写入当日完成标记，否则下次继续重试。"""
    day = day or clock.clock().date().isoformat()
    cov = coverage or BARS_COVERAGE
    wanted = list(codes) if codes is not None else plan(quotes, extra_codes, cov)
    st = status()
    # 「当日已刷新」不足以判定完成：扩池/切换覆盖范围/上次成功率过低都要重刷
    adequate = st.get("codes", 0) >= max(1, int(len(wanted) * 0.6))
    if (not force and st.get("day") == day and st.get("coverage") == cov and adequate):
        return st
    if not wanted:
        return st

    def one(code: str):
        try:
            return code, market.daily_history(code, 120, fetch)
        except Exception as exc:
            log.debug("bars %s unavailable: %s", code, exc)
            return code, []

    # 分散取样并每分钟轮换，避免少数长期无数据的标的一直阻断全池刷新。
    # 全部源不可用时，保留旧库及内存缓存，由 keeper 在下一轮重试。
    size = min(_PROBE_SIZE, len(wanted))
    offset = int(time.time() // 60)
    sample = {(offset + i * len(wanted) // size) % len(wanted) for i in range(size)}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        probe = (wanted[i] for i in sorted(sample))
        fetched = [(code, bars) for code, bars in ex.map(one, probe) if bars]
        if not fetched:
            log.warning("databank probe failed day=%s ok=0/%d deferred=%d; keeping cache",
                        day, size, len(wanted) - size)
            return st
        remaining = (c for i, c in enumerate(wanted) if i not in sample)
        fetched.extend((code, bars) for code, bars in ex.map(one, remaining) if bars)
    fails = len(wanted) - len(fetched)
    ensure()
    with closing(connect(False)) as db:
        for code, bars in fetched:
            db.executemany(
                "INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?)",
                [(b.day, code, b.open, b.close, b.high, b.low, b.volume) for b in bars])
        ok = len(fetched)
        if ok >= max(1, int(len(wanted) * 0.6)):
            db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",
                       ("refresh", json.dumps(dict(day=day, codes=ok, fails=fails,
                                                   coverage=cov, requested=len(wanted),
                                                   updated=int(time.time())))))
        db.commit()
    invalidate()
    log.info("databank refresh day=%s coverage=%s ok=%d/%d fail=%d",
             day, cov, len(fetched), len(wanted), fails)
    return status()


def history_all(limit: int = 260) -> dict[str, list[dict]]:
    """返回 {code: [日线 dict 升序]}，供策略信号计算。

    进程内按 (日线库刷新日, limit) 缓存：全池查询一次，12 个个体共享只读引用，
    避免扩池后每个个体每 30 秒全表扫描造成 CPU/IO 放大。策略层只读不修改。
    """
    global _bars_cache, _bars_key
    if not DB.exists():
        return {}
    # 仅需刷新日，不必让 12 个个体每轮重复统计整张日线表。
    try:
        with closing(connect()) as db:
            day = _meta(db, "refresh", {}).get("day", "")
    except (sqlite3.Error, ValueError):
        day = ""
    key = f"{day}|{limit}"
    with _bars_lock:
        if _bars_cache is not None and _bars_key == key:
            return dict(_bars_cache)
        try:
            with closing(connect()) as db:
                rows = db.execute(
                    "SELECT * FROM bars WHERE day >= "
                    "(SELECT COALESCE(MIN(day),'') FROM (SELECT DISTINCT day FROM bars ORDER BY day DESC LIMIT ?)) "
                    "ORDER BY code, day", (limit,)).fetchall()
            out: dict[str, list[dict]] = {}
            for r in rows:
                out.setdefault(r["code"], []).append(dict(r))
            out = {c: v[-limit:] for c, v in out.items()}
            _bars_cache, _bars_key = out, key
            return dict(out)
        except sqlite3.Error:
            return {}


def keeper(shutdown, cache=None, planner: Callable[[], list[str]] | None = None,
           interval: float = 60.0) -> None:
    """主体维护线程：每天自动刷新一次公共日线，整个生命周期无需人工干预。"""
    ensure()
    while standby.working(shutdown, "regular"):
        try:
            today = clock.clock().date().isoformat()
            quotes = dict(cache.last) if cache is not None else {}
            st = status()
            wanted = plan(quotes, list(planner()) if planner else [])
            enough = st.get("codes", 0) >= max(1, int(len(wanted) * 0.6))
            if st.get("day") != today or st.get("coverage") != BARS_COVERAGE or not enough:
                refresh(today, quotes=quotes, extra_codes=list(planner()) if planner else [])
        except Exception:
            log.exception("databank refresh failed")
        shutdown.wait(interval)
