"""按复盘日重放成交。仅读历史账本，金额为分，价格为厘。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from . import clock, holding_review, reporting
from .config import INITIAL_CENTS


class _Incomplete(Exception):
    """历史凭据不足时仍可展示独立的日结和曲线。"""


def _stats(**fields):
    return dict(count=0, wins=0, net=0, gross=0, fee=0, stamp=0, impact=0, **fields)


def _record(stats, lot):
    stats["count"] += 1
    stats["wins"] += int(lot.net > 0)
    stats["net"] += lot.net
    stats["gross"] += lot.sold - lot.bought
    stats["fee"] += lot.fee
    stats["stamp"] += lot.stamp
    stats["impact"] += lot.impact


@dataclass
class _Round:
    day: str
    name: str
    qty: int = 0
    basis: int = 0        # 尚未卖出部分分摊到的买入金额及费用
    volume: int = 0
    bought: int = 0
    sold: int = 0
    fee: int = 0
    stamp: int = 0
    impact: int = 0

    @property
    def net(self):
        return self.sold - self.bought - self.fee - self.stamp - self.impact


class _Book:
    """只留未清仓轮次及生成历史笔记所需的胜负与最近成交。"""

    def __init__(self, days, intraday):
        self.cash = INITIAL_CENTS
        self.positions = {}
        self.wins, self.losses = Counter(), Counter()
        self.counts, self.fees = Counter(), Counter()
        self.latest = {}
        self.holding = holding_review.HoldingReview(days, intraday)

    def floating(self, equity):
        mark = equity - self.cash
        if mark < 0 or (mark > 0) != bool(self.positions):
            raise _Incomplete("日结权益与按流水重算的持仓、现金不符")
        return mark - sum(p.basis for p in self.positions.values())

    def apply(self, f):
        """返回本次实现盈亏与本次完整清仓的轮次，两者可能属于不同区间。"""
        code, day, qty, amount = f["code"], f["day"], f["qty"], f["amount"]
        if (not code or f["side"] not in ("买入", "卖出")
                or any(not isinstance(f[k], int) or f[k] < 0
                       for k in ("qty", "amount", "fee", "stamp", "impact", "cash"))
                or not qty or not amount):
            raise _Incomplete("成交流水缺少数量、金额、费用或现金记录")
        buy = f["side"] == "买入"
        fees = f["fee"] + f["stamp"] + f["impact"]
        self.counts[day] += 1
        self.fees[day] += fees
        self.cash += (-amount if buy else amount) - fees
        if self.cash != f["cash"]:
            raise _Incomplete("逐笔现金余额与成交金额、费用不符")
        if buy and code not in self.positions:
            self.positions[code] = _Round(day, f["name"] or code)
        p = self.positions.get(code)
        if not p or (not buy and p.qty < qty):
            raise _Incomplete("卖出数量无法与历史买入配对")
        p.fee += f["fee"]
        p.stamp += f["stamp"]
        p.impact += f["impact"]
        if buy:
            p.qty += qty
            p.basis += amount + fees
            p.volume += qty
            p.bought += amount
            self.holding.record(f, p)
            return 0, None
        # 和 reporting 的分摊口径一致，尾差留在剩余仓位，清仓时整分结清。
        basis = p.basis * qty // p.qty
        p.qty -= qty
        p.basis -= basis
        p.sold += amount
        realized = amount - fees - basis
        self.holding.record(f, p)
        if p.qty:
            return realized, None
        self.positions.pop(code)
        (self.wins if p.net > 0 else self.losses)[day] += 1
        trip = dict(code=code, buy=round(p.bought * 10 / p.volume),
                    sell=round(p.sold * 10 / p.volume), pnl=p.net, reason=f["reason"] or "")
        self.latest[day] = (trip, *self.latest.get(day, ())[:4])
        return realized, p


def _exit_reason(reason):
    # 高频退出附带每次不同的秒数或基点，保留实际触发条件作为组名。
    for prefix in ("止损/跌破均价", "持仓超时", "尾盘平仓", "日内T止盈"):
        if reason.startswith(prefix):
            return prefix
    return reason or "未记录原因"


def _replay(db, rows, prev, end, intraday=False):
    day = rows[-1]["day"]
    book = _Book([r["day"] for r in rows], intraday)
    today = []
    last = ""
    settled = {r["day"] for r in rows}
    # 不调用实时巡检的 Reader；它可能已看到复盘日之后的成交。
    stream = db.execute("""SELECT id,day,ts,code,name,side,qty,price,amount,fee,stamp,impact,cash,reason
                           FROM fills WHERE day<=? OR day IS NULL ORDER BY id""", (day,))
    for seq, f in enumerate(stream, 1):
        if f["day"] not in settled or f["day"] < last or f["id"] != seq:
            raise _Incomplete("成交序号不连续或缺少对应交易日的结算")
        last = f["day"]
        if last == day:
            today.append(f)
        else:
            book.apply(f)
    prior = book.floating(prev)
    opening = bool(book.positions)
    closed, rep, symbols, reasons = _stats(), _stats(), {}, {}
    buy = sell = single_day = realized = 0
    fee = stamp = impact = 0
    reason = ""
    rotation = opening
    for f in today:
        code = f["code"]
        existing = book.positions.get(code)
        if f["side"] == "买入":
            buy += 1
            if existing and existing.day != day:
                rotation = False  # 给隔夜仓加仓，无法单独归为新仓
        else:
            sell += 1
            reason = f["reason"] or ""
            if existing and existing.day == day:
                rotation = False
        profit, lot = book.apply(f)
        fee += f["fee"]
        stamp += f["stamp"]
        impact += f["impact"]
        realized += profit
        if lot is None:
            continue
        _record(closed, lot)
        if lot.day == day:
            single_day += 1
            if code in symbols:
                _record(rep, lot)
        if code not in symbols:
            symbols[code] = _stats(code=code, name=f["name"] or lot.name)
        _record(symbols[code], lot)
        group = _exit_reason(reason)
        if group not in reasons:
            reasons[group] = _stats(reason=group)
        _record(reasons[group], lot)
    # 旧版盘中重启可能把笔数和成本重置为零，只用它们发现流水短缺。
    if any((r["trades"] or 0) > book.counts[r["day"]] or
           (r["cost"] or 0) > book.fees[r["day"]] for r in rows):
        raise _Incomplete("实际可读成交笔数或费用少于日结记录")
    unreal = book.floating(end)
    if realized + unreal - prior != end - prev:
        raise _Incomplete("实现盈亏与浮盈亏变化未能对齐日结权益")
    if not today:
        kind = "quiet"
    elif not opening and not book.positions:
        kind = "flat"
    elif rotation and book.positions and all(p.day == day for p in book.positions.values()):
        kind = "rotation"
    else:
        kind = "mixed"
    return book, dict(
        cash=book.cash, mark=end - book.cash, positions=len(book.positions),
        held=[p.name for p in book.positions.values()], realized=realized,
        change=unreal - prior, prior=prior, unreal=unreal, buy=buy, sell=sell,
        fee=fee, stamp=stamp, impact=impact, cost=fee + stamp + impact,
        closed=closed, rep=rep, symbols=sorted(symbols.values(), key=lambda s: s["net"]),
        reason_groups=sorted(reasons.values(), key=lambda s: s["net"]),
        reason=reason if sell == 1 else "", single_day=single_day, attribution=kind)


def _heartbeats(db, when):
    first, end = clock.day_bounds(when)
    rows = db.execute("""SELECT action,thought FROM heartbeat
                         WHERE ts>=? AND ts<? AND day=?
                         AND (minute BETWEEN 570 AND 689 OR minute BETWEEN 780 AND 899)
                         ORDER BY ts,id""", (first, end, when.isoformat()))
    count = budget = waiting = observing = 0
    messages = Counter()
    last = ""
    for action, thought in rows:
        count += 1
        observing += action == "观望"
        if thought:
            waiting += "无多头信号" in thought
            if "不足一手" in thought:
                budget += 1
                last = thought
            else:
                messages[thought] += 1
    evidence = ([last] if last else []) + [s for s, _ in messages.most_common(3)]
    return dict(count=count, budget=budget, waiting=waiting, observing=observing, messages=evidence)


def _drawdown(prev, curve):
    if not curve or not prev:
        return None
    peak, dd = prev, 0
    for _, value in curve:
        peak = max(peak, value)
        dd = max(dd, (peak - value) / peak)
    return round(dd * 100, 2)


def read(master, agent_id, day):
    """按日返回一份同一只读事务内取得的完整复盘。未复盘的日期不做推算。"""
    if not isinstance(agent_id, str) or not agent_id.strip() or not isinstance(day, str):
        raise ValueError("需要个体和复盘日")
    when = date.fromisoformat(day)
    if when.isoformat() != day:
        raise ValueError("复盘日格式应为 YYYY-MM-DD")
    agent = next((a for a in master.agents if a.spec.id == agent_id), None)
    if not agent:
        raise KeyError(agent_id)
    with agent.report_pool.transaction(agent.db_path) as db:
        note = db.execute("SELECT * FROM reviews WHERE agent_id=? AND day=?",
                          (agent_id, day)).fetchone()
        if note is None:
            raise KeyError(day)
        # 已复盘但缺日结时保留日期空位，不能跨过它拿更早的权益充当昨收。
        rows = list(db.execute("""
            SELECT day,equity,trades,cost,max_dd_bp FROM days WHERE day<=?
            UNION ALL
            SELECT r.day,NULL,NULL,NULL,NULL FROM reviews r
            WHERE r.agent_id=? AND r.day<=? AND NOT EXISTS(SELECT 1 FROM days d WHERE d.day=r.day)
            ORDER BY day""", (day, agent_id, day)))
        previous = rows[-2] if len(rows) > 1 else None
        prev = previous["equity"] if previous else INITIAL_CENTS
        end = rows[-1]["equity"]
        curve = [list(r) for r in db.execute(
            "SELECT m,equity FROM curve WHERE day=? AND m BETWEEN 540 AND 900 "
            "AND equity IS NOT NULL ORDER BY m", (day,))]
        result = dict(id=agent_id, name=agent.spec.name, day=day,
                      prev_day=previous["day"] if previous else None, prev=prev, end=end,
                      pnl=end-prev if end is not None and prev is not None else None,
                      acc=end-INITIAL_CENTS if end is not None else None,
                      curve=curve, dd=_drawdown(prev, curve), heartbeats=_heartbeats(db, when))
        try:
            if end is None or any(r["equity"] is None for r in rows):
                raise _Incomplete("缺少复盘日或历史日结权益")
            book, details = _replay(db, rows, prev, end, intraday=agent_id == "hft")
        except _Incomplete as error:
            blank = dict.fromkeys(_stats())
            result.update(verified=False, warnings=[str(error)], attribution="unknown",
                          cash=None, mark=None, positions=None, held=[], realized=None,
                          change=None, prior=None, unreal=None, cost=None, fee=None, stamp=None,
                          impact=None, buy=None, sell=None, closed=blank, rep=blank.copy(),
                          symbols=[], reason_groups=[], wn=None, n=None, rule="", reason="",
                          single_day=None, report=f"{error}，无法核实历史持仓、成本和完整平仓。")
            return result
        corrected, = reporting.reviews_as_of(
            [note], rows, book, drawdowns=reporting._past_drawdowns(db, rows)[2])
        result.update(details, verified=True, warnings=[], wn=corrected["wins"],
                      n=corrected["trades"], rule=corrected["tuning"], report=corrected["report"])
    # 分时行情在账本事务结束后按需批量查询，缺价不会影响已经核实的交易结果。
    result["holding"] = book.holding.finish(agent.db_path, book.positions)
    return result
