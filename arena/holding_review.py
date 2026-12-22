"""复盘页的持仓周期分析。复用已核实的逐笔余额，离开账本事务后再读分时。"""
from __future__ import annotations

import json
import sqlite3
import zlib
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from contextlib import closing
from datetime import date
from pathlib import Path

from . import clock, config, minute_archive as archive, store


_MINUTES = archive._MINUTES
_SIZE = len(_MINUTES)
_DAY_SECONDS = sum((end-start) * 60 for start, end in (config.MORNING, config.AFTERNOON))
_FOLLOW_DAYS = 10
_HORIZONS = (1, 3, 5)
# 一份详情的上限。历史持有期和盈亏分组按全部已核实轮次累计，不受分时上限影响。
_MAX_PATHS = 200
_MAX_SERIES = 48
_MAX_CLOSE = 256
_MAX_FOLLOW = 3000
_DAY_GROUPS = ("日内", "1 日", "2–3 日", "4–5 日", "6–10 日", "11 日以上")
_MIN_GROUPS = ("不足 5 分钟", "5 至不足 10 分钟", "10 至不足 20 分钟",
               "20 至不足 30 分钟", "30 分钟以上", "时刻缺失")


def _bucket(label):
    return dict(label=label, count=0, wins=0, net=0, sum_pct=0.0)


def _add(bucket, lot):
    bucket["count"] += 1
    bucket["wins"] += int(lot.net > 0)
    bucket["net"] += lot.net
    bucket["sum_pct"] += lot.net * 100 / lot.bought


def _summary(buckets):
    return [dict(label=b["label"], count=b["count"], wins=b["wins"], net=b["net"],
                 mean_pct=round(b["sum_pct"] / b["count"], 4)) for b in buckets if b["count"]]


def _timing(reason):
    if "到期" in reason or "持有期复核" in reason:
        return "持有期到期或复核"
    if reason.startswith("持仓超时"):
        return "持仓超时"
    if reason.startswith("尾盘平仓"):
        return "尾盘平仓"
    return ""


def _session_second(second):
    # 单日仅累计 09:30–11:30 和 13:00–15:00。跨日时只加实际日结日。
    return sum(max(0, min(second, end * 60) - start * 60)
               for start, end in (config.MORNING, config.AFTERNOON))


def _archive_path(ledger):
    # 离线账本不应与本机正在运行的分时库混用。
    if Path(ledger).parent.parent == config.AGENTS_DIR:
        return archive.DB
    return Path(ledger).with_name("minutes.sqlite3")


def _local(db, day, codes, minutes):
    """按日期和代码一次取完实测样本，避免每分钟取一行争用解释器。"""
    marks = ",".join("?" for _ in codes)
    sql = (f"SELECT code,m,price FROM samples WHERE day=? AND m IN ({minutes}) "
           f"AND code IN ({marks})")
    args = (day, *map(int, codes))
    try:
        raw = db.execute(f"SELECT json_group_array(json_array(code,m,price)) FROM ({sql})",
                         args).fetchone()[0]
        return json.loads(raw or "[]")
    except sqlite3.OperationalError as exc:
        if not str(exc).startswith("no such function: json"):
            raise
        return db.execute(sql, args)


def _prices(path, series, closes):
    """先查分钟归档，缺点仅按主键补本地实测值，不查日 K 或网络。"""
    result = {}
    if not (series or closes) or not path.is_file():
        return result
    by_day = defaultdict(set)
    for day, code in series | closes:
        if archive._code(code):
            by_day[day].add(code)
    try:
        with closing(store.connect(path, read_only=True)) as db:
            db.execute("PRAGMA busy_timeout=30")
            db.execute("BEGIN")
            for day, codes in by_day.items():
                number = archive._day(day)
                marks = ",".join("?" for _ in codes)
                rows = db.execute(f"SELECT code,series FROM history WHERE day=? AND code IN ({marks})",
                                  (number, *map(int, codes)))
                for code, blob in rows:
                    key = day, f"{code:06d}"
                    try:
                        result[key] = {m: p for m, p in json.loads(zlib.decompress(blob))
                                       if m in archive._VALID and archive._price(p)
                                       and (m == 900 or key in series)}
                    except (ValueError, TypeError, zlib.error):
                        continue
                full = [c for c in codes if (day, c) in series and len(result.get((day, c), {})) < _SIZE]
                last = [c for c in codes if (day, c) not in series and not result.get((day, c))]
                for selected, minutes in ((full, ",".join(map(str, _MINUTES))), (last, "900")):
                    if selected:
                        for code, m, price in _local(db, number, selected, minutes):
                            if archive._price(price):
                                result.setdefault((day, f"{code:06d}"), {}).setdefault(m, price)
    except (sqlite3.Error, OSError):
        # 分时库繁忙或尚未建立时只标示缺少价格，不影响已核实的现金流。
        pass
    return result


class HoldingReview:
    def __init__(self, days, intraday=False):
        self.days = days
        self.index = {d: i for i, d in enumerate(days)}
        self.midnight = {}
        self.intraday = intraday
        self.groups = [_bucket(x) for x in (_MIN_GROUPS if intraday else _DAY_GROUPS)]
        self.timed = {}
        self.count = self.age = self.seconds = self.measured = 0
        self.active = {}
        self.today = deque(maxlen=_MAX_PATHS)
        self.sales = deque(maxlen=_MAX_FOLLOW)
        self.today_count = self.sale_count = self.ambiguous = 0

    def record(self, fill, lot):
        """每次成交后传入实际剩余股数和分摊后的剩余成本，不读取任何数据库。"""
        code, day, ts = fill["code"], fill["day"], fill["ts"]
        i = self.index[day]
        if i not in self.midnight:
            self.midnight[i] = clock.day_bounds(date.fromisoformat(day))[0]
        second = ts - self.midnight[i] if isinstance(ts, int) else -1
        if not 0 <= second < 86400:
            second = None
        path = self.active.setdefault(code, [])
        path.append((i, second, lot.qty, lot.basis))
        if lot.qty:
            return
        self.active.pop(code)
        start, opened = path[0][:2]
        age = i - start
        duration = None
        if opened is not None and second is not None and (start, opened) <= (i, second):
            duration = age * _DAY_SECONDS + _session_second(second) - _session_second(opened)
            self.seconds += duration
            self.measured += 1
        self.count += 1
        self.age += age
        if self.intraday:
            group = bisect_right((300, 600, 1200, 1800), duration) if duration is not None else -1
        else:
            group = bisect_right((1, 2, 4, 6, 11), age)
        _add(self.groups[group], lot)
        reason = fill["reason"] or ""
        category = _timing(reason)
        if category:
            if category not in self.timed:
                self.timed[category] = _bucket(category)
            _add(self.timed[category], lot)
        elif reason == "打板纪律：次日择机出清":
            self.ambiguous += 1
        if day == self.days[-1]:
            self.today_count += 1
            self.today.append((code, lot.name, path, lot.net, duration))
        if i >= len(self.days) - _FOLLOW_DAYS:
            self.sale_count += 1
            self.sales.append((code, i, fill["price"], bool(category)))

    def _follow(self, prices, timed):
        rows = []
        for offset in _HORIZONS:
            values = []
            pending = missing = 0
            for code, sold, price, is_timed in self.sales:
                if timed and not is_timed:
                    continue
                if sold + offset >= len(self.days):
                    pending += 1
                    continue
                close = prices.get((self.days[sold + offset], code), {}).get(900)
                if close and archive._price(price):
                    values.append((close - price) * 100 / price)
                else:
                    missing += 1
            rows.append(dict(offset=offset, count=len(values), pending=pending, missing=missing,
                             up=sum(v > 0 for v in values),
                             mean_pct=round(sum(values) / len(values), 4) if values else None))
        return rows

    def _path(self, code, name, path, net, duration, prices):
        # 按变动后的剩余仓位算浮盈亏。整分钟内不能确认样本与买卖先后，跳过成交分钟。
        high = low = seen = expected = 0
        valid = all(event[1] is not None for event in path)
        for j, (start, sec, qty, basis) in enumerate(path):
            if not valid or not qty:
                break
            left = start * _SIZE + bisect_right(_MINUTES, sec // 60)
            right = len(self.days) * _SIZE
            if j + 1 < len(path):
                end, until = path[j + 1][:2]
                right = end * _SIZE + bisect_left(_MINUTES, until // 60)
            expected += max(0, right - left)
            for i in range(max(start, len(self.days)-_MAX_SERIES), (right-1)//_SIZE + 1):
                points = prices.get((self.days[i], code))
                if not points:
                    continue
                for m in _MINUTES[max(0, left-i*_SIZE):right-i*_SIZE]:
                    price = points.get(m)
                    if not price:
                        continue
                    pnl = price * qty // 10 - basis
                    high, low = max(high, pnl), min(low, pnl)
                    seen += 1
        return dict(code=code, name=name, entry=self.days[path[0][0]],
                    start_minute=path[0][1]//60 if path[0][1] is not None else None,
                    end_minute=path[-1][1]//60 if net is not None and path[-1][1] is not None else None,
                    days=len(self.days)-1-path[0][0], net=net, points=seen,
                    expected=expected if valid else None, high=high if seen else None,
                    low=low if seen else None,
                    minutes=round(duration/60, 2) if duration is not None else None)

    def finish(self, ledger, positions):
        """仅从复盘详情调用，此时个体的只读事务必须已释放。"""
        opened = [(code, positions[code].name, path, None, None) for code, path in self.active.items()]
        closed = list(reversed(self.today))
        paths = opened + closed
        series = set()
        limited = any(path[0][0] < len(self.days)-_MAX_SERIES for _, _, path, _, _ in paths)
        # 先保证每个标的最近一天，再向前取样。高频同代码多轮共享同一天的分钟点。
        for day in reversed(self.days[-_MAX_SERIES:]):
            for code, _, path, _, _ in paths:
                if self.index[day] >= path[0][0]:
                    if len(series) >= _MAX_SERIES and (day, code) not in series:
                        limited = True
                        break
                    series.add((day, code))
            if limited and len(series) >= _MAX_SERIES:
                break
        closes = set()
        for code, sold, _, _ in reversed(self.sales):
            for offset in _HORIZONS:
                if sold + offset >= len(self.days):
                    continue
                key = self.days[sold + offset], code
                if key not in series and key not in closes:
                    if len(closes) >= _MAX_CLOSE:
                        limited = True
                    else:
                        closes.add(key)
        prices = _prices(_archive_path(ledger), series, closes)
        groups = _summary(self.groups)
        ranked = sorted((g for g in groups if g["label"] != "时刻缺失"),
                        key=lambda g: g["mean_pct"], reverse=True)
        best = ranked[0] if len(ranked) > 1 and ranked[0]["mean_pct"] > ranked[1]["mean_pct"] else None
        return dict(count=self.count, intraday=self.intraday, measured=self.measured,
                    avg_days=round(self.age / self.count, 2) if self.count else None,
                    avg_minutes=round(self.seconds / self.measured / 60, 2) if self.measured else None,
                    groups=groups, best=best, timed=_summary(self.timed.values()), ambiguous=self.ambiguous,
                    open=[self._path(*item, prices) for item in opened],
                    closed=[self._path(*item, prices) for item in closed],
                    today_count=self.today_count, follow_days=min(len(self.days), _FOLLOW_DAYS),
                    follow_count=len(self.sales), follow_total=self.sale_count,
                    after=self._follow(prices, False), after_timed=self._follow(prices, True),
                    limited=limited)
