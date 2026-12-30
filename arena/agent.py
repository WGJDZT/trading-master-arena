"""个体运行器：一个线程、一个独立账本、一个策略实例、一份独立行情视野。

个体之间零共享。异常隔离：单个个体出错只记日志，不影响其他个体与主体。
上位机巡查读取只读账本快照，不触碰本线程任何对象 —— 老板看报表，员工照常干活。
"""
from __future__ import annotations

import json
import logging
import threading
import time
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import clock, databank, market, replays, reporting, sizing, sizing_signal, standby, store, universe
from .config import (AgentSpec, CLOSE_SETTLE, FOCUS_TOP, HEARTBEAT_SECONDS, LOT,
                     MARKET_ETF, MAX_POSITIONS, MORNING, REVIEW_ENABLED, REVIEW_MINUTE,
                     STOCK_POOL, TICK_SECONDS)
from .strategies import make, describe, Context, Decision
from .strategies.base import Strategy
from .strategies.retention import reselected
from .strategies.etf_hft import COOLDOWN, EtfHft
from .strategies.trend_t import TrendOrder, TrendT
from .account import Account, Fill


def _watchlist_key(spec, day, engine):
    if engine is None:
        engine = spec.params.get("engine")
    return dict(version=1, day=day, agent=spec.id, strategy=spec.strategy,
                market=spec.market, engine=engine or "")


def _watchlist_rows(rows):
    """只接受交易时段内的原始命中，剔除巡检附加的预算、持仓等展示字段。"""
    strings = ("code", "name", "reason", "theme", "thought")
    numbers = ("hits", "first_m", "last_m", "score", "strength", "rank", "last", "chg_bp")
    clean = {}
    for r in rows:
        code = r["code"]
        if (not all(isinstance(r[k], str) for k in strings)
                or not all(type(r[k]) is int for k in numbers)
                or len(code) != 6 or not code.isascii() or not code.isdigit() or code in clean
                or not clock.session(r["first_m"]) or not clock.session(r["last_m"])
                or r["first_m"] > r["last_m"] or r["hits"] < 1 or r["last"] <= 0
                or r["rank"] < 0 or not 0 <= r["strength"] <= 100):
            raise ValueError("无效候选记录")
        clean[code] = {k: r[k] for k in strings + numbers}
    return clean


def _watchlist_snapshot(day, rows, partial, since, limit=None):
    ordered = sorted(rows, key=lambda r: (-r["strength"], -r["hits"], r["code"]))
    if limit is not None:
        limit = max(0, limit)
    return dict(day=day, count=len(ordered), top=[r.copy() for r in ordered[:limit]],
                partial=partial, since_m=since)


def write_watchlist_cache(db_path, spec, day, rows, *, partial=False, since_m=None, engine=None,
                          previous=None):
    """独立于账本的本地展示缓存，关闭临时文件后再原子替换。"""
    path = Path(db_path).with_name("watchlist.json")
    payload = dict(key=_watchlist_key(spec, day, engine), partial=partial, since_m=since_m,
                   rows=list(_watchlist_rows(rows).values()))
    if previous and previous["available"]:
        payload["previous"] = dict(key=_watchlist_key(spec, previous["day"], engine),
                                   partial=previous["partial"], since_m=previous["since_m"],
                                   rows=list(_watchlist_rows(previous["top"]).values()))
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Agent:
    def __init__(self, spec: AgentSpec, quotes: market.QuoteCache, shutdown: threading.Event):
        self.spec = spec
        self.db_path = spec.db_path()
        self.quotes = quotes
        self._entry_view = None
        self.shutdown = shutdown
        self.strategy: Strategy = make(spec.strategy, spec.params)
        self._sizing_reader = reporting.Reader()  # 与只读巡检缓存隔离，只在个体线程推进
        self.report_pool = store.ReportPool()
        self._report_reader = reporting.Reader()
        self.market_kind = spec.market
        self.t0 = spec.market == MARKET_ETF
        self.db = None                      # 在个体线程内创建，遵守 SQLite 线程亲和性
        self.account = None
        self.cycles = 0
        self.created_at = time.monotonic()
        self.last_cycle_at = self.last_heartbeat_at = 0.0
        self.last_day = ""
        self._prior_days: tuple[str, ...] = ()
        self.last_heartbeat_bucket = -1
        self.last_curve_minute = -1
        self.last_frame_version = -1
        self.selection_frame = -1   # 只读进度，供主体区分本轮选股开始与完成
        self.first_sells = {}      # 本交易日每只股票的首次卖出信号，含有意图但未成交
        self.retained = (-1, {})  # 同帧复选续持，独立于卖出意图和成交
        self.decision_runs = 0
        self.timing = {}
        self.last_decision = Decision("观望", "", "等待首帧行情", "初始化", "")
        self.status = "init"
        self.last_error = ""
        self.focus_size = 0
        self.frame_size = 0
        # v1.8 当日候选备案池：持续沉淀策略扫描到的合格标的，只读记录、不参与交易。
        # {code: {name, reason, theme, thought, hits, first_m, last_m, score}}
        self.watchlist_day = ""
        self.watchlist: dict[str, dict] = {}
        self.watchlist_revision = 0
        self._previous_watchlist = None
        self._watchlist_partial = False
        self._watchlist_since_m = None
        # 浮窗只读已发布的帧。暂存区仅本线程在正常决策轮内启用，既不写库也不重跑策略。
        self.watch_event: dict | None = None
        self.watch_filled: dict | None = None
        self._watch_batch: list[tuple[Decision, Fill | str | None]] | None = None
        self.log = logging.getLogger(f"agent.{spec.id}")

    # ---------- 行情视野 ----------
    def _frame(self, now: datetime) -> dict[str, market.Quote]:
        """共享一帧中属于本个体市场的全部标的（估值/撮合/曲线用）。"""
        full = self.quotes.get(now)
        self._entry_view = self._environment(full, now)
        if self.t0:
            return {c: q for c, q in full.items() if q.kind == "etf"}
        return {c: q for c, q in full.items() if q.kind == "stock"}

    def _focus(self, frame: dict[str, market.Quote]) -> dict[str, market.Quote]:
        """决策候选：活跃池 TOP N + 持仓 + 策略限定池。

        全市场 3000+ 只逐个跑 12 个策略会放大 CPU；活跃池按成交额排序，
        同时保证持仓与策略指定标的永不被裁掉。ETF 个体只有 25 只，全量喂给策略。
        """
        if self.t0:
            return dict(frame)
        rank = (self.quotes.ranked_stocks if type(self.quotes) is market.QuoteCache
                else market.active_ranking)
        keep = set(rank(frame, FOCUS_TOP))
        keep.update(self.account.positions if self.account else {})
        uni = self.strategy.params.get("universe")
        if isinstance(uni, (list, tuple, set)):
            keep.update(str(c) for c in uni)
        return {c: q for c, q in frame.items() if c in keep}

    # ---------- 当日候选备案池（只读记录，不改变任何交易行为） ----------
    def watchlist_snapshot(self, limit: int | None = 20) -> dict:
        """巡检用只读快照：按评分降序的当日候选短名单。"""
        return _watchlist_snapshot(self.watchlist_day, self.watchlist.values(),
                                   self._watchlist_partial, self._watchlist_since_m, limit)

    def previous_watchlist_snapshot(self, limit: int = 100) -> dict | None:
        """仅供选股视野回看。原始信号不附加当下的持仓、预算或胜率。"""
        previous = self._previous_watchlist
        if previous is None:
            return None
        return dict(previous, top=[r.copy() for r in previous["top"][:max(0, limit)]])

    def _watchlist_roll(self, day: str) -> None:
        """只保留紧邻的上一交易日。休市不冲掉记录，空名单也独立留档。"""
        if day != self.watchlist_day:
            before = date.fromisoformat(day) - timedelta(days=1)
            target = replays.workdays(before, 1)[0].isoformat()
            if self.watchlist_day == target:
                self._previous_watchlist = dict(self.watchlist_snapshot(None), available=True)
            elif not self._previous_watchlist or self._previous_watchlist["day"] != target:
                self._previous_watchlist = dict(day=target, available=False, top=[], count=0,
                                                partial=False, since_m=None)
            self.watchlist = {}
            self.first_sells = {}
            self._watchlist_partial = False
            self._watchlist_since_m = None
            self.watchlist_day = day
            self.watchlist_revision += 1

    def _restore_watchlist(self, now: datetime) -> None:
        """启动时分别校验两天，兼容旧版仅含一个交易日的文件。"""
        day, m = now.date().isoformat(), clock.minute(now)
        if day == self.watchlist_day:
            return
        self._watchlist_roll(day)
        if m >= MORNING[0]:
            self._watchlist_partial = True
            self._watchlist_since_m = m
        if str(self.db_path) == ":memory:":
            return
        try:
            path = Path(self.db_path).with_name("watchlist.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("无效候选缓存")
        except FileNotFoundError:
            return
        except Exception:
            self.log.warning("watchlist cache unavailable", exc_info=True)
            return
        engine = self.strategy.params.get("engine")
        target = self._previous_watchlist["day"]
        for item in (data.get("previous"), data):
            if not isinstance(item, dict):
                continue
            try:
                key = item["key"]
                historical = key == _watchlist_key(self.spec, target, engine)
                if not historical and (item is not data or key != _watchlist_key(self.spec, day, engine)):
                    continue
                partial, since = item["partial"], item["since_m"]
                if (type(partial) is not bool or not isinstance(item["rows"], list)
                        or since is not None and (type(since) is not int or not 0 <= since < 1440)):
                    raise ValueError("无效候选时段")
                rows = _watchlist_rows(item["rows"])
                if historical:
                    snapshot = _watchlist_snapshot(target, rows.values(), partial, since)
                    self._previous_watchlist = dict(snapshot, available=True)
                else:
                    if (since is not None and since > m) or any(r["last_m"] > m for r in rows.values()):
                        continue
                    self._watchlist_partial, self._watchlist_since_m = partial, since
                    self.watchlist = rows
                self.watchlist_revision += 1
            except Exception:
                self.log.warning("watchlist entry unavailable", exc_info=True)

    def _save_watchlist(self) -> None:
        if not self.watchlist_day or str(self.db_path) == ":memory:":
            return
        try:
            write_watchlist_cache(self.db_path, self.spec, self.watchlist_day, self.watchlist.values(),
                                  partial=self._watchlist_partial, since_m=self._watchlist_since_m,
                                  engine=self.strategy.params.get("engine"),
                                  previous=self._previous_watchlist)
        except Exception:
            self.log.warning("watchlist cache not saved", exc_info=True)

    def _watchlist_add(self, d: Decision, q, m: int) -> None:
        """把策略给出的买入候选沉淀进备案池；重复出现则累计命中、刷新评分。"""
        if not d.code or q is None:
            return
        prev = self.watchlist.get(d.code)
        score = 1 + min(9, (getattr(q, "amount", 0) or 0) // 1_000_000_000)  # 成交额十亿计一档，1~10
        # 同一条备案整体替换，确保读端的信号强度、顺位和价格来自同一轮。
        self.watchlist[d.code] = dict(
            code=d.code, name=getattr(q, "name", "") or d.code,
            reason=d.reason or "", theme=d.theme or "", thought=d.thought or "",
            hits=prev["hits"]+1 if prev else 1, first_m=prev["first_m"] if prev else m,
            last_m=m, score=score, strength=d.strength, rank=d.rank if q.ask else 0,
            last=q.last, chg_bp=round((q.last / max(1, q.prev) - 1) * 10000))
        self.watchlist_revision += 1

    def _publish_watch(self, now, version, batch):
        """每笔出场和回补都展示，新仓只展示第一轮首选。None 指未进入撮合。"""
        items = []
        first = None
        for d, result in batch:
            entry = d.action == "买入" and not d.code_tag
            if entry and first is not None:
                continue
            if isinstance(result, Fill):
                outcome, note, price, qty = "成交", "", result.price, result.qty
            elif result is None:
                outcome, price, qty = "仅候选", 0, 0
                note = "无卖一报价，仅备案" if not d.rank else "无新仓名额，仅备案"
            else:
                outcome, note, price, qty = "未成交", result, 0, 0
            item = dict(code=d.code, side=d.action, entry=entry,
                        reason=result.reason if isinstance(result, Fill) else d.reason,
                        outcome=outcome, note=note, price=price, qty=qty)
            if entry:
                first = item
            else:
                items.append(item)
        if first is not None:
            items.append(first)
        event = dict(ts=int(now.timestamp()), version=version, items=tuple(items))
        if not self.t0:
            for row in items:
                if row["side"] == "卖出":
                    self.first_sells.setdefault(row["code"], (now.date().isoformat(),
                                                             row["reason"] or "卖出"))
        if any(row["outcome"] == "成交" for row in items):
            self.watch_filled = event
        self.watch_event = event

    # ---------- 主循环 ----------
    def _record_failure(self, exc: Exception, needs_decision: bool = False) -> None:
        self.last_error = f"{type(exc).__name__}: {exc}"
        self.status = "error"
        self.log.exception("agent failed")
        if self.db is not None:
            with self.db:
                store.record_failure(self.db, self.last_error, int(time.time()), needs_decision)

    def _cycle(self) -> None:
        previous = self.decision_runs
        try:
            self._tick()
        except Exception as exc:
            self._record_failure(exc, self.decision_runs != previous)
            return
        if self.last_error:
            # 等待新行情时并未重新执行策略，不能把失败的决策轮标为已恢复。
            with self.db:
                store.record_recovery(self.db, int(time.time()), self.decision_runs != previous)
            active = store.current_errors(self.db)
            self.last_error = active[0]["message"] if active else ""
            if not active:
                self.log.info("agent recovered")

    def run(self) -> None:
        try:
            try:
                self.db = store.connect(self.db_path)
                self.account = store.load(self.db)
                self._bootstrap()
            except Exception as exc:
                self._record_failure(exc)
                return
            while standby.working(self.shutdown, "agent"):
                started = time.monotonic()
                self._cycle()
                self.last_cycle_at = time.monotonic()
                wait = max(0.2, TICK_SECONDS - (time.monotonic() - started))
                standby.rest(self.shutdown, wait)
            with self.db:
                store.save(self.db, self.account)
        finally:
            if self.db is not None:
                self.db.close()
            self._save_watchlist()

    def _bootstrap(self) -> None:
        with self.db:
            store.verify(self.db)
            store.preserve_legacy_evidence(self.db)
            active = store.current_errors(self.db)
            self.last_error = active[0]["message"] if active else ""
            s = self.account
            day = clock.clock().date().isoformat()
            if not s.day:
                s.roll_day(day, {})
            # v1.9 基准自愈：旧账本或帧未就绪时设下的 base 与上一交易日结算权益
            # 不符时（典型场景：服务重启），在当日尚无成交的前提下一次性校正，
            # 避免凭空的「当日盈亏」；已有成交则保留真实日初基准不动。
            if s.day == day and s.day_count == 0:
                base = store.settlement_base(self.db, day)
                if base is not None and s.base != base:
                    self.log.info("settle base fix %s -> %s", s.base, base)
                    s.base = base
            params = store.meta(self.db, "params")
            # 切换选手后，原配对参数中的正数止损和指定股票池均不适用于打板。
            # 保留原始记录，直到新策略完成自己的正常盘后复盘。
            if self.spec.strategy == "full_board" and params and "engine" in params:
                params = None
            if params:
                self.strategy.params = {**self.strategy.params, **params}
            if isinstance(self.strategy, TrendT):
                self._restore_trend(self.db, s, self.strategy)
                now = clock.clock()
                self.strategy.expire(now.date().isoformat(), clock.minute(now))
            elif isinstance(self.strategy, EtfHft):
                # 高频个体仅整仓卖出。只恢复仍可能处于等待期的已提交成交。
                ts = int(clock.clock().timestamp())
                for code, sold in self.db.execute(
                        "SELECT code,MAX(ts) FROM fills WHERE side='卖出' AND ts>? AND ts<=? "
                        "GROUP BY code", (ts - COOLDOWN, ts)):
                    if code not in s.positions:
                        self.strategy.record_exit(code, sold)
            store.save(self.db, s)
        self._restore_watchlist(clock.clock())
        self.status = "ready"

    @staticmethod
    def _restore_trend(db, account, strategy):
        # 仅重建当前持仓对应的做 T 状态。旧的清仓和未成交信号不参与。
        if not account.positions:
            return
        start = min(pos.buy_ts for pos in account.positions.values())
        for row in db.execute("SELECT * FROM fills WHERE ts >= ? ORDER BY id", (start,)):
            pos = account.positions.get(row["code"])
            if pos and row["ts"] >= pos.buy_ts:
                strategy.on_fill(Fill(**dict(row)))

    def _environment(self, frame, now):
        if isinstance(self.quotes, market.QuoteCache):
            key = sizing.profile(self.spec.strategy, self.strategy.params)
            return self.quotes.environment(frame, now, key)
        return None

    def _entry_plan(self, frame, code="", strength=50, rank=1):
        account = self.account
        history = reporting.sizing_history(self.db, cache=self._sizing_reader, seq=account.seq)
        trend = isinstance(self.strategy, TrendT)
        return sizing.plan(history, account.marked_equity(frame), account.cash,
                           len(account.positions), trend=trend, code=code,
                           strategy=sizing.profile(self.spec.strategy, self.strategy.params),
                           strength=strength, rank=rank, environment=self._entry_view,
                           cover=self.strategy.cover_reserve() if trend else 0)

    def _calendar(self) -> tuple[bool | None, str]:
        cached = store.meta(self.db, "calendar", {})
        day = clock.clock().date()
        today = day.isoformat()
        if cached.get("day") == today and cached.get("is_day") is not None:
            return cached.get("is_day"), cached.get("source", "缓存")
        verdict = clock.calendar_day(day)
        if verdict[0] is None:
            return verdict
        with self.db:
            store.put(self.db, "calendar", dict(day=today, is_day=verdict[0], source=verdict[1]))
        return verdict

    def _load_bars(self) -> dict[str, list[dict]]:
        """公共日线由主体单点维护并进程内缓存，个体只读共享仓库。"""
        shared = databank.history_all(260)
        if shared:
            return shared
        out = {}
        for code in STOCK_POOL:
            rows = store.load_bars(self.db, code, 260)
            if rows:
                out[code] = list(reversed(rows))
        return out

    def _tick(self) -> None:
        now = clock.clock()
        day = now.date().isoformat()
        m = clock.minute(now)
        is_day, source = self._calendar()

        # 收盘日结已落账后，定时复盘直接使用现有账本，无须重新拉行情或扫描股票池。
        if (getattr(self.shutdown, "mode", None) == "standby" and m >= REVIEW_MINUTE
                and is_day and store.meta(self.db, "settled") == day):
            if REVIEW_ENABLED and store.meta(self.db, "reviewed") != day:
                self._review(day)
            return
        frame = self._frame(now)
        frame_version = self.quotes.version()
        self.frame_size = len(frame)
        if day != self.last_day:
            # 只有账本真的跨日才重设基准；服务重启时 last_day 为空但 account.day
            # 已是今天，若重设会把日基准挪到重启瞬间（v1.9 基准漂移修复）。
            if self.account.day != day:
                base = store.settlement_base(self.db, day)
                with self.db:
                    self.account.roll_day(day, frame, base=base)
                    store.save(self.db, self.account)
            # 每个交易日只读取一次历史交易日序列。周末与节假日不按自然天累计。
            self._prior_days = tuple(r[0] for r in self.db.execute(
                "SELECT day FROM days WHERE day < ? ORDER BY day", (day,)))
            self.last_day = day
            self.last_heartbeat_bucket = -1
            self.last_curve_minute = -1
            self.last_frame_version = -1
            self._watchlist_roll(day)
            self.log.info("new day %s (%s)", day, source)

        if isinstance(self.strategy, TrendT):
            self.strategy.expire(day, m)
        self.account.mark(frame)
        focus = self._focus(frame)
        self.focus_size = len(focus)

        if is_day is False:
            self.status = "休市"
            self._maybe_heartbeat(now, frame, "休市",
                                  Decision("观望", "", "非交易日", "休市", "等待下一交易日"))
            return
        if is_day is None:
            self.status = "日历待核实"
            return

        active = clock.session(m) != 0
        # 帧驱动：只有共享快照真的换了才重跑策略，避免同一帧被 12 个体反复算
        fresh = frame_version != self.last_frame_version or not self.decision_runs
        if active and fresh:
            self.last_frame_version = frame_version
            self.decision_runs += 1
            self.status = "交易中"
            started = time.perf_counter()
            bars = self._load_bars()
            perf = store.performance(self.db, cache=self._sizing_reader, seq=self.account.seq)
            observations: list[str] = []
            batch = self._watch_batch = []
            try:
                decisions = self._decide_all(now, day, m, focus, bars, perf, frame, observations)
                self.selection_frame = frame_version
                self.last_decisions = decisions
                decided = time.perf_counter()
                before = self.account.seq
                decision = self._execute_all(now, decisions, frame)
                done = time.perf_counter()
            finally:
                self._watch_batch = None
            if batch:
                try:
                    self._publish_watch(now, frame_version, batch)
                except Exception:
                    # 只读提示失败不能影响已提交的交易、下游心跳或结算。
                    self.log.exception("watch summary unavailable")
            self.timing = dict(self.timing, ts=int(now.timestamp()),
                               decision_ms=round((decided - started) * 1000, 2))
            if self.account.seq > before:
                self.timing = dict(self.timing, filled=int(now.timestamp()),
                                   fill_ms=round((done - decided) * 1000, 2))
            kept = self.retained[1]
            if kept:
                summary = " ｜ ".join(f"{code} {note}" for code, note in kept.items())
                if decisions:
                    decision.detail = (summary + " ｜ " + decision.detail)[:360]
                else:
                    decision.thought = summary[:240]
            elif not decisions and observations:
                decision.thought = " ｜ ".join(observations)[:240]
            self.last_decision = decision
        elif active:
            self.status = "待新帧"
            decision = Decision("观望", "", "等待新行情",
                                "沿用上一帧", "行情帧未更新，跳过重复计算")
        else:
            decision = Decision("观望", "", f"{clock.phase(now, is_day)}",
                                "非交易时段", "无新信号")

        # 心跳附加上「本轮选股范围」，让巡检能看见个体到底扫了多少票
        decision.detail = (decision.detail + " · " if decision.detail else "") + \
                          f"扫描范围 {self.focus_size}/{self.frame_size}"

        if m >= CLOSE_SETTLE and store.meta(self.db, "settled") != day:
            with self.db:
                store.save_day(self.db, day, self.account, frame, cache=self._sizing_reader)
                store.put(self.db, "settled", day)
                store.save(self.db, self.account)
            # 收盘后单独保存一次，意外退出时仍能从上个交易日的文件恢复。
            self._save_watchlist()

        if REVIEW_ENABLED and m >= REVIEW_MINUTE and store.meta(self.db, "reviewed") != day:
            self._review(day)

        self._maybe_heartbeat(now, frame, clock.phase(now, is_day), decision, is_day)
        self.cycles += 1

    def _decide_all(self, now, day, m, focus, bars, perf, frame,
                    observations: list[str] | None = None) -> list[Decision]:
        """逐仓评估出场，按同帧开仓排名复核可延持的卖单，再为空位选股。

        复选只决定是否保留原仓。新仓仍按候选强度和已平仓历史决定金额，
        超额候选只备案。止损、硬到期和计划内做 T 不参与复选。
        """
        out: list[Decision] = []
        # ① 逐仓出场：对当前每个持仓单独跑一次策略
        for code, pos in list(self.account.positions.items()):
            ctx = self._context(now, day, m, focus, bars, perf, view=code, entry_only=False)
            d = self.strategy.decide(ctx)
            if d.action in ("买入", "卖出"):
                d.code_tag = code
                out.append(d)
            elif observations is not None and (d.reason or d.thought):
                observations.append(f"{code} {d.reason} {d.thought}".strip())
        # 先解决同一标的同时触发普通卖出和重新入选的冲突，再发布真实意图。
        policy = self._entry_plan(frame)
        kept = {}
        if any(d.review_entry for d in out):
            ctx = self._context(now, day, m, focus, bars, perf, entry_only=True)
            kept = reselected(self.strategy, ctx, out, policy["limit"])
            out = [d for d in out if not (d.review_entry and d.code in kept)]
        self.retained = (self.last_frame_version, kept)
        # ② 入场：按空位循环选股，已持仓 + 本帧已选标的都从候选池剔除。
        #    每轮重新调用策略、重新排序，选出当前最优的一只；策略观望即停。
        #    v1.8：每轮买入候选同步沉淀到当日备案池（只读记录，不改变 decisions）；
        #    即使满仓（room=0）也扫描一次用于备案，做到「持续选股、择优备用」。
        room = policy["room"]
        picked: set[str] = set(self.account.positions)
        rounds = max(1, MAX_POSITIONS - len(picked)) if room and (policy["available"] or out) else 1
        if self.spec.strategy == "full_board":
            rounds = 1
        rank = 0
        unquoted = None
        for i in range(rounds + 1):
            # 无卖一的首个候选只备案，再从有报价的集合补一轮，不能挤掉最后的空位。
            if i == rounds and (not unquoted or rank >= room or not policy["available"]):
                break
            free = {c: q for c, q in focus.items()
                    if c not in picked and (unquoted is None or q.ask > 0)}
            if not free:
                break
            ctx = self._context(now, day, m, free, bars, perf, entry_only=True)
            d = self.strategy.decide(ctx)
            if d.action == "买入" and d.code:
                # 备案记录：候选入池，与是否实际买入无关
                q = free.get(d.code) or frame.get(d.code)
                d.strength = sizing_signal.strength(self.spec.strategy, ctx, d.code)
                if q and q.ask > 0:
                    rank += 1
                    d.rank = rank
                else:
                    d.rank = 0
                    unquoted = unquoted or d
                self._watchlist_add(d, q, m)
                if i == 0 and not room and self._watch_batch is not None:
                    self._watch_batch.append((d, None))
                if 1 <= d.rank <= room:
                    out.append(d)
                elif not d.rank:
                    if observations is not None:
                        observations.append(f"{d.code} 无卖一报价，仅备案")
                elif observations is not None:
                    observations.insert(0, f"新仓上限 {policy['limit']} 只，{d.code} 仅列入候选")
                picked.add(d.code)           # 同帧不再重复选同一只
            elif d.action == "卖出":
                if i < room:
                    out.append(d)            # 入场轮正常不出卖出；兼容并跳出
                break
            else:
                if observations is not None and (d.thought or d.reason):
                    observations.insert(0, d.thought or d.reason)
                break                        # 观望：候选里再无合格标的，保持闲置
        if room and not rank and unquoted and self._watch_batch is not None:
            self._watch_batch.append((unquoted, None))
        return out

    def _context(self, now, day, m, focus, bars, perf, view="", entry_only=False) -> Context:
        return Context(now=now, day=day, m=m, quotes=focus,
                       account=self.account, bars=bars,
                       params=self.strategy.params, performance=perf,
                       seq=self.decision_runs, view=view, entry_only=entry_only,
                       prior_days=self._prior_days)

    def _execute_all(self, now: datetime, decisions: list[Decision], frame: dict) -> Decision:
        """仍按先卖后买撮合。心跳只使用已入账的成交，策略信号单列为依据。"""
        fills: list[Fill] = []
        rejected: dict[str, list[str]] = {}
        # 先卖出，再完成已有仓位的回补，最后按策略原顺序处理新开仓。
        orders = [d for d in decisions if d.action in ("卖出", "买入")]
        for d in sorted(orders, key=lambda d: 0 if d.action == "卖出" else
                        1 if isinstance(d, TrendOrder) else 2):
            result = self._execute_one(now, d, frame)
            if self._watch_batch is not None:
                self._watch_batch.append((d, result))
            if isinstance(result, Fill):
                fills.append(result)
            else:
                rejected.setdefault(result, []).append(d.code or "未知标的")
        if not fills and not rejected:
            return Decision("观望", "", "无决策", "等待", "逐仓评估后无动作")
        action, text = store.fill_summary(fills) if fills else ("未成交", "")
        if rejected:
            if fills:
                action = "部分成交"
            reasons = [f"{'、'.join(codes)} 未成交（{reason}）"
                       for reason, codes in rejected.items()]
            text = " ｜ ".join(filter(None, [text, *reasons]))
        basis = " ｜ ".join(d.thought or d.reason for d in decisions if d.thought or d.reason)
        return Decision(action, fills[0].code if fills else "", text, "执行结果", text,
                        f"策略依据 · {basis[:200]}" if basis else "")

    def _execute_one(self, now: datetime, d: Decision, frame: dict) -> Fill | str:
        q = frame.get(d.code)
        if not q:
            return "缺少报价"
        if q.kind != ("etf" if self.t0 else "stock"):
            return "市场类型不符"
        trend = isinstance(d, TrendOrder)
        if trend and not isinstance(self.strategy, TrendT):
            return "做T指令与策略不符"
        if trend:
            self.strategy.expire(now.date().isoformat(), clock.minute(now))
        # 做 T 与单票全仓都在写入并提交后再发布持仓，避免回滚后出现虚假成交。
        hft = isinstance(self.strategy, EtfHft)
        single = self.spec.strategy == "full_board"
        account = deepcopy(self.account) if trend or hft or single else self.account
        with self.db:
            if d.action == "买入":
                if hft:
                    wait = self.strategy.cooldown_left(d.code, now)
                    if wait:
                        return f"该 ETF 清仓后还需等待 {wait} 秒"
                held = d.code in account.positions
                options = {}
                if trend:
                    pending = self.strategy.t_open.get(d.code)
                    if not held or not pending:
                        return "无待回补持仓"
                    options["qty_limit"] = min(d.qty_limit, pending[1])
                    blocked = self.strategy.cover_block(account, q, now, options["qty_limit"])
                    if blocked:
                        return blocked
                    budget = account.cash
                else:
                    if held:
                        return "已持有，不重复开仓"
                    # 本帧的卖出、回补和前几笔开仓都会改变可用资金及持仓数量。
                    policy = self._entry_plan(frame, d.code, d.strength, d.rank)
                    if not policy["room"]:
                        return f"已达新仓上限 {policy['limit']} 只"
                    budget = policy["budget"]
                    if not budget:
                        return "现金未超过预留目标，新仓预算 0.00 元"
                    d.thought = (f"{d.code} 强度 {d.strength}/100 · 调整胜率 {policy['adjusted_bp']/100:.2f}% · "
                                 f"新仓预算 {budget/100:,.2f} 元 · {d.thought or d.reason}")
                reason = d.reason
                if not trend:
                    reason += (f" · 开仓强度 {d.strength}/100 · 第{policy['rank']}顺位"
                               f" · 目标 {policy['weight_bp']/100:.2f}%")
                    effect = policy.get("environment")
                    if effect and (effect["state"] == "live" or effect.get("opening_used")):
                        source = "ETF 池" if self.t0 else "大盘"
                        note = f"{source} {effect['market_bp']/100:+.2f}%"
                        if effect.get("opening_used"):
                            note += f" · 竞价 {effect['opening_bp']/100:+.2f}%"
                        reason += f" · 原目标 {effect['base_weight_bp']/100:.2f}% · {note}"
                        d.thought = f"{note} · {d.thought}"
                f = account.buy(now, q, reason, self.strategy.name, budget=budget,
                                allow_add=trend, stamp_exempt=self.t0, **options)
                if not f:
                    if not trend and len(account.positions) >= MAX_POSITIONS:
                        return "已满仓，无可用仓位预算"
                    if q.ask <= 0:
                        return "无卖一报价"
                    if not q.valid(now):
                        return "报价已过期或无效"
                    if account.max_position_qty(q.ask, budget) < LOT:
                        return f"单仓预算 {budget / 100:.2f} 元，含费用不足一手"
                    return "可用资金不足"
                label = "加仓" if held else "买入"
            elif d.action == "卖出":
                position = account.positions.get(d.code)
                if not position:
                    return "无该标的持仓"
                options = {}
                if trend:
                    if d.code in self.strategy.t_open and not d.exit_base:
                        return "已减仓，等待回补"
                    available = self.strategy.available(d.code, now.date().isoformat(), position.qty)
                    options = dict(fraction=d.fraction, qty_limit=min(d.qty_limit, available))
                f = account.sell(now, q, d.reason, t0=self.t0, stamp_exempt=self.t0, **options)
                if not f:
                    if not self.t0 and not position.sellable(now.date().isoformat()):
                        return "T+1 当日不可卖"
                    if q.bid <= 0:
                        return "无买一报价"
                    if not q.valid(now):
                        return "报价已过期或无效"
                    return "可卖数量不足一手"
                label = "卖出"
            else:
                return "无交易指令"
            store.write_fill(self.db, f)
            store.save(self.db, account)
        if isinstance(self.strategy, TrendT):
            self.account = account
            self.strategy.on_fill(f)
        elif hft or single:
            self.account = account
            if hft and f.side == "卖出" and f.code not in account.positions:
                self.strategy.record_exit(f.code, f.ts)
        self.status = f"{label} {d.code}"
        return f

    def _maybe_heartbeat(self, now: datetime, frame: dict, theme: str, d: Decision,
                         is_day: bool | None = None) -> None:
        # 有成交的轮次立即写回报；普通心跳 30 秒一桶，资金曲线仍每分钟一次。
        bucket = int(now.timestamp()) // HEARTBEAT_SECONDS
        filled = d.action in ("买入", "卖出", "部分成交", "买卖成交")
        if not filled and bucket == self.last_heartbeat_bucket:
            return
        self.last_heartbeat_bucket = bucket
        mi = clock.minute(now)
        with self.db:
            store.log_heartbeat(self.db, int(now.timestamp()), now.date().isoformat(), mi,
                                self.cycles, theme or d.theme, d.thought or d.reason,
                                d.action, self.account, frame, d.detail, verified=True)
            if mi != self.last_curve_minute:
                self.last_curve_minute = mi
                # 15:00 之后只记心跳和日结，不再用盘后估值回填最后一分钟。
                if is_day is True and 540 <= mi <= 900:
                    store.save_curve(self.db, now.date().isoformat(), mi,
                                     self.account.marked_equity(frame))
                # v1.9：交易日盘中按分钟 upsert 当日行。此前 days 表只有 15:01
                # 结算才写，导致 daily_pnl/performance/monthly_pnl 盘中全部滞后一天。
                # 与收盘 save_day 同口径（marked_equity - base），只覆盖当日行；
                # 非交易日不写，避免污染 performance().days 的交易日计数。
                day = now.date().isoformat()
                # 收盘结算后只追加心跳。盘后重启不改写历史结算或交易笔数。
                if is_day is True and store.meta(self.db, "settled") != day:
                    store.save_day(self.db, day, self.account, frame, cache=self._sizing_reader)
        # 只在事务提交完成后更新观测时间，守护线程不需要查询账本。
        self.last_heartbeat_at = time.monotonic()

    def _review(self, day: str) -> None:
        """同日复盘只提交一次。参数、笔记、完成标记同一事务生效。"""
        # 先取得本个体的写锁，再核对完成标记。建事务失败时不回滚调用方的写入。
        self.db.execute("BEGIN IMMEDIATE")
        with self.db:
            if (store.meta(self.db, "reviewed") or "") >= day:
                return
            if self.db.execute("SELECT 1 FROM reviews WHERE day=? AND agent_id=?",
                               (day, self.spec.id)).fetchone():
                # 旧版先交参数和笔记，最后才标记。中途退出时只补标记。
                store.put(self.db, "reviewed", day)
                return
            perf = store.performance(self.db, cache=self._sizing_reader,
                                     seq=self.account.seq, through=day)
            # 部分策略会在 tune 内修改自身。失败时运行参数和未完成的做 T 状态都应保持。
            new_params, tuning = deepcopy(self.strategy).tune(perf)
            report = self._compose_report(day, perf, tuning)
            store.put(self.db, "params", new_params)
            store.save_review(self.db, dict(
                ts=int(clock.clock().timestamp()), day=day, agent_id=self.spec.id,
                wins=perf["wins"], losses=perf["losses"], win_rate=perf["win_rate"],
                pnl=perf["pnl"], max_dd_bp=perf["max_dd_bp"],
                summary=reporting.review_summary(perf),
                tuning=tuning, report=report))
            store.put(self.db, "reviewed", day)
        self.strategy.params = new_params
        self.log.info("review saved: %s", tuning)

    def _compose_report(self, day: str, perf: dict, tuning: str) -> str:
        trades = reporting.history(self.db, cache=self._sizing_reader, seq=self.account.seq)
        header = [f"# {self.spec.name} · {day} 复盘",
                  f"- 策略　{self.strategy.name}（{self.spec.strategy}）",
                  f"- 制度　{'ETF T+0 · 免印花税' if self.t0 else '±10% 主板 T+1'}",
                  f"- 本轮行情视野　扫描范围 {self.focus_size} / 可见标的 {self.frame_size}"]
        return reporting.review_report(header, perf, tuning, trades, day)

    def snapshot(self, *, published=None) -> dict:
        """给主体看的只读快照。用独立只读连接，不触碰个体线程的 SQLite 对象。"""
        if not self.db_path.exists():
            return dict(id=self.spec.id, name=self.spec.name, strategy=self.spec.strategy,
                        avatar=self.spec.avatar, color=self.spec.color, note=self.spec.note,
                        status="未初始化", error=self.last_error, equity=0, cash=0, positions=0,
                        position_value=0, fill_seq=0,
                        day_pnl=0, base=0, day_pnl_settled=0, day_settled="",
                        months={}, curve=[], heartbeat=[], reviews=[],
                        performance=dict(trades=0, wins=0, losses=0, win_rate=0.0,
                                         pnl=0, max_dd_bp=0, days=0), params={},
                        market=self.market_kind, focus_size=0, frame_size=0,
                        decision_runs=0, frame_version=0)
        with self.report_pool.transaction(self.db_path) as ro:
            if published is None:
                return self.read_snapshot(ro, self.quotes.last, overview=True)
            frame, version, stamp = published
            row = self.read_snapshot(ro, frame, overview=True, frame_version=version)
            row["valuation_ts"] = stamp
            return row

    def read_snapshot(self, ro, frame, *, records=False, overview=False, selection=False,
                      frame_version=None, rules=False) -> dict:
        """与个体明细共用一个只读事务、一帧行情，防止展示到成交前后的两份账本。"""
        now = clock.clock()
        today = now.date().isoformat()
        raw = store.meta(ro, "account", {})
        acct = Account.restore(raw) if raw else None
        detail = not (records or selection or rules or overview)
        hb = store.recent_heartbeat(ro, 60 if detail else 5)
        notes = store.review_rows(ro, 7 if records or rules else 3)
        curve = store.report_curve(ro, today, full=overview or detail)
        equity = acct.marked_equity(frame) if acct else 0
        report = self._report_reader.read(ro, acct, equity, today, curve,
                                          records=records, overview=overview, reviews=notes)
        review = report.pop("reviews")
        history = report.pop("sizing_history")
        if overview:
            report["holdings"] = {c: p.name for c, p in acct.positions.items()} if acct else {}
        else:
            report["_account"] = raw
        if detail:
            report["recent_heartbeat"] = hb
        if acct and (overview or detail):
            from .insights import position_report
            report["_profile"] = position_report(ro, acct, frame, self.spec.strategy,
                                                   self.strategy.params)
        if records or rules:
            report["reviews_full"] = review
        if selection:
            report["_sizing_history"] = history
        if acct:
            is_trend = self.spec.strategy == "trend_t"
            cover = 0
            if is_trend and acct.positions and clock.minute(now) < 900:
                key = acct.seq, today
                cached = getattr(self, "_report_cover", None)
                if cached is None or cached[0] != key:
                    view = TrendT()
                    self._restore_trend(ro, acct, view)
                    view.expire(today)
                    cached = self._report_cover = (key, view.cover_reserve())
                cover = cached[1]
            environment = self._environment(frame, now)
            if selection:
                report["_entry_view"] = environment
            report["sizing"] = sizing.plan(history, equity, acct.cash, len(acct.positions),
                                           strategy=sizing.profile(self.spec.strategy, self.strategy.params),
                                           trend=is_trend, cover=cover, environment=environment)
        return dict(id=self.spec.id, name=self.spec.name, strategy=self.strategy.name,
                    strategy_key=self.spec.strategy, strategy_version=self.strategy.version,
                    avatar=self.spec.avatar,
                    color=self.spec.color, note=self.spec.note,
                    status=self.status, error=self.last_error,
                    equity=equity, cash=acct.cash if acct else 0,
                    position_value=equity - acct.cash if acct else 0,
                    positions=len(acct.positions) if acct else 0,
                    curve=curve, heartbeat=hb[:5], reviews=review[:3],
                    fill_seq=acct.seq if acct else 0,
                    params=self.strategy.params, **report,
                    market=self.market_kind, market_label="ETF T+0" if self.t0 else "主板 T+1",
                    focus_size=self.focus_size, frame_size=self.frame_size,
                    decision_runs=self.decision_runs,
                    frame_version=self.quotes.version() if frame_version is None else frame_version)
