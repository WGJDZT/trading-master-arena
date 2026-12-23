"""独立只读分析。只在打开月度图或交易分析时运行，不参与信号、仓位和撮合。"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from statistics import mean

from . import replays, reporting
from .config import INITIAL_CENTS, ROOT


def equity_month(db, month: str) -> list[dict]:
    """真实交易日的分钟 OHLC。旧库的周末心跳、盘后采样不参与。"""
    if date.fromisoformat(month + "-01").isoformat()[:7] != month:
        raise ValueError("invalid month")
    rows = db.execute(
        "SELECT c.day,c.m,c.equity FROM curve c JOIN days d ON d.day=c.day "
        "WHERE c.day BETWEEN ? AND ? AND c.m BETWEEN 540 AND 900 "
        "AND c.equity IS NOT NULL AND d.equity IS NOT NULL ORDER BY c.day,c.m",
        (month + "-01", month + "-31"))
    bars = []
    for day, minute, value in rows:
        if not bars or day != bars[-1]["day"]:
            bars.append(dict(day=day, first=minute, open=value, high=value, low=value, count=0))
        bar = bars[-1]
        bar.update(high=max(bar["high"], value), low=min(bar["low"], value),
                   close=value, last=minute, count=bar["count"] + 1)
    return bars


@lru_cache(maxsize=256)
def _holding_days(buy_day, today, trading_today):
    """本轮建仓计第 1 日。按建仓日复用结果，今日休市核验变化后自动重算。"""
    try:
        start = date.fromisoformat(buy_day)
    except (TypeError, ValueError):
        return None
    if start > today or start.isoformat() != buy_day:
        return None
    if start == today:
        return 1 if trading_today else None
    elapsed = (today - start).days
    return 1 + int(trading_today) + sum(
        replays.is_workday(start + timedelta(days=n)) for n in range(1, elapsed))


def positions_detail(acct, frame):
    from .account import money
    from . import clock, universe
    if not acct or not acct.positions:
        return []
    out = []
    today = clock.clock().date()
    day = today.isoformat()
    trading_today = replays.is_workday(today)
    for code, p in acct.positions.items():
        q = frame.get(code)
        last, price_source = p.valuation(q)
        if price_source != "quote":
            q = None
        value, cost_value = money(last, p.qty), money(p.cost, p.qty)
        t0 = code in universe.ETF_POOL
        gain = (last - p.cost) * 10000 // max(1, p.cost)
        out.append(dict(code=code, name=p.name, qty=p.qty, cost=p.cost,
                        last=last, prev=q.prev if q else 0,
                        chg_bp=round((last / max(1, q.prev) - 1) * 10000) if q else 0,
                        gain_bp=gain, value=value, cost_value=cost_value,
                        unrealized=value - cost_value, price_source=price_source,
                        buy_ts=p.buy_ts, buy_day=p.buy_day,
                        holding_days=_holding_days(p.buy_day, today, trading_today),
                        sellable=t0 or p.sellable(day), t0=t0,
                        peak=p.peak))
    return out


def position_report(db, acct, frame, strategy, params):
    """从已解码的同一份只读账户生成持仓与运行异常，供首屏和完整详情共用。"""
    from . import clock, store
    incidents = store.incident_report(db)
    active = incidents["current"]
    error = active[0]["message"] if active else ""
    positions = positions_detail(acct, frame)
    if strategy == "trend_t" and positions:
        # 与持仓共用一个只读快照，合并展示的回补股也要遵循 T+1。
        first, end = clock.day_bounds(clock.clock().date())
        bought = dict(db.execute(
            "SELECT code, SUM(qty) FROM fills WHERE ts >= ? AND ts < ? "
            "AND side = '买入' GROUP BY code", (first, end)))
        for p in positions:
            qty = max(0, p["qty"] - bought.get(p["code"], 0)) if p["sellable"] else 0
            p.update(sellable_qty=qty, sellable=qty > 0)
    plans(db, positions, strategy, params)
    value = sum(p["value"] for p in positions)
    cost = sum(p["cost_value"] for p in positions)
    return dict(positions_detail=positions,
                positions_total=dict(value=value, cost=cost, unrealized=value-cost),
                incidents=incidents, error=error, last_error_meta=error)


def plans(db, positions, strategy, params):
    """沿用当前参数。价格为成本条件对应的参考值，盘中还需满足策略其他条件。"""
    if not positions:
        return
    # 用建仓时间和代码定位该轮首笔成交，分批回补不改写开仓理由。
    first = min(p["buy_ts"] for p in positions)
    entries = {}
    for code, ts, reason in db.execute(
            "SELECT code,ts,reason FROM fills WHERE ts>=? AND side='买入' ORDER BY ts,id", (first,)):
        entries.setdefault((code, ts), reason)
    for pos in positions:
        cost = pos["cost"]
        target = params.get("target_bp")
        label = "止盈参考"
        if strategy == "etf_hft":
            target, label = params.get("profit_bp"), "买一止盈"
        if strategy == "trend_t":
            target, label = params.get("trend_bp"), "减仓参考"
        stop = params.get("stop_bp")
        pos["plan"] = dict(
            reason=entries.get((pos["code"], pos["buy_ts"])) or "",
            label=label,
            target=(cost * (10000 + target) + (9999 if strategy in ("etf_hft", "trend_t") else 0)) // 10000
            if target is not None else None,
            stop=(None if stop is None else
                  (cost * (10001 - abs(stop)) - 1) // 10000 if strategy == "etf_hft" else
                  cost * (10000 - abs(stop)) // 10000))


def _closed(db):
    # 从空仓到再次清仓为一轮。取与胜率报表完全相同的配对和净盈亏。
    tape = reporting._Executions(db, limit=None, trip_limit=None)
    exits = {t["id"]: t for t in tape.trips}
    starts, last, batches = {}, {}, defaultdict(list)
    result = []
    for f in reversed(tape.fills):
        code = f["code"]
        if (not f["qty"] or f["qty"] < 0 or f["side"] not in ("买入", "卖出")
                or any(f[k] is None for k in ("amount", "fee", "stamp", "impact"))):
            starts.pop(code, None)
            batches.pop(code, None)
            continue
        if f["side"] == "卖出" and f["pnl"] is None:
            starts.pop(code, None)
            batches.pop(code, None)
            continue
        if f["side"] == "买入" and code not in starts:
            starts[code] = f
        if code not in starts:
            continue
        batches[code].append(f)
        if f["id"] not in exits:
            continue
        leg = starts.pop(code)
        rows = batches.pop(code)
        # 失配的旧流水不混入下一轮费用。
        t = exits[f["id"]]
        if t["entry"] != leg["ts"]:
            continue
        costs = {k: sum(r[k] or 0 for r in rows) for k in ("fee", "stamp", "impact")}
        gap = leg["ts"] - last[code]["ts"] if code in last and last[code]["day"] == leg["day"] else None
        last[code] = f
        result.append(dict(**t, day=f["day"], bought=leg["day"], buy_id=leg["id"],
                           gap=gap, gross=t["pnl"] + sum(costs.values()), **costs))
    return result


def _stats(trips):
    profits = [t["pnl"] for t in trips if t["pnl"] > 0]
    losses = [-t["pnl"] for t in trips if t["pnl"] < 0]
    n = len(trips)
    return dict(count=n, wins=len(profits), win=round(len(profits)*100/n, 1) if n else None,
                ratio=round(mean(profits) / mean(losses), 2) if losses and profits else None,
                net=sum(profits)-sum(losses), gross=sum(t["gross"] for t in trips),
                fee=sum(t["fee"] for t in trips), stamp=sum(t["stamp"] for t in trips),
                impact=sum(t["impact"] for t in trips))


def _streak(values):
    count = 0
    for x in reversed(values):
        if x >= 0:
            break
        count += 1
    return count


@lru_cache(maxsize=64)
def _snapshot(path, modified):
    return json.loads(path.read_text(encoding="utf8"))["agents"]


def _changes(agent_id, days, reviews, trips):
    """比较记录日前后三个交易日，变更当日计入调整前。不能推定历史版本。"""
    changes = []
    prior = None
    notes = {r["day"]: r["tuning"] for r in reviews}
    for i, row in enumerate(days):
        day = row["day"]
        path = ROOT / "账本备份" / day / "versions.json"
        try:
            snap = _snapshot(path, path.stat().st_mtime_ns).get(agent_id)
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            snap = None
        if not isinstance(snap, dict) or not snap.get("version") or not isinstance(snap.get("params"), dict):
            snap = None
        note = notes.get(day) or ""
        action = note if "参数维持" not in note and "样本不足" not in note else ""
        if snap and prior:
            prev, now = prior.get("params") or {}, snap.get("params") or {}
            edits = [f"{k} {prev.get(k)} → {now.get(k)}" for k in sorted(set(prev) | set(now))
                     if prev.get(k) != now.get(k)]
            if snap["version"] != prior["version"]:
                edits.insert(0, f"版本 {prior['version']} → {snap['version']}")
            if edits:
                action = " · ".join(edits)
        if snap:
            prior = snap
        if not action and not snap:
            continue
        if not action and i != len(days) - 1:
            continue
        def span(rows):
            dates = {d["day"] for d in rows}
            return dict(n=len(rows), pnl=sum(x["pnl"] for x in rows),
                        **_stats([t for t in trips if t["day"] in dates]))
        changes.append(dict(day=day, version=snap["version"] if snap else "",
                            action=action or "已记录盘后参数",
                            before=span(days[max(0, i-2):i+1]), after=span(days[i+1:i+4])))
    return changes[::-1][:7]


def quality(db, agent_id, reviews, cache=None, seq=None):
    rows = list(db.execute("SELECT day,equity FROM days WHERE equity IS NOT NULL ORDER BY day"))
    days, prev = [], INITIAL_CENTS
    for day, eq in rows:
        days.append(dict(day=day, pnl=eq-prev, equity=eq))
        prev = eq
    if cache and seq is not None and cache[0] == seq:
        history = cache[1]
    else:
        history = _closed(db)
    dates = [d["day"] for d in days]
    windows = []
    for n in (3, 5, 10):
        selected = dates[-n:]
        trips = [t for t in history if t["day"] in selected]
        windows.append(dict(window=n, actual=len(selected), **_stats(trips)))
    same = [t for t in trips if t["gap"] is not None]
    fast = [t for t in same if 0 <= t["gap"] < 120]
    groups = defaultdict(list)
    for t in trips:
        groups[t["code"]].append(t)
    symbols = []
    for code, group in groups.items():
        repeated = [t for t in group if t["gap"] is not None]
        symbols.append(dict(code=code, name=group[-1]["name"], id=group[-1]["id"],
                            repeat=len(repeated), repeat_net=sum(t["pnl"] for t in repeated),
                            **_stats(group)))
    # 两种亏损互斥，净亏总额可按价格损失和交易费用核对。
    loss = [t for t in trips if t["pnl"] < 0]
    quality = dict(
        windows=windows, calendar=days[-90:],
        streak=_streak([t["pnl"] for t in history]),
        day_streak=_streak([r["pnl"] for r in days]),
        losses=len(loss), loss_net=sum(t["pnl"] for t in loss),
        friction=sum(t["gross"] >= 0 for t in loss),
        adverse=sum(t["gross"] < 0 for t in loss),
        repeated=_stats(same), rapid=_stats(fast),
        symbols=sorted(symbols, key=lambda r: r["net"]),
        recent=list(reversed(trips[-40:])),
        changes=_changes(agent_id, days[-30:], reviews, history))
    return quality, (seq, history)
