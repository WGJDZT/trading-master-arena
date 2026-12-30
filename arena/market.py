"""全市场行情层：腾讯批量快照 + 多源前复权日线，纯标准库。

价格整数化为「厘」(0.001 元)；成交量为股；成交额为元取整。
主体单点维护一帧共享快照，所有个体只读拷贝；个体之间不重复打行情接口。

制度上个股只接受 ±10% 主板；ETF 池是 T+0 高频个体的独立市场（无涨跌停、
免印花税），两者在同一帧快照中共存但由个体过滤，互不干扰。
风格上不做任何限制（涨停/跌停/高位均可交易）。
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Callable

from . import clock, market_weight, opening, universe
from .clock import CN
from .config import (LIMIT_BP, PRE_OPEN, QUOTE_BATCH, QUOTE_WORKERS, QUOTE_INTERVAL,
                     QUOTE_INTERVAL_IDLE, QUOTE_INTERVAL_PRE, STOCK_POOL,
                     TAIL_WINDOW, is_main_board, tradable)

Fetcher = Callable[[str, str], bytes]
log = logging.getLogger("market")


def quote_interval(now: datetime) -> float:
    """三档快照节奏：连续竞价 10s / 竞价与尾盘 15s / 其它休市 60s。"""
    m = clock.minute(now)
    if clock.session(m):
        return QUOTE_INTERVAL
    if PRE_OPEN[0] <= m < PRE_OPEN[1] or TAIL_WINDOW[0] <= m <= 901:
        return QUOTE_INTERVAL_PRE
    return QUOTE_INTERVAL_IDLE


def kind_of(code: str) -> str:
    return "etf" if code in universe.ETF_POOL else "stock"


def all_codes() -> set[str]:
    return set(STOCK_POOL) | set(universe.ETF_POOL)


@dataclass(frozen=True)
class Quote:
    code: str
    ts: int
    name: str
    last: int          # 厘
    prev: int
    opening: int
    high: int
    low: int
    bid: int
    ask: int
    bid_size: int
    ask_size: int
    volume: int            # 股
    amount: int            # 元
    turnover_bp: int = 0   # 换手率，bp（100bp=1%）
    kind: str = "stock"    # stock / etf

    @property
    def limit_up(self) -> int:
        return int(self.prev * 1.1 + 0.5) // 10 * 10

    @property
    def limit_down(self) -> int:
        return int(self.prev * 0.9 + 0.5) // 10 * 10

    @property
    def at_limit_up(self) -> bool:
        # ETF 无涨跌停制度，不参与涨停判定
        return self.kind != "etf" and self.last >= self.limit_up

    @property
    def at_limit_down(self) -> bool:
        return self.kind != "etf" and self.last <= self.limit_down

    @property
    def vwap(self) -> int:
        return self.amount * 1000 // max(1, self.volume)

    def valid(self, now: datetime | None = None) -> bool:
        if not (0 < self.low <= self.last <= self.high
                and self.low <= self.opening <= self.high
                and self.prev > 0 and self.volume > 0 and self.amount > 0):
            return False
        # 个股 ±10% 制度（允许盘口瞬时越界 0.5%）；ETF 无涨跌停，给 30% 异常带宽
        band_bp = 3000 if self.kind == "etf" else LIMIT_BP + 50
        band = self.prev * band_bp // 10000
        if not (self.prev - band <= self.low <= self.high <= self.prev + band):
            return False
        if not (0 <= self.bid_size and 0 <= self.ask_size):
            return False
        if now is not None:
            age = int(now.timestamp()) - self.ts
            if age < -5 or age > 60:
                return False
        return True

    def to_dict(self) -> dict:
        return asdict(self)


def ticks(text: str) -> int:
    v = Decimal(text or "0") * 1000
    # 个股可能超过 1000 元/股（如贵州茅台），上限按 10 万元/股留足空间
    if not v.is_finite() or v != int(v) or not 0 <= v <= 100_000_000:
        raise ValueError("invalid price")
    return int(v)


def symbol(code: str) -> str:
    sh = code.startswith(("600", "601", "603", "605", "51", "58", "56", "50"))
    return ("sh" if sh else "sz") + code


def parse_tencent(code: str, row: str, kind: str | None = None, *, matched=None) -> Quote:
    kind = kind or kind_of(code)
    f = row.split("~")
    if len(f) < 40 or f[2] != code:
        raise ValueError("unexpected symbol")
    name = f[1]
    if kind == "stock":
        if not tradable(code, name):
            raise ValueError("非 ±10% 主板标的（制度排除）")
    elif code not in universe.ETF_POOL:
        raise ValueError("非 ETF 池标的")
    ts = int(datetime.strptime(f[30], "%Y%m%d%H%M%S").replace(tzinfo=CN).timestamp())
    turnover = 0
    try:
        turnover = round(Decimal(f[38] or "0") * 100)
    except (InvalidOperation, ValueError):
        pass
    q = Quote(code, ts, name, *(ticks(f[n]) for n in (3, 4, 5, 33, 34, 9, 19)),
              int(f[10] or 0) * 100, int(f[20] or 0) * 100,
              int(Decimal(f[36] or "0")) * 100, int(float(f[37] or 0) * 10000),
              turnover, kind)
    # 部分竞价快照尚无日内最高、最低，交给独立的撮合校验，不能据此放宽交易行情校验。
    if matched is not None and kind == "stock":
        matched[code] = q
    if not q.valid():
        raise ValueError("invalid quote")
    return q


def parse_snapshot(body: bytes, source: str = "腾讯", pool=None, *, matched=None) -> dict[str, Quote]:
    wanted = set(pool) if pool is not None else all_codes()
    out = {}
    if source == "腾讯":
        for _, code, data in re.findall(r'(?:v_)?(sh|sz)(\d{6})="([^"]+)"',
                                        body.decode("gb18030", "replace")):
            if code not in wanted or symbol(code) != _ + code:
                continue
            try:
                out[code] = parse_tencent(code, data, kind_of(code), matched=matched)
            except (ValueError, IndexError, OverflowError, InvalidOperation):
                continue
    return out


def snapshot(now: datetime, fetch: Fetcher = clock.download,
             codes: list[str] | None = None, workers: int = QUOTE_WORKERS, *, matched=None) -> dict[str, Quote]:
    """读取一帧全市场快照：按 QUOTE_BATCH 分批并发，单批失败不影响其余批次。"""
    avail = all_codes()
    wanted = sorted(set(codes) & avail) if codes else sorted(avail)
    if not wanted:
        return {}
    batches = [wanted[i:i + QUOTE_BATCH] for i in range(0, len(wanted), QUOTE_BATCH)]

    def one(batch: list[str]):
        prints = {} if matched is not None else None
        try:
            body = fetch("https://qt.gtimg.cn/q=" +
                         ",".join(symbol(c) for c in batch), "https://gu.qq.com/")
            return parse_snapshot(body, pool=set(batch), matched=prints), prints
        except (OSError, ValueError):
            return {}, None

    out: dict[str, Quote] = {}
    with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as ex:
        for part, prints in ex.map(one, batches):
            out.update(part)
            if prints:
                matched.update(prints)
    return out


@dataclass(frozen=True)
class Bar:
    day: str
    open: int
    close: int
    high: int
    low: int
    volume: int


_FQ_RETRY_AT = 0.0     # 单次故障仅暂时回退，下一轮刷新可自动重试前复权源
_FQ_COOLDOWN = 60.0


def daily_history(code: str, limit: int = 260, fetch: Fetcher = clock.download) -> list[Bar]:
    """日线（按日期升序）。腾讯前复权 → 腾讯不复权 → 新浪 → 东方财富，逐源降级。

    公开接口随时可能改动/限流，任一源可用即返回；体积统一为「股」，价格统一为「厘」。
    """
    global _FQ_RETRY_AT
    sym = symbol(code)
    sources: list[tuple[str, str]] = []
    if time.monotonic() >= _FQ_RETRY_AT:
        sources.append(("txfq", "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param="
                        f"{sym},day,,,{limit},qfq"))
    sources.append(("tx", "https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param="
                    f"{sym},day,,,{limit}"))
    sources.append(("sina", "https://quotes.sina.cn/cn/api/json_v2.php/"
                    f"CN_MarketDataService.getKLineData?symbol={sym}&scale=240&ma=no&datalen={min(limit, 1023)}"))
    sources.append(("em", "https://push2his.eastmoney.com/api/qt/stock/kline/get?"
                    f"secid={'1' if sym.startswith('sh') else '0'}.{code}&klt=101&fqt=1&lmt={limit}"
                    "&end=20500101&fields1=f1&fields2=f51,f52,f53,f54,f55,f56"))
    for kind, url in sources:
        try:
            obj = json.loads(fetch(url, "https://gu.qq.com/"))
            bars: list[Bar] = []
            if kind in ("txfq", "tx"):
                node = obj["data"][sym]
                rows = node.get("qfqday") or node.get("day") or []
                for item in rows:
                    try:
                        day, o, c, h, l, v = item[:6]
                        bars.append(Bar(day, ticks(o), ticks(c), ticks(h), ticks(l),
                                        int(float(v)) * 100))   # 手 → 股
                    except (ValueError, TypeError, InvalidOperation):
                        continue
            elif kind == "sina":
                for r in obj:
                    try:
                        bars.append(Bar(r["day"], ticks(r["open"]), ticks(r["close"]),
                                        ticks(r["high"]), ticks(r["low"]),
                                        int(float(r["volume"]))))  # 已是股
                    except (ValueError, TypeError, KeyError, InvalidOperation):
                        continue
            else:
                for line in (obj.get("data") or {}).get("klines") or []:
                    try:
                        day, o, c, h, l, v = line.split(",")[:6]
                        bars.append(Bar(day, ticks(o), ticks(c), ticks(h), ticks(l),
                                        int(float(v)) * 100))
                    except (ValueError, TypeError, InvalidOperation):
                        continue
            if bars:
                return bars
        except Exception:
            if kind == "txfq":
                _FQ_RETRY_AT = time.monotonic() + _FQ_COOLDOWN
            continue
    return []


def active_ranking(qs: dict[str, Quote] | None = None, limit: int = 1000) -> list[str]:
    """按成交额（兼顾振幅）排序的活跃标的，用于日线覆盖与个体候选裁剪。"""
    src = qs if qs is not None else {}
    scored = []
    for c, q in src.items():
        if q.kind != "stock":
            continue
        amp = (q.high - q.low) * 10000 // max(1, q.prev)
        scored.append((q.amount * (100 + min(amp, 1000)) // 100, c))
    scored.sort(reverse=True)
    return [c for _, c in scored[:limit]]


class QuoteCache:
    """共享一帧全市场快照，避免多个个体重复请求；内容只读，个体各自拷贝。

    个体之间串行刷新。巡检只读最近一次已完成的结果，无需等待网络 I/O。
    """

    def __init__(self, fetch: Fetcher = clock.download):
        self.fetch = fetch
        self._refresh_lock = threading.Lock()
        self.lock = threading.Lock()
        self.last: dict[str, Quote] = {}
        self._counts = None
        self._ranking_lock = threading.Lock()
        self._ranking = None
        self.ts = 0.0                 # monotonic，用于节流
        self.wall = 0.0               # time.time()，用于展示行情时间戳
        self.fails = 0
        self.rounds = 0
        self.frame_version = 0         # 只在成功换帧时 +1，个体据此判断是否需要重新决策
        self.last_cost = 0.0
        self.opening = None
        self._environment = None
        self.last_batches = 0

    def version(self) -> int:
        """当前共享帧版本号；个体用它做「帧驱动决策」，避免同一帧反复计算。"""
        with self.lock:
            return self.frame_version

    def published_frame(self):
        """一次取出快照引用、版本和发布时间。新行情发布时整体替换，不原地修改。"""
        with self.lock:
            return self.last, self.frame_version, int(self.wall)

    def ranked_stocks(self, frame: dict[str, Quote], limit: int) -> list[str]:
        """共享同一组报价的活跃排名。按传入报价校验，不能用刚切换的新帧替旧帧选股。"""
        with self._ranking_lock:
            # 每个体拿到独立字典，值为不可变 Quote。相同时只做字典比较，不重复排序。
            if self._ranking is None or self._ranking[0] != frame:
                self._ranking = (dict(frame), active_ranking(frame, len(frame)))
            return self._ranking[1][:limit]

    @staticmethod
    def _market_counts(frame):
        return (sum(q.kind == "stock" for q in frame.values()),
                sum(q.kind == "etf" for q in frame.values()))

    def environment(self, frame, now, profile):
        """实盘模拟和只读预览只认同一帧。取样失败时不再沿用上帧修正。"""
        with self.lock:
            env, failed, book = self._environment, self.fails, self.opening
        if env is None or (env.quotes is not frame and env.quotes != frame) or failed:
            env = market_weight.Frame(frame, {}, book, 0)
        return env.view(now, profile, failed=bool(failed))

    def get(self, now: datetime, codes: list[str] | None = None,
            min_age: float | None = None) -> dict[str, Quote]:
        age = quote_interval(now) if min_age is None else min_age
        t = time.monotonic()
        with self._refresh_lock:
            if t - self.ts < age:
                return dict(self.last)
            started = time.monotonic()
            matched = {} if 565 <= clock.minute(now) < 570 else None
            q = (snapshot(now, self.fetch, codes, matched=matched) if matched is not None
                 else snapshot(now, self.fetch, codes))
            seen = int(time.time())
            book, env = self.opening, None
            try:
                if matched:
                    book = opening.Book.collect(book, matched, seen)
                if q:
                    signals = market_weight.measure(q, now, len(STOCK_POOL), len(universe.ETF_POOL))
                    env = market_weight.Frame(q, signals, book, seen)
            except Exception:
                log.exception("市场或开盘快照不可用，本帧沿用原预算")
            ended = time.monotonic()
            counts = self._market_counts(q) if q else None
            with self.lock:
                self.last_cost = ended - started
                self.last_batches = (len(all_codes()) + QUOTE_BATCH - 1) // QUOTE_BATCH
                self.rounds += 1
                self.ts = ended
                previous_fails = self.fails
                self.opening = book
                if q:
                    self._environment = env
                    self.last, self.fails = q, 0
                    self._counts = (q, counts)
                    self.frame_version += 1
                    self.wall = time.time()
                else:
                    self.fails += 1
            if not q and not previous_fails:
                log.warning("empty quote frame; keeping frame_version=%d", self.frame_version)
            elif q and previous_fails:
                log.info("quotes recovered after %d empty frames; count=%d", previous_fails, len(q))
            return dict(self.last)

    def status(self) -> dict:
        with self.lock:
            frame, counts = self.last, self._counts
            status = dict(count=len(frame), batches=self.last_batches, cost=round(self.last_cost, 2),
                          rounds=self.rounds, frame_version=self.frame_version,
                          fails=self.fails, ts=int(self.wall))
        # 离线回放可直接替换 last，未经过 get 发布的报价仍按原口径计数。
        stock, etf = counts[1] if counts and counts[0] is frame else self._market_counts(frame)
        return dict(status, stock=stock, etf=etf, interval=quote_interval(clock.clock()),
                    interval_trade=QUOTE_INTERVAL, interval_pre=QUOTE_INTERVAL_PRE,
                    interval_idle=QUOTE_INTERVAL_IDLE)
