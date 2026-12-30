"""主体独立模拟。只消费已发布的行情和当日备案，不调用个体的决策或写入个体账本。"""
from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from datetime import date, datetime, timedelta
from functools import lru_cache

from . import clock, config, replays, reporting, standby, store
from .greedy_book import INITIAL, commit, restore
from .greedy_exit import exit_signal
from .greedy_rank import rank_today, temperature
from .greedy_samples import Samples

log = logging.getLogger("greedy")


@lru_cache(maxsize=16)
def _prior_days(start, today):
    first = date.fromisoformat(start)
    return tuple(d.isoformat() for d in
                 (first + timedelta(days=i) for i in range((today-first).days))
                 if d == first or replays.is_workday(d))


class Simulation:
    def __init__(self, db):
        self.db = db
        self.account, self.info, self.fills, self.closed, self.wins = restore(db)
        self.histories = {}
        self.processed = None
        self.last_save = None
        self.view = None
        self.candidates = None
        self.skipped = set()
        self.checked_sale = None

    def _history(self, agent):
        # 成交序号变化才打开只读连接。独立的增量统计，绝不访问个体线程的 SQLite 句柄。
        seq = getattr(agent.account, "seq", None)
        key = agent.spec.id
        cached = self.histories.get(key)
        if cached and cached[0] is agent and cached[1] == seq:
            return cached[3]
        reader = cached[2] if cached and cached[0] is agent else reporting.Reader(track_payoffs=True)
        with closing(store.connect(agent.db_path, read_only=True)) as db:
            db.execute("PRAGMA busy_timeout=100")
            db.execute("BEGIN")
            actual = db.execute("SELECT COALESCE(MAX(id),0) FROM fills").fetchone()[0]
            history = reporting.sizing_history(db, cache=reader, seq=actual)
        self.histories[key] = agent, actual, reader, history
        return history

    def _boards(self, agents, day, sale):
        boards = []
        for a in agents:
            if a.watchlist_day != day or a.last_error or a.account is None:
                continue
            saved = a.watchlist_snapshot(None)
            if saved["day"] != day or not saved["count"]:
                continue
            rows = saved["top"]
            # 同一只股票卖出前的入选记录不能反过来触发原地买回。
            if sale and sale["day"] == day:
                rows = [r for r in rows if r["code"] != sale["code"] or r["last_m"] > sale["m"]]
            if rows:
                source = dict(id=a.spec.id, name=a.spec.name, strategy=a.spec.strategy,
                              params=deepcopy(a.strategy.params), day=day)
                try:
                    history = self._history(a)
                except (sqlite3.Error, OSError, ValueError):
                    if a.spec.id not in self.skipped:
                        log.exception("greedy history unavailable for %s", a.spec.id)
                    self.skipped.add(a.spec.id)
                    continue
                self.skipped.discard(a.spec.id)
                boards.append((source, rows, history))
        return boards

    def _signal(self, stocks, day):
        """实际信号优先。重启后补查建仓次日起已经提交的首次卖出。"""
        if not self.account.positions or self.info["pending"]:
            return ""
        p = next(iter(self.account.positions.values()))
        source = self.info["entry"]["source"]
        origin = next((a for a in stocks if a.spec.id == source["id"]), None)
        if origin is None or not p.sellable(day) or origin.spec.strategy != source["strategy"]:
            return ""
        stamp, reason = origin.first_sells.get(p.code, (None, ""))
        if stamp == day:
            return reason
        check = (id(origin), p.buy_ts, day)
        if check != self.checked_sale:
            try:
                with closing(store.connect(origin.db_path, read_only=True)) as db:
                    db.execute("PRAGMA busy_timeout=100")
                    hit = db.execute("SELECT reason FROM fills WHERE day>? AND day<=? "
                                     "AND code=? AND side='卖出' ORDER BY id LIMIT 1",
                                     (p.buy_day, day, p.code)).fetchone()
            except (sqlite3.Error, OSError):
                return ""
            self.checked_sale = check
            if hit:
                return hit[0] or "卖出"
        return ""

    @staticmethod
    def _sell(now, agents, frame, account, info):
        p = next(iter(account.positions.values()))
        entry = info["entry"]
        source = entry["source"]
        if not p.sellable(account.day):
            return None, "持仓", "建仓当日 T+1 锁定，下一交易日起按推荐策略判断卖点"
        q = frame.get(p.code)
        if not q:
            return None, "持仓", "等待持仓股有效行情"
        if not info["pending"]:
            origin = next((a for a in agents if a.spec.id == source["id"]), None)
            if (origin and origin.spec.strategy == source["strategy"] and not origin.last_error
                    and origin.account and p.code in origin.account.positions):
                return None, "持仓", f"跟随{source['name']}同股持仓，等待首次卖出信号"
            other = getattr(getattr(origin, "strategy", None), "_other", "")
            info["pending"] = exit_signal(dict(source, low_other=other), account, now, frame,
                                          _prior_days(p.buy_day, now.date()))
        if not info["pending"]:
            return None, "持仓", f"等待{source['name']}策略首次触发卖出"
        why = f"{source['name']} · 首次卖出信号清仓 · {info['pending']}"
        fill = account.sell(now, q, why)
        if not fill:
            return None, "待清仓", "已触发卖点，等待有效买一报价"
        # 按一次全仓交易的实际现金差计盈亏，避免每股成本截断到厘造成误差。
        net = account.cash - entry["principal"]
        account.realized += net - fill.pnl
        fill.pnl = net
        info.update(entry=None, pending="",
                    last_sale=dict(day=account.day, code=fill.code, m=clock.minute(now)))
        return fill, "已清仓", why

    @staticmethod
    def _buy(now, boards, frame, ranked, account, info):
        if not ranked:
            return (None, "空仓", "当日暂无满足报价和整手资金条件的股票" if boards
                    else "等待股票个体当日入选信号")
        pick = ranked[0]
        source = next(s for s, _, _ in boards if s["id"] == pick["agent_id"])
        principal = account.cash
        why = (f"{pick['agent']} · 选股强度 {pick['strength']}/100 · 市场温度 {pick['temperature']}%"
               f" · 综合分 {pick['score']} · 预估胜率 {pick['rate_bp']/100:.2f}%"
               f" · 预计持有 {pick['expected_days']:.2f} 个交易日 · 日均净期望 {pick['daily_bp']/100:+.3f}%"
               f" · 参考 {pick['trades']} 轮 · {pick['reason']}")
        fill = account.buy(now, frame[pick["code"]], why, "贪心算法", budget=principal)
        if fill:
            info["entry"] = dict(principal=principal, source=source, pick=pick)
            return fill, "已买入", why
        return None, "空仓", "等待有效卖一报价或足够的整手资金"

    def _snapshot(self, now, status, reason):
        account, info = self.account, self.info
        equity = account.marked_equity({})
        position = None
        if account.positions:
            p = next(iter(account.positions.values()))
            entry = info["entry"]
            pick = entry["pick"]
            age = len(_prior_days(p.buy_day, now.date())) + int(replays.is_workday(now.date()))
            position = dict(code=p.code, name=p.name, qty=p.qty, cost=p.cost, last=p.last or p.cost,
                            buy_day=p.buy_day, buy_ts=p.buy_ts, agent=pick["agent"],
                            value=equity-account.cash, unrealized=equity-entry["principal"],
                            holding_days=age, strength=pick["strength"], score=pick["score"],
                            rate_bp=pick["rate_bp"], temperature=pick["temperature"])
            for field in ("raw_rate_bp", "upside_bp", "downside_bp", "expected_bp",
                          "expected_days", "daily_bp"):
                if field in pick:
                    position[field] = pick[field]
        pulse = info["pulse"] or dict(temperature=None, advancers=0, decliners=0,
                                      eligible=0, ranked=[], quote_ts=None)
        return dict(initial=INITIAL, cash=account.cash, value=equity-account.cash,
                    equity=equity, pnl=equity-INITIAL, day_pnl=equity-account.base,
                    day=account.day, ts=int(now.timestamp()), status=status, reason=reason,
                    position=position, fills=self.fills, closed=self.closed, wins=self.wins, **pulse)

    def tick(self, now, is_day, published, agents):
        frame, version, wall = published
        today = now.date()
        day, m = today.isoformat(), clock.minute(now)
        phase = clock.phase(now, is_day)
        session = clock.session(m) if is_day else 0
        stocks = [a for a in agents if a.spec.market == "stock" and a.spec.enabled]
        # 同一帧先收到行情、后收到个体卖点时，仍需立即执行首个卖点。
        signal = self._signal(stocks, day) if is_day else ""
        closing_mark = is_day and m >= 900 and bool(self.account.positions)
        key = (day, phase, version if session or closing_mark else None)
        if key == self.processed and not signal:
            return self.view
        # 个体异步完成，空仓时尽量收齐本帧。慢线程不能阻塞其他个体或持仓卖出。
        if (session and frame and not self.account.positions and int(now.timestamp())-wall < 7
                and any(a.selection_frame != version and not a.last_error for a in stocks)):
            return self.view
        account, info = deepcopy(self.account), dict(self.info)
        changed = account.day != day
        if changed:
            account.roll_day(day, {})
            info["pulse"] = None
        if signal:
            info["pending"] = signal
        fill = None
        ranked = None
        status, reason = phase, "盘中按当日选股评分和市场温度滚动比较"
        if session:
            fresh = {c: q for c, q in frame.items() if q.kind == "stock" and q.valid(now)
                     and clock.session(clock.minute(datetime.fromtimestamp(q.ts, clock.CN))) == session}
            # 涨跌家数沿用主体整帧的市场宽度。实际下单仍只接受当前时段的新报价。
            temp, up, down = temperature(frame) if fresh else (None, 0, 0)
            if temp is None:
                info["pulse"] = None
                status, reason = "等待行情", "暂无本交易时段的有效股票报价"
            else:
                account.mark(fresh)
                held = bool(account.positions)
                if held:
                    fill, status, reason = self._sell(now, stocks, fresh, account, info)
                try:
                    boards = self._boards(stocks, day, info["last_sale"])
                    ranked = rank_today(now, fresh, account.marked_equity(fresh), temp, boards)
                except Exception:
                    # 榜单更新失败不能阻止本轮已经触发的卖出或丢掉待清仓信号。
                    if not held:
                        raise
                    log.exception("greedy ranking unavailable")
                    ranked = []
                    reason += " · 当轮排名暂不可用"
                info["pulse"] = dict(temperature=temp, advancers=up, decliners=down,
                                     eligible=len(ranked), ranked=ranked[:10], quote_ts=wall)
                if not held:
                    fill, status, reason = self._buy(now, boards, fresh, ranked, account, info)
                if self.skipped:
                    reason += f" · 跳过 {len(self.skipped)} 个暂缺历史的来源"
                account.mark(fresh)
        elif account.positions:
            if closing_mark:
                code = next(iter(account.positions))
                q = frame.get(code)
                if q and q.kind == "stock" and q.valid():
                    stamp = datetime.fromtimestamp(q.ts, clock.CN)
                    if stamp.date() == today and clock.minute(stamp) == 900:
                        account.mark({code: q})
            reason = "已触发卖点，开市后等待有效买一报价" if info["pending"] else "开市后继续按推荐策略检查卖点"
        save_key = (day, phase, m)
        if (fill or changed or info["pending"] != self.info["pending"]
                or self.last_save != save_key or account.positions != self.account.positions):
            commit(self.db, account, info, fill)
            self.last_save = save_key
        self.account, self.info = account, info
        if fill:
            self.fills = [asdict(fill), *self.fills[:19]]
            if fill.side == "卖出":
                self.closed += 1
                self.wins += fill.pnl > 0
        self.view = self._snapshot(now, status, reason)
        self.candidates = ranked
        self.processed = key
        return self.view


def keeper(shutdown, master):
    """单写线程。网页读取已发布快照，页面关闭不影响模拟。"""
    samples = Samples(config.DATA / "greedy_samples")
    try:
        _run(shutdown, master, samples)
    finally:
        samples.close()


def _run(shutdown, master, samples):
    while not shutdown.is_set():
        try:
            with closing(store.connect(config.DATA / "greedy.sqlite3")) as db:
                sim = Simulation(db)
                while standby.working(shutdown, "greedy"):
                    now = clock.clock()
                    is_day, _ = clock.cached_calendar_day(now.date())
                    view = sim.tick(now, is_day, master.quote_cache.published_frame(), master.agents)
                    if view is not None:
                        master.greedy = view
                        if sim.candidates is not None:
                            samples.offer(view, sim.candidates)
                    shutdown.wait(.5 if is_day and clock.session(clock.minute(now)) else 2)
        except Exception:
            log.exception("greedy simulation unavailable")
            master.greedy = dict(master.greedy or {}, status="暂停重试",
                                 reason="独立模拟暂不可用，已有记录保留，等待重新核验")
            shutdown.wait(10)
