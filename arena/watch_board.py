"""桌面盯盘数据。只读已发布的行情和成交，预选只在 HTTP 线程对独立策略执行。"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from threading import Lock
import time

from . import clock, databank, reporting, sizing, sizing_signal, store, watch_exit, watch_picker
from .account import Account
from .config import LOT, MAX_POSITIONS, TICK_SECONDS
from .strategies import Context, make
from .strategies.retention import reselected


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def quote_dict(q, now):
    if not q or not q.valid():
        return None
    return dict(code=q.code, name=q.name, last=q.last, prev=q.prev, high=q.high,
                low=q.low, bid=q.bid, ask=q.ask, ts=q.ts, fresh=q.valid(now),
                pct=round((q.last - q.prev) * 100 / q.prev, 2), kind=q.kind)


def _schedule(now, windows):
    start, _ = clock.day_bounds(now.date())
    m = clock.minute(now)
    for left, right in windows:
        if m < right:
            return (m >= left, start + left * 60 if m < left else 0, start + right * 60)
    return False, 0, 0


def _block(q, account, policy):
    if not policy["room"]:
        return f"已占 {policy['held']} 仓，当前无新仓名额"
    if not q.ask:
        return "暂无卖一报价，无法撮合"
    if not policy["budget"]:
        return "当前无新仓预算"
    if account.max_position_qty(q.ask, policy["budget"]) < LOT:
        return "当前预算不足一手"
    return ""


def _event_rows(event, frame, now, *, same=None):
    epoch = int(now.timestamp())
    if (not event or not 0 <= epoch - event["ts"] < 60
            or (same is not None and event["version"] != same)
            or datetime.fromtimestamp(event["ts"], clock.CN).date() != now.date()):
        return []
    return [dict(item, ts=event["ts"], name=getattr(frame.get(item["code"]), "name", ""))
            for item in event["items"]]


def _select(ctx, key, rows, cooldown, history, trend, mode, schedule, due, environment=None):
    """同帧实际首选优先于事后模拟。未成交、备案和预选永不合并为成交。"""
    first = next((r for r in rows if r["entry"]), None)
    active, upcoming, end = schedule
    # 只有一个仓位时跟随持股，另一个候选不能抢走盯盘目标。成交当帧仍须显示回执。
    if key == "full_board" and ctx.account.positions and not (first and first["outcome"] == "成交"):
        return None, "已持有一只，清仓后再开仓"
    if first:
        code = first["code"]
        q = ctx.quotes.get(code)
        if not q or not q.valid(ctx.now):
            return None, "首选盘口已失效"
        return dict(quote=quote_dict(q, ctx.now), stage=first["outcome"],
                    basis=watch_picker.basis(key, ctx, code), side="买入",
                    price=first["price"] or q.ask, note=first["note"] or first["reason"],
                    at=0, ts=first["ts"]), ""

    free = {c: q for c, q in ctx.quotes.items() if c not in ctx.account.positions}
    pick = watch_picker.pick(key, replace(ctx, quotes=free, entry_only=True), cooldown=cooldown)
    q = free.get(pick["code"])
    if not q or not q.valid(ctx.now):
        return None, pick["reason"] or "暂无合格候选"
    cover = trend.cover_reserve() if trend else 0
    policy = sizing.plan(history, ctx.account.marked_equity(ctx.quotes), ctx.account.cash, len(ctx.account.positions),
                         strategy=sizing.profile(key, ctx.params),
                         strength=sizing_signal.strength(key, ctx, q.code),
                         trend=bool(trend), cover=cover, code=q.code, environment=environment)
    block = _block(q, ctx.account, policy)
    at = 0
    if mode == "history":
        stage, note = "快照预选", "非交易时段，仅按最近盘口回看"
    elif not end:
        stage, note = "仅观察", "今日开仓窗口已结束"
    elif block:
        stage, note = "仅候选", block
    elif active and mode == "live":
        stage, note = "买入待核", "信号需在下一轮仍成立"
        if due < end:
            at = due
    else:
        stage, at = "买入预选", upcoming
        note = "到时按新行情重新选股"
    return dict(quote=quote_dict(q, ctx.now), stage=stage, basis=pick["basis"],
                side="买入", price=q.ask if mode != "history" else 0,
                note=note, at=at, ts=0), ""


class WatchBoard:
    """每个个体只缓存一条结果。未开浮窗时没有定时任务、行情拉取或账本读取。"""

    def __init__(self, master):
        self.master = master
        self._cache = {}
        self._lock = Lock()
        self._readers = {}

    def get(self, agent_id, pin=""):
        if pin and (len(pin) != 6 or not pin.isascii() or not pin.isdecimal()):
            raise ValueError("invalid code")
        agent = next((a for a in self.master.agents if a.spec.id == agent_id), None)
        if not agent:
            raise KeyError(agent_id)
        with self._lock:
            now = clock.clock()
            epoch = int(now.timestamp())
            frame, version, wall = self.master.quote_cache.published_frame()
            cal, _ = clock.cached_calendar_day(now.date())
            m = clock.minute(now)
            active = cal and bool(clock.session(m))
            auction = cal and 555 <= m < 570
            busy = active or auction
            running = (agent.account is not None and not agent.last_error and getattr(agent, "status", "") != "error"
                       and agent.last_day == now.date().isoformat()
                       and 0 < agent.last_cycle_at and time.monotonic() - agent.last_cycle_at < 90)
            mode = ("waiting" if not running or not frame or cal is None else
                    "history" if not busy else "stale" if not -5 <= epoch - wall <= 60 else
                    "live" if active else "preview")
            event = agent.watch_event
            stamp = (agent, version, mode, cal, epoch // 60, getattr(agent.account, "seq", 0),
                     agent.last_frame_version, id(agent.retained), id(event), id(agent.watch_filled),
                     bool(event and epoch - event["ts"] >= 60))
            cached = self._cache.get(agent_id)
            if not cached or cached[0] != stamp or epoch >= cached[1]:
                item = self._build(agent, frame, now, mode, version, event)
                # 即使行情帧未更新，时间上限、盘口失效及冷却也需按时重新判断。
                expiry = epoch + (TICK_SECONDS if busy else 60)
                for row in [item["entry"], *item["exits"]]:
                    if row:
                        if row.get("at", 0) > epoch:
                            expiry = min(expiry, row["at"])
                        if busy:
                            expiry = min(expiry, row["quote"]["ts"] + 61)
                self._cache[agent_id] = stamp, expiry, item
            else:
                item = cached[2]
            pinned = quote_dict(frame.get(pin), now) if pin else None
            if pinned and pinned["kind"] != agent.market_kind:
                pinned = None
            if pinned and item["mode"] not in ("preview", "live"):
                pinned["fresh"] = False
            fills = _event_rows(agent.watch_filled, frame, now) if active else []
            return dict(item, now=epoch, version=version, pin=pinned, phase=clock.phase(now, cal),
                        next_at=item["next_at"] if cal and item["mode"] not in ("waiting", "stale") else 0,
                        fills=[r for r in fills if r["outcome"] == "成交"],
                        agents=[dict(id=a.spec.id, name=a.spec.name) for a in self.master.agents])

    def _build(self, agent, frame, now, mode, version, event):
        key, code = agent.spec.strategy, agent.spec.id
        params = agent.strategy.params.copy()
        windows = watch_picker.windows(key, params)
        schedule = _schedule(now, windows)
        data = dict(agent=code, name=agent.spec.name, mode=mode, entry=None,
                    exits=[], events=[], reason="", next_at=schedule[1],
                    window=" / ".join(f"{hhmm(l)}–{hhmm(r)}" for l, r in windows))
        if mode in ("waiting", "stale"):
            data["reason"] = "行情已过期，暂停提示" if mode == "stale" else "等待个体、行情和交易日历就绪"
            return data

        mine = {c: q for c, q in frame.items() if q.kind == agent.market_kind}
        # 休市只用最近一批行情的采样时间进行回看，不发布可执行价格和交易提醒。
        tick = now
        if mode == "history" and mine:
            seconds = Counter(q.ts for q in mine.values() if 0 < q.ts <= now.timestamp() + 5)
            if seconds:
                tick = datetime.fromtimestamp(seconds.most_common(1)[0][0], clock.CN)
        if not any(q.valid(tick) for q in mine.values()):
            data.update(mode="stale", reason="没有有效盘口，暂停提示")
            return data
        with agent.report_pool.transaction(agent.db_path) as db:
            account = Account.restore(store.meta(db, "account"))
            reader = self._readers.setdefault(code, reporting.Reader())
            history = reporting.sizing_history(db, cache=reader, seq=account.seq)

        focus = agent._focus(mine)
        focus.update((c, mine[c]) for c in account.positions if c in mine)
        bars = {} if agent.t0 else databank.history_all(260)
        ctx = Context(tick, tick.date().isoformat(), clock.minute(tick), focus, account, bars,
                      params, {}, prior_days=agent._prior_days)
        trend = deepcopy(agent.strategy) if key == "trend_t" else None
        cooldown = agent.strategy._sold_at.copy() if agent.t0 else None
        if mode == "live":
            data["events"] = _event_rows(event, frame, now, same=version)
            daily = (watch_exit.DailyReview(params["engine"], ctx.day, ctx.bars, params.get("universe"))
                     if key == "quant" else None)
            for held in account.positions:
                hint = watch_exit.projection(key, replace(ctx, view=held), trend=trend,
                                             daily=daily,
                                             low_other=getattr(agent.strategy, "_other", ""))
                if hint:
                    data["exits"].append(dict(hint, quote=quote_dict(mine[held], now)))
            checked, kept = agent.retained
            if checked != version:
                kept = {}
                # 如果盯盘先于个体读到新帧，仅对触发卖点的仓位用独立实例复核。
                triggered = [r["code"] for r in data["exits"]
                             if r["side"] == "卖出" and r["priority"] == 100]
                if triggered and key != "trend_t":
                    picker = make(key, params)
                    if cooldown:
                        picker._sold_at = cooldown
                    if key == "low_dig":
                        picker._other = agent.strategy._other
                    orders = [picker.decide(replace(ctx, view=c)) for c in triggered]
                    kept = reselected(picker, ctx, orders, 1 if key == "full_board" else MAX_POSITIONS)
            for hint in data["exits"]:
                if hint["code"] in kept:
                    hint.update(side="观察", price=0, at=0, priority=0, condition=kept[hint["code"]])
            data["exits"].sort(key=lambda r: (-r["priority"], r["at"] or float("inf")))
        if key == "full_board" and account.positions:
            data["next_at"] = 0
            if mode != "live":
                # 竞价和休市只跟踪已有持股，不发布可执行卖点。
                held = next(iter(account.positions))
                quote = quote_dict(ctx.fresh(held), now)
                if quote:
                    if mode == "history":
                        quote["fresh"] = False
                    data["exits"].append(dict(code=held, side="观察", price=0, at=0,
                                              condition="持仓跟踪", priority=0, quote=quote))
        # 仅估算下一次个体唤醒时间。策略和行情可能同时变化，不能承诺成交。
        left = max(1, min(TICK_SECONDS, round(TICK_SECONDS - (time.monotonic() - agent.last_cycle_at))))
        due = int(now.timestamp()) + left
        environment = agent._environment(frame, now) if hasattr(agent, "_environment") else None
        data["entry"], data["reason"] = _select(ctx, key, data["events"], cooldown, history,
                                               trend, mode, schedule, due, environment)
        if mode == "history" and data["entry"]:
            data["entry"]["quote"]["fresh"] = False
        return data
