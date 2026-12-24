"""桌面盯盘的逐仓提示。只读当前快照，不运行交易策略或提交指令。"""
from __future__ import annotations

from math import isfinite

from . import clock
from .config import AFTERNOON, LOT, MORNING
from .strategies.base import Context
from .strategies.etf_hft import FLATTEN, horizon_seconds
from .strategies.low_dig import LowDig
from .strategies.quant_holding import DailyReview, WINDOWS
from .strategies.stock_horizon import prior_closes, short_exit, swing_exit

_SHORT = dict(dragon_board="dragon", full_board="dragon", tail_overnight="tail", momentum_break="break",
              gap_momentum="gap", limit_down_bounce="reverse")


def _at(ctx, minute):
    return int(ctx.now.replace(hour=minute // 60, minute=minute % 60,
                               second=0, microsecond=0).timestamp())


def _etf(ctx, pos, q):
    """当前一帧的动态上限，每次刷新重新计算。午休内不触发超时。"""
    p, cost, now = ctx.params, pos.cost, int(ctx.now.timestamp())
    gain = (q.bid - cost) * 10000 // cost
    if ctx.m >= FLATTEN:
        return "尾盘平仓", 0
    if gain >= p["profit_bp"]:
        return "买一达到止盈线", 0
    if gain <= -p["stop_bp"] or q.last < q.vwap * (10000-p["stop_bp"]) // 10000:
        return "止损或跌破均价线", 0
    cap = _at(ctx, FLATTEN)
    deadline = cap
    if 0 < pos.buy_ts <= now:
        last = (q.last - cost) * 10000 // cost
        peak = (max(pos.peak, q.last) - cost) * 10000 // cost
        limit = horizon_seconds(p["hold_seconds"], p["profit_bp"], gain, last, peak)
        left = limit - clock.holding_seconds(pos.buy_ts, now)
        if left <= 0:
            return "达到动态持仓时限", 0
        deadline = now + left
        lunch, reopen = _at(ctx, MORNING[1]), _at(ctx, AFTERNOON[0])
        if now < lunch <= deadline:
            deadline += reopen - lunch
    # gain 按整数基点向下取整。逆推触发的最小止盈价和最大止损价。
    target = (cost * (10000 + p["profit_bp"]) + 9999) // 10000
    stop = (cost * (10001 - p["stop_bp"]) - 1) // 10000
    label = "尾盘平仓" if deadline >= cap else "动态时限复核"
    return f"{label} · 买一≥{target/1000:.3f} 或≤{stop/1000:.3f} 可提前", min(deadline, cap)


def _review_time(kind, ctx, age):
    """短线在这些时点会重新检查强弱。只有到期退出才显示为到期。"""
    if kind == "dragon":
        if age == max(1, ctx.params["max_hold_days"]) and ctx.m < 590:
            return "封板复核", _at(ctx, 590)
        return "跟踪封板和回落", 0
    if kind == "tail":
        if ctx.m < 585:
            return "获利复核", _at(ctx, 585)
        if age >= max(1, ctx.params["max_hold_days"]):
            if ctx.m < 680:
                return "强度复核", _at(ctx, 680)
            if ctx.m < 895:
                return "到期退出", _at(ctx, 895)
    else:
        minute = 685 if kind == "reverse" else 680
        if ctx.m < minute:
            return ("到期退出" if age >= (5 if kind == "break" else 3) else "强度复核",
                    _at(ctx, minute))
    return "强势续持", 0


def projection(strategy_key: str, ctx: Context, *, trend=None, low_other="",
               daily: DailyReview | None = None) -> dict | None:
    """调用方确认交易日。at 为复核时间戳，0 表示无固定时间，100 分仅表示当前触发。

    当前盘口价和条件价分别显示。趋势策略只读当日的待回补记录和可卖数量。
    daily 可传本次展示专用的截面缓存，不能引用交易线程的缓存。
    """
    pos = ctx.position()
    if not pos or (ctx.view and pos.code != ctx.view) or pos.cost <= 0 or pos.qty <= 0:
        return None
    q = ctx.fresh(pos.code)
    etf = strategy_key == "etf_hft"
    if not q or q.kind != ("etf" if etf else "stock"):
        return None
    p, cost, now = ctx.params, pos.cost, int(ctx.now.timestamp())

    def observe(reason, at=0):
        return dict(code=pos.code, side="观察", price=0, condition=reason, at=at, priority=0)

    def hint(condition, at=0, *, triggered=False, cover=False):
        price = q.ask if cover else q.bid
        if price <= 0:
            return observe("等待卖一报价" if cover else "等待买一报价")
        if triggered:
            at, priority = now, 100
        elif at and 0 < at-now <= 1800:
            priority = 90 - (at-now)//65
        else:
            priority = 45 if cover else (35 if at else 20)
        return dict(code=pos.code, side="买入" if cover else "卖出", price=price,
                    condition=condition, at=at, priority=priority)

    if not etf and not pos.sellable(ctx.day):
        return observe("T+1 当日不可卖")
    if not clock.session(ctx.m):
        if ctx.m >= AFTERNOON[1]:
            return observe("已收盘")
        return observe("开市后复核", _at(ctx, MORNING[0] if ctx.m < MORNING[0] else AFTERNOON[0]))
    if etf:
        condition, at = _etf(ctx, pos, q)
        return hint(condition, at, triggered=not at)

    age = ctx.age()
    kind = _SHORT.get(strategy_key)
    if kind:
        if q.at_limit_down:
            return observe("跌停封板，等待开板")
        reason = short_exit(kind, age, ctx.m, q, cost, pos.peak, p)
        if reason:
            if strategy_key == "full_board":
                reason = f"全部卖出 {pos.qty} 股 · {reason}"
            return hint(reason, triggered=True)
        label, at = _review_time(kind, ctx, age)
        if kind == "dragon":
            stop = cost * (10000 + p["stop_bp"]) // 10000
            return hint(f"{label} · 止损≤{stop/1000:.3f}", at)
    elif strategy_key not in ("trend_t", "low_dig", "quant"):
        return None

    stop = cost * (10000 - p["stop_bp"]) // 10000
    if strategy_key == "trend_t":
        available = trend.available(pos.code, ctx.day, pos.qty) if trend is not None else pos.qty
        reason = "跌破趋势止损" if q.last <= stop else ""
        if not reason and age >= 5 and (ctx.m >= 870 or age > 30):
            reason = swing_exit("trend", age, ctx.m, q.last, cost, prior_closes(ctx, pos.code, 11))
        pending = (trend.t_open.get(pos.code) if trend is not None and trend._t_day == ctx.day
                   else None)
        if pending and not reason:
            sold, qty = pending
            target = sold - p["t_gap_bp"] * sold // 10000
            blocked = trend.cover_block(ctx.account, q, ctx.now, qty)
            if blocked:
                return observe(f"{blocked} · 回补条件为现价≤{target/1000:.3f}且扣费后价差为正")
            return hint(f"回补条件 · 现价≤{target/1000:.3f}，卖一价扣费后价差为正，止损优先",
                        triggered=True, cover=True)
        if available < LOT:
            return observe("T+1 剩余部分当日不可卖")
        if reason:
            return hint(reason, triggered=True)
        frac = p["t_frac"]
        note = f"止损≤{stop/1000:.3f}"
        if pos.qty >= 2*LOT and isinstance(frac, (float, int)) and isfinite(frac) and 0 < frac < 1:
            if (q.last / cost - 1) * 10000 >= p["trend_bp"]:
                return hint(f"冲高做T卖出 {frac*100:g}%", triggered=True)
            target = (cost * (10000+p["trend_bp"]) + 9999) // 10000
            note = f"高抛≥{target/1000:.3f} · {note}"
        if age >= 5 and ctx.m < 870:
            return hint("底仓复核 · " + note, _at(ctx, 870))
        return hint(note)

    target = cost * (10000 + p["target_bp"]) // 10000
    if not kind:
        if strategy_key == "quant":
            stop = max(stop, q.vwap * 97 // 100)
        if q.last >= target or q.last <= stop:
            return hint("触及止盈" if q.last >= target else "触及失效线", triggered=True)
        label, at = "", 0
        if strategy_key == "quant":
            engine = p["engine"]
            if engine in WINDOWS and age >= WINDOWS[engine][0]:
                review = daily or DailyReview(engine, ctx.day, ctx.bars, p.get("universe"))
                reason = review.exit_reason(pos.code, age)
                if reason:
                    return hint(reason, triggered=True)
        elif age >= 5:
            if ctx.m < 870 and age <= 20:
                label, at = "到期退出" if age == 20 else "均线复核", _at(ctx, 870)
            else:
                other = ctx.fresh(low_other) if low_other and low_other not in ctx.account.positions else None
                alt = bool(other and other.ask > 0 and LowDig(p)._setup(ctx.bars.get(low_other, []), other)[0])
                reason = swing_exit("low", age, ctx.m, q.last, cost, prior_closes(ctx, pos.code, 5), alt)
                if reason:
                    return hint(reason, triggered=True)
    if kind == "break":
        stop = max(stop, q.vwap * 985 // 1000 - 1)
    prefix = label + " · " if label else ""
    return hint(f"{prefix}目标{target/1000:.3f} · 失效≤{stop/1000:.3f}", at)
