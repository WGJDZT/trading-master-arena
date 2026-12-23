"""从个体的账本快照只读统计竞赛表现和新仓分配所用的完整平仓样本。"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, replace
from datetime import date, timedelta

from .config import INITIAL_CENTS
from . import sizing


def _payoff_days(first: str, last: str, calendar: dict) -> int:
    """不计开仓日，计入实际清仓日。无休市记录的日期按周一至周五估算。"""
    from .replays import is_workday

    try:
        start, end = date.fromisoformat(first), date.fromisoformat(last)
    except (ValueError, TypeError):
        return 0
    if end < start:
        return 0
    days = 1
    for offset in range(1, (end - start).days):
        day = start + timedelta(days=offset)
        if day not in calendar:
            calendar[day] = is_workday(day)
        days += calendar[day]
    return days


@dataclass
class _Holding:
    entry: int
    qty: int = 0
    basis: int = 0          # 未卖部分的买入金额及费用，精确到分
    bought: int = 0
    sold: int = 0
    volume: int = 0
    realized: int = 0
    entry_band: str = ""
    invested: int = 0       # 贪心模拟专用，整轮累计买入金额及买入费用（分）
    entry_day: str = ""


class _Executions:
    """按成交 ID 从空仓到清仓算一笔完整交易。加仓和分批卖出不重复计胜负。"""

    def __init__(self, db, limit: int | None = 60, *, previous: _Executions | None = None,
                 trip_limit: int | None = 20, track_payoffs: bool = False):
        # 流水只追加。复制上一份状态后再重放新增记录，不修改并发读取中的旧快照。
        self.fills = deque(previous.fills if previous else (), maxlen=limit)
        self.trips = deque(previous.trips if previous else (), maxlen=trip_limit)
        self.samples = deque(previous.samples if previous else (), maxlen=sizing.WINDOW)
        # 同一增量快照沿用初次读取时的统计口径。普通个体无需维护收益率窗口。
        if previous is not None:
            track_payoffs = previous.payoffs is not None
        self.payoffs = (deque(previous.payoffs if previous else (), maxlen=sizing.WINDOW)
                        if track_payoffs else None)
        calendar = {} if track_payoffs else None
        self.wins = previous.wins.copy() if previous else Counter()
        self.losses = previous.losses.copy() if previous else Counter()
        self.counts = previous.counts.copy() if previous else Counter()
        self.fees = previous.fees.copy() if previous else Counter()
        # 每个平仓日只保留最后五条，复盘不重复扫描全量高频流水。
        self.latest = previous.latest.copy() if previous else {}
        self.last_id = previous.last_id if previous else 0
        self.positions = {c: replace(p) for c, p in previous.positions.items()} if previous else {}
        positions = self.positions
        rows = (db.execute("SELECT * FROM fills WHERE id > ? ORDER BY id", (self.last_id,))
                if previous else db.execute("SELECT * FROM fills ORDER BY id"))
        for row in rows:
            f = dict(row)
            self.last_id = f["id"]
            self.fills.appendleft(f)
            self.counts[f["day"]] += 1
            self.fees[f["day"]] += sum(f[k] or 0 for k in ("fee", "stamp", "impact"))
            # 旧版每股成本截断至厘，部分买入费用会丢失。按实际双边现金流重算。
            f["pnl_raw"], f["pnl"] = f["pnl"], None
            code, qty = f["code"], f["qty"]
            if (f["side"] not in ("买入", "卖出") or not code or not qty or qty < 0
                    or any(f[k] is None for k in ("amount", "fee", "stamp", "impact"))):
                positions.pop(code, None)
                continue
            fees = f["fee"] + f["stamp"] + f["impact"]
            if f["side"] == "买入":
                p = positions.setdefault(code, _Holding(f["ts"]))
                if not p.qty:
                    if self.payoffs is not None:
                        p.entry_day = f["day"]
                    # 仅新开仓附带强度。做 T 回补不能替换最初的入场特征。
                    score = (f.get("reason") or "").rpartition(" · 开仓强度 ")[2].partition("/100")[0]
                    if score.isdecimal() and len(score) <= 3 and int(score) <= 100:
                        p.entry_band = sizing.band(int(score))
                p.qty += qty
                p.volume += qty
                p.basis += f["amount"] + fees
                p.bought += f["amount"]
                if self.payoffs is not None:
                    p.invested += f["amount"] + fees
                continue
            p = positions.get(code)
            if not p or qty > p.qty:
                # 无法核实的旧流水只保留原值备查，不推测配对和胜负。
                positions.pop(code, None)
                continue
            basis = p.basis * qty // p.qty
            f["pnl"] = f["amount"] - fees - basis
            p.realized += f["pnl"]
            p.sold += f["amount"]
            p.qty -= qty
            p.basis -= basis
            if p.qty == 0:
                positions.pop(code)
                (self.wins if p.realized > 0 else self.losses)[f["day"]] += 1
                self.samples.append((code, p.realized > 0, p.entry_band))
                if self.payoffs is not None:
                    # 净盈亏已扣除双边费用。投入或日期无效时只占窗口位置，不补造回报。
                    days = _payoff_days(p.entry_day, f["day"], calendar)
                    self.payoffs.append((code, p.entry_band, p.realized * 10000 / p.invested, days)
                                        if days and p.invested > 0 and p.bought > 0 else None)
                trip = dict(
                    id=f["id"], code=code, name=f["name"], entry=p.entry, exit=f["ts"],
                    qty=p.volume, buy=round(p.bought * 10 / p.volume),
                    sell=round(p.sold * 10 / p.volume), pnl=p.realized, reason=f["reason"])
                self.trips.appendleft(trip)
                self.latest[f["day"]] = (trip, *self.latest.get(f["day"], ())[:4])

    def sizing_history(self) -> dict:
        """个体最近 50 次完整平仓内分标的统计。持平计入样本，不计胜。"""
        result = sizing.summarize(self.samples)
        if self.payoffs is not None:
            result["payoffs"] = tuple(row for row in self.payoffs if row is not None)
        return result


def history(db, *, cache=None, seq=None):
    """同一事务内复用完整成交统计，交易线程和只读看板分别持有自己的 Reader。"""
    return cache._executions_for(db, seq) if cache is not None else _Executions(db, 0)


def performance(rows, trades, *, days=0, through=None):
    """累计权益包含浮盈亏，胜负仅看完整清仓。历史复盘严格截到复盘日。"""
    selected = rows if not through else [r for r in rows if r["day"] <= through]
    start = max(0, len(selected) - days) if days > 0 else 0
    base = selected[start - 1]["equity"] if start else INITIAL_CENTS
    period = selected[start:]
    end = period[-1]["equity"] if period else base
    previous = period[-2]["equity"] if len(period) > 1 else base
    since = period[0]["day"] if days > 0 and period else None

    def count(counter):
        return sum(n for day, n in counter.items()
                   if (not since or day >= since) and (not through or day <= through))

    wins, losses = count(trades.wins), count(trades.losses)
    n = wins + losses
    return dict(trades=n, wins=wins, losses=losses,
                win_rate=round(100 * wins / n, 1) if n else 0.0,
                pnl=end - base, day_pnl=end - previous,
                max_dd_bp=max((r["max_dd_bp"] or 0 for r in period), default=0),
                days=len(period))


def review_summary(perf):
    win = f"胜率 {perf['win_rate']}%" if perf["trades"] else "暂无完整平仓"
    return (f"当日 {perf['day_pnl']/100:+,.2f} 元，累计 {perf['pnl']/100:+,.2f} 元，"
            f"已平仓 {perf['trades']} 笔，{win}")


def review_report(header, perf, tuning, trades, day):
    label = f"胜率 {perf['win_rate']}%" if perf["trades"] else "暂无完整平仓"
    lines = [*header,
             f"- 当日盈亏 {perf['day_pnl']/100:+,.2f} 元 · 累计盈亏 {perf['pnl']/100:+,.2f} 元",
             f"- 累计完整平仓 {perf['trades']} 笔，胜 {perf['wins']} 笔，"
             f"未盈利 {perf['losses']} 笔，{label}",
             f"- 最大回撤 {perf['max_dd_bp']}bp",
             f"- 调参记录　{tuning or '参数维持'}",
             "", "## 最近完整平仓（含双边费用）"]
    count = 0
    for closed in sorted((d for d in trades.latest if d <= day), reverse=True):
        for t in trades.latest[closed]:
            lines.append(f"- {closed} {t['code']} 买 {t['buy']/1000:.3f} 卖 {t['sell']/1000:.3f} · "
                         f"{t['pnl']/100:+,.2f} 元 · {t['reason']}")
            count += 1
            if count == 5:
                return "\n".join(lines)
    if not count:
        lines.append("- 暂无完整配对交易")
    return "\n".join(lines)


def reviews_as_of(notes, rows, trades, *, drawdowns=None):
    """从原笔记保留当时的策略信息和调参结果，按各自的收盘时点只读重算。"""
    available = {r["day"] for r in rows}
    result = []
    for raw in notes:
        item = dict(raw)
        day = item["day"]
        if day in available:
            perf = performance(rows, trades, through=day)
            if drawdowns and day in drawdowns:
                perf["max_dd_bp"] = drawdowns[day]
            header = [line for line in (item.get("report") or "").splitlines()
                      if line.startswith(("# ", "- 策略", "- 制度", "- 本轮行情视野"))]
            tuning = item.get("tuning") or "参数维持"
            if item.get("win_rate") != perf["win_rate"] and "胜率" in tuning:
                # 旧版会把旧胜率写进调参说明。保留实际采取的动作，不能把新胜率
                # 当作当时已知的值，也不能重新触发 tune()。
                item["tuning_raw"] = tuning
                action = tuning.partition("→")[2] or tuning.partition("，")[2]
                tuning = ("原调参记录 · " + action.strip() if action else
                          "当日调参依据见原记录")
            # 已有的只读统计即可区分当天的成交次数、完整平仓轮数和累计胜率。
            item.update(**perf, tuning=tuning, summary=review_summary(perf),
                        day_fills=trades.counts[day], day_cost=trades.fees[day],
                        day_wins=trades.wins[day], day_closed=trades.wins[day]+trades.losses[day],
                        report=review_report(header, perf, tuning, trades, day))
        result.append(item)
    return result


def recent_fills(db, limit=40):
    return list(_Executions(db, limit).fills)


def all_fills(db):
    return list(reversed(_Executions(db, None).fills))


def _mark(peak, dd, value):
    peak = max(peak, value)
    return peak, max(dd, (peak - value) * 10000 // peak)


def _past_drawdowns(db, closed):
    """仅对有交易日记录的历史分钟曲线重放；保留更高频采样时已记录的回撤。"""
    peak, dd = INITIAL_CENTS, 0
    by_day = {}
    if closed:
        points = iter(db.execute(
            "SELECT day,equity FROM curve WHERE day IN "
            "(SELECT day FROM days WHERE day<=? AND equity IS NOT NULL) "
            "AND m BETWEEN 570 AND 900 ORDER BY day,m",
            (closed[-1]["day"],)))
        point = next(points, None)
        for row in closed:
            day = row["day"]
            while point and point[0] <= day:
                if point[0] == day and point[1] is not None:
                    peak, dd = _mark(peak, dd, point[1])
                point = next(points, None)
            peak, dd = _mark(peak, max(dd, row["max_dd_bp"] or 0), row["equity"])
            by_day[day] = dd
    return peak, dd, by_day


class Reader:
    """每个个体一份缓存。仅存普通值，不跨线程保存连接或游标。"""

    def __init__(self, *, track_payoffs: bool = False):
        self._track_payoffs = track_payoffs
        self._executions = None
        self._past = (None, None)

    def _executions_for(self, db, seq: int | None) -> _Executions:
        # 交易写入和 account.seq 递增在同一事务中提交。序号回退或未知时从头读取。
        trades = self._executions
        if trades is not None and seq == trades.last_id:
            return trades
        if seq is None or (trades is not None and seq < trades.last_id):
            trades = None
        trades = _Executions(db, previous=trades, track_payoffs=self._track_payoffs)
        self._executions = trades
        return trades

    def read(self, db, acct, equity, today, curve, *, records=False, overview=False, reviews=None):
        trades = self._executions_for(db, acct.seq if acct is not None else None)
        days = [dict(r) for r in db.execute(
            "SELECT * FROM days WHERE day<=? AND equity IS NOT NULL ORDER BY day", (today,))]
        last = days[-1] if days else {}
        original_day, original_pnl = last.get("day", ""), last.get("pnl", 0)
        closed = days[:-1] if original_day == today else days
        key = tuple((r["day"], r["equity"], r["max_dd_bp"]) for r in closed)
        cached_key, past = self._past
        if cached_key != key:
            past = _past_drawdowns(db, closed)
            self._past = (key, past)
        peak, dd, past_dd = past
        if original_day == today:
            dd = max(dd, last["max_dd_bp"] or 0)
            for minute, value in curve:
                if 570 <= minute <= 900 and value is not None:
                    peak, dd = _mark(peak, dd, value)
        # 笔记按结算日的曲线和收盘权益复算，当前盯市不能带回历史。
        # 复用前日回撤缓存，避免每次看板轮询重读分钟库。
        if reviews:
            settled_dd = past_dd
            if original_day == today:
                settled_dd = {**past_dd, today: _mark(peak, dd, last["equity"])[1]}
            corrected = reviews_as_of(reviews, days, trades, drawdowns=settled_dd)
        else:
            corrected = []
        if acct:
            peak, dd = _mark(max(peak, acct.peak), max(dd, acct.max_drawdown_bp), equity)

        # 历史 days.base 曾在盘中重启后漂移。以相邻收盘权益差复算，
        # 当前月和累计使用本轮盯市权益，避免取到上一分钟的数据库快照。
        months = {}
        previous = INITIAL_CENTS
        for row in days:
            day = row["day"]
            month = day[:7]
            value = equity if day == today and acct else row["equity"]
            pnl = value - previous
            months[month] = months.get(month, 0) + pnl
            if records:
                row.update(base_raw=row["base"], pnl_raw=row["pnl"], equity_raw=row["equity"],
                           base=previous, equity=value, pnl=pnl, win=trades.wins[day],
                           loss=trades.losses[day], max_dd_bp=past_dd.get(day, dd))
                row.update(trades=trades.counts[day], cost=trades.fees[day])
            previous = value
        if acct and original_day != today:
            month = today[:7]
            months[month] = months.get(month, 0) + equity - previous
        base = acct.base if acct else 0
        # 进程刚启动或换日尚未落盘时，不能沿用上一交易日的日初基数。
        if acct and (acct.day == today or closed):
            base = closed[-1]["equity"] if closed else INITIAL_CENTS
        wins, losses = sum(trades.wins.values()), sum(trades.losses.values())
        n = wins + losses
        perf = dict(trades=n, wins=wins, losses=losses, win_rate=round(100 * wins / n, 1) if n else 0.0,
                    pnl=equity - INITIAL_CENTS if acct else 0, max_dd_bp=dd, days=len(days))
        result = dict(performance=perf, sizing_history=trades.sizing_history(),
                      months=months, base=base, day_pnl=equity - base,
                      day_pnl_settled=original_pnl, day_settled=original_day)
        if reviews is not None:
            result["reviews"] = corrected
        if records:
            result.update(fills=[f.copy() for f in trades.fills], round_trips=[t.copy() for t in trades.trips],
                          days=list(reversed(days[-30:])))
        if overview:
            result["_recent_fills"] = [f.copy() for f in list(trades.fills)[:40]]
        return result


def sizing_history(db, *, cache: Reader | None = None, seq: int | None = None) -> dict:
    """只读取得新仓样本。交易端传入该个体专用的 Reader 和当前账户成交序号。"""
    if cache is None:
        return _Executions(db, limit=0).sizing_history()
    return cache._executions_for(db, seq).sizing_history()
