"""候选日 K。仅读取已发布的报价与本地日线，按需补充的数据只留在图表内存中。"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
from urllib.request import Request, urlopen

from . import clock, config, databank, market, store, universe

_LIMIT = 120
_PRICES = ("open", "high", "low", "close")


def _trading_day(d):
    if d.weekday() >= 5:
        return False
    known, _ = clock.cached_calendar_day(d)
    if known is not None:
        return known
    md = d.month * 100 + d.day
    return d.year != 2026 or not any(a <= md <= b for a, b in clock.HOLIDAYS_2026)


def _latest(now):
    day = now.date()
    if clock.minute(now) < 570:
        day -= timedelta(days=1)
    while not _trading_day(day):
        day -= timedelta(days=1)
    return day.isoformat()


def _stamp(ts):
    try:
        return datetime.fromtimestamp(ts, clock.CN) if ts > 0 else None
    except (ValueError, OverflowError, TypeError, OSError):
        return None


def _clean(rows, day, asof):
    """按实际交易日期去重并升序，不对缺口补价，不接纳盘前、未来或异常的 K 线。"""
    stamp = _stamp(asof)
    valid = {}
    for row in rows:
        iso = row["day"]
        try:
            d = date.fromisoformat(iso)
        except (TypeError, ValueError):
            continue
        if d.isoformat() != iso or iso > day or not _trading_day(d):
            continue
        o, h, low, c = (row[k] for k in _PRICES)
        if (not all(type(p) is int and 0 < p <= 100_000_000 for p in (o, h, low, c))
                or not low <= o <= h or not low <= c <= h):
            continue
        v = row["volume"]
        partial = ((stamp is None and iso == day) or
                   (stamp is not None and (d > stamp.date() or (d == stamp.date() and stamp.hour < 15))))
        valid[iso] = dict(day=iso, open=o, high=h, low=low, close=c, partial=partial,
                          volume=v if type(v) is int and v >= 0 else None)
    return [valid[d] for d in sorted(valid)[-_LIMIT:]]


def _local(code, day, now):
    try:
        with closing(databank.connect(read_only=True)) as db:
            db.execute("PRAGMA busy_timeout=50")
            db.execute("BEGIN")
            rows = db.execute("SELECT day,open,high,low,close,volume FROM bars "
                              "WHERE code=? AND day<=? ORDER BY day DESC LIMIT ?",
                              (code, day, _LIMIT)).fetchall()
            try:
                asof = int(store.meta(db, "refresh", {}).get("updated") or 0)
                if asof < 0 or asof > now.timestamp() + 5:
                    asof = 0
            except (sqlite3.Error, ValueError, TypeError, AttributeError, OverflowError):
                asof = 0
        return _clean(rows, day, asof), asof
    except (sqlite3.Error, OSError):
        return [], 0


def _fetch(code, day):
    # market.daily_history 的失败重试会改变交易用的全局源冷却时间。
    # 图表查询独立限时，且只发送公开代码。ETF 不复权接口保留三位小数。
    sym = market.symbol(code)
    base = "https://web.ifzq.gtimg.cn/appstock/app/"
    urls = [base + f"kline/kline?param={sym},day,,,{_LIMIT}"]
    if code not in universe.ETF_POOL:
        urls.insert(0, base + f"fqkline/get?param={sym},day,,,{_LIMIT},qfq")
    for url in urls:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
        try:
            with urlopen(req, timeout=1.8) as r:
                payload = json.loads(r.read(500_000))
            if payload.get("code") not in (0, "0"):
                continue
            node = payload["data"][sym]
            quote = (node.get("qt") or {}).get(sym)
            if quote and (len(quote) < 3 or quote[2] != code):
                continue
            adjusted = bool(node.get("qfqday"))
            raw = node.get("qfqday") or node.get("day") or []
            rows = []
            for entry in raw:
                if not isinstance(entry, list) or len(entry) < 6:
                    continue
                try:
                    iso, o, c, h, low, vol = entry[:6]
                    lots = Decimal(str(vol))
                    if not lots.is_finite() or not 0 <= lots <= 10**12:
                        continue
                    rows.append(dict(day=iso, open=market.ticks(o), high=market.ticks(h),
                                     low=market.ticks(low), close=market.ticks(c), volume=int(lots * 100)))
                except (ValueError, TypeError, InvalidOperation, OverflowError):
                    continue
            asof = int(clock.clock().timestamp())
            if quote and len(quote) > 30 and re.fullmatch("[0-9]{14}", str(quote[30])):
                stamp = datetime.strptime(str(quote[30]), "%Y%m%d%H%M%S").replace(tzinfo=clock.CN)
                asof = min(asof, int(stamp.timestamp()))
            bars = _clean(rows, day, asof)
            if bars:
                return bars, asof, "腾讯日线 · " + ("前复权" if adjusted else "不复权")
        except (HTTPException, OSError, ValueError, TypeError, AttributeError, KeyError):
            continue
    return None


class _History:
    """每个代码、交易日合并请求，最多两个守护线程，不排长队，不在 HTTP 线程等网络。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.cache = OrderedDict()
        self.pending = set()

    def _worker(self, key):
        value = None
        try:
            value = _fetch(*key)
        finally:
            with self.lock:
                self.pending.discard(key)
                self.cache[key] = (time.monotonic() + (180 if value else 20), value)
                self.cache.move_to_end(key)
                if len(self.cache) > 64:
                    self.cache.popitem(last=False)

    def request(self, code, day):
        key = (code, day)
        with self.lock:
            entry = self.cache.get(key)
            if entry and entry[0] > time.monotonic():
                self.cache.move_to_end(key)
                return entry[1], False
            if key in self.pending or len(self.pending) >= 2:
                return None, True
            self.pending.add(key)
        try:
            threading.Thread(target=self._worker, args=(key,), name="candidate-bars", daemon=True).start()
        except RuntimeError:
            with self.lock:
                self.pending.discard(key)
            return None, False
        return None, True


_history = _History()


def read(master, agent_id: str, code: str) -> dict:
    agent = next((a for a in master.agents if a.spec.id == agent_id), None)
    if agent is None:
        raise KeyError(agent_id)
    etf = getattr(agent, "t0", getattr(agent.spec, "market", "stock") == "etf")
    if (not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code)
            or not (code in universe.ETF_POOL if etf else config.is_main_board(code))):
        raise ValueError("候选证券代码或市场不符")
    kind = "etf" if etf else "stock"
    # 只读已发布快照，不调用 get()，不刷新行情，不触发候选排名、备案和交易。
    quote = getattr(getattr(master, "quote_cache", None), "last", {}).get(code)
    if quote and (quote.code != code or quote.kind != kind):
        raise ValueError("候选证券行情不符")
    name = (quote.name if quote else None) or (universe.ETF_POOL if etf else config.STOCK_POOL).get(code)
    name = name or getattr(agent, "watchlist", {}).get(code, {}).get("name")
    now = clock.clock()
    day = _latest(now)
    bars, asof = _local(code, day, now)
    if not name and not bars:
        raise ValueError("证券不在当前可查看范围")
    source = "本地日线库" if bars else ""
    pending = False
    # 若已发布快照比晨间日线库更新，单独更新展示副本的当天蜡烛。
    live = []
    stamp = _stamp(quote.ts) if quote else None
    if stamp and quote.ts <= now.timestamp() + 5 and quote.valid():
        if stamp.date().isoformat() == day and clock.minute(stamp) >= 570:
            live = _clean([dict(day=day, open=quote.opening, high=quote.high, low=quote.low,
                                close=quote.last, volume=quote.volume)], day, quote.ts)
    coarse = etf and bars and all(r[k] % 10 == 0 for r in bars[-20:] for k in _PRICES)
    closed = day < now.date().isoformat() or now.hour >= 15
    stale = not bars or bars[-1]["day"] < day
    if bars and live and not stale:
        stale = bool(closed and live[-1]["partial"] and bars[-1]["partial"])
    elif bars and not stale and bars[-1]["partial"]:
        stale = closed or asof < now.timestamp() - 180
    elif bars and live and stale:
        prior = datetime.fromisoformat(day).replace(tzinfo=clock.CN)
        stale = bars[-1]["day"] < _latest(prior) or (closed and live[-1]["partial"])
    if len(bars) < _LIMIT or stale or coarse:
        remote, pending = _history.request(code, day)
        # 整段选择，避免将不同复权口径的历史价格拼成一条曲线。
        if remote and (not bars or remote[0][-1]["day"] > bars[-1]["day"] or
                       (remote[0][-1]["day"] == bars[-1]["day"] and len(remote[0]) >= len(bars))):
            bars, asof, source = remote
    bars = [b.copy() for b in bars]
    if live and (not bars or bars[-1]["day"] < day or quote.ts >= asof
                 or (bars[-1]["partial"] and not live[-1]["partial"])):
        if bars and bars[-1]["day"] == day:
            bars.pop()
        bars = (bars + live)[-_LIMIT:]
        source = source + " + 行情快照" if len(bars) > 1 else "行情快照"
        asof = quote.ts
    notes = []
    if pending:
        notes.append("正在补查历史日线")
    if not bars and not pending:
        notes.append("暂无可用日线，请稍后重试")
    if bars and len(bars) < _LIMIT:
        notes.append(f"当前仅有 {len(bars)} 根日 K")
    if bars and bars[-1]["day"] < day:
        notes.append("最近可用日线截至 " + bars[-1]["day"])
    if bars and bars[-1]["partial"]:
        notes.append("末根日 K 为盘中快照或收盘状态未确认")
    if coarse and source.startswith("本地") and not pending:
        notes.append("本地历史价格可能仅精确到分")
    return dict(id=agent_id, code=code, name=name or code, market=kind, volume_unit="份" if etf else "股",
                bars=bars, bars_asof=asof if bars else 0, source=source, note=" · ".join(notes),
                pending=pending)
