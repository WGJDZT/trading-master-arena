"""股市基咪斗：只读聚合所有个体的盈亏、胜率、心跳、成交流水与复盘笔记。

主体不持有账户、不下单、不修改个体账本。个体之间由独立 SQLite 文件物理隔离。
上位机所需的一切数据都由本层聚合后经 HTTP 只读输出 —— 巡查只读，绝不打扰员工。
"""
from __future__ import annotations

import csv
import io
import threading
import time
from contextlib import closing

from . import clock, databank, market, reporting, sizing, store, universe
from .agent import Agent
from .config import (BARS_COVERAGE, FOCUS_TOP, HEARTBEAT_SECONDS, INITIAL_CENTS,
                     LIMIT_BP, MAX_POSITIONS, STOCK_POOL, TICK_SECONDS, URL)
from .strategies import describe, param_label

VERSION = "1.38"
REFRESH_MS = 4.0               # 上位机巡检间隔（秒），与 web/app.js 保持一致

# 排名行只需要这些字段。v1.2 把 4 份「完整个体快照」塞进 rankings，
# 每份都带当日资金曲线/心跳/复盘全文，占一次概览响应的 3/4。
RANK_FIELDS = ("id", "name", "strategy", "strategy_key", "avatar", "color",
               "equity", "day_pnl", "months", "performance", "score",
               "market", "market_label", "focus_size", "frame_size", "rank")


def score_of(snap: dict) -> dict:
    """综合竞赛积分：收益为主，胜率加成、回撤惩罚、样本量置信度打折。

    纯函数、只读快照，便于单测与复盘。设计取向是「不奖励一把梭的运气」：
      score = (收益率bp×0.1 + (胜率-50)×0.3 - 回撤bp×0.02) × 置信度
      置信度 = min(1, 0.4 + 0.15×完整配对交易数)，至少 4 笔才拿满分。
    """
    perf = snap.get("performance") or {}
    ret_bp = round((snap.get("equity", 0) - INITIAL_CENTS) * 10000 / INITIAL_CENTS)
    win = float(perf.get("win_rate") or 0)
    dd = int(perf.get("max_dd_bp") or 0)
    trades = int(perf.get("trades") or 0)
    conf = min(1.0, 0.4 + 0.15 * trades)
    win_pt = (win - 50) * 0.3 if trades else 0.0   # 无交易不因「0% 胜率」倒扣分
    raw = ret_bp * 0.1 + win_pt - dd * 0.02
    return dict(score=round(raw * conf, 1), ret_bp=ret_bp,
                confidence=round(conf, 2),
                parts=dict(return_pt=round(ret_bp * 0.1, 1),
                           win_pt=round(win_pt, 1),
                           drawdown_pt=round(-dd * 0.02, 1)))


class Master:
    def __init__(self, agents: list[Agent], quote_cache, started: float | None = None):
        self.agents = agents
        self.quote_cache = quote_cache
        self.greedy = None  # 独立模拟线程整份替换，不放入 agents、排名和复盘
        self.started = started or time.time()
        self.created_at = time.monotonic()
        self.last_watch_at = 0.0
        self.lock = threading.RLock()
        self._snapshot_lock = threading.Lock()
        # 一次性发布整组 (日期与行情帧, 个体状态, 上次全量完成时间, 行)。
        self._snap_cache = None
        # 帧级缓存：市场温度/全市场明细完全由同一帧共享快照推导，
        # 帧 20 秒才换一次，4 秒巡检没必要重复排序 3000+ 只。
        self._frame_key: tuple | None = None
        self._market_cache: dict | None = None
        self._universe_cache: dict | None = None
        self._universe_key: tuple | None = None
        self._candidate_cache = None
        self.diag: dict = dict(watchdog=dict(enabled=True, restarts=0, alive=0,
                                             total=0, last_error="", last_restart=0),
                               ledger_check=None)   # 由 app.py 看门狗写入，主体只读展示

    def set_read_reuse(self, enabled: bool):
        """由 HTTP 服务在启动和关闭时管理只读连接，离线调用默认随用随关。"""
        for agent in self.agents:
            pool = getattr(agent, "report_pool", None)
            if pool is not None:
                pool.enable(enabled)

    def _db_status(self) -> dict:
        """只读维护线程已发布的状态，页面请求不再扫描日线库。"""
        return databank.published_status()

    def _uni_status(self) -> dict:
        return universe.published_status()

    def _frame_version(self) -> tuple:
        q = self.quote_cache.status()
        return (q.get("frame_version", q.get("rounds", 0)), q.get("ts", 0),
                len(STOCK_POOL), self._db_status().get("updated", 0))

    # ---------- 基础聚合 ----------
    @staticmethod
    def _report_key(a):
        # 成交序号在非做 T 策略中可能早于提交递增，HTTP 层还需核实实读序号。
        return (id(a), getattr(getattr(a, "account", None), "seq", None),
                getattr(a, "status", ""), getattr(a, "last_error", ""),
                getattr(a, "decision_runs", 0), getattr(a, "timing", {}).get("ts"),
                id(getattr(getattr(a, "strategy", None), "params", None)),
                getattr(a, "focus_size", 0), getattr(a, "frame_size", 0),
                getattr(a, "last_heartbeat_at", 0))

    def dashboard_key(self, route):
        """只读已发布标量。日期、个体实例或成交变化后，不再向请求提供上一份持仓。"""
        agent_id, tab = route
        agents = tuple(a for a in self.agents if not agent_id or a.spec.id == agent_id)
        if not agents:
            raise KeyError(agent_id)
        now = clock.clock()
        keys = tuple(self._report_key(a) for a in agents)
        scope = (now.date(), tuple((a.spec.id, k[0], k[1]) for a, k in zip(agents, keys)))
        updates = (keys, self.quote_cache.published_frame()[1:], len(STOCK_POOL),
                   self._db_status().get("updated", 0))
        if not agent_id:
            is_day, source = clock.cached_calendar_day(now.date())
            updates += (clock.phase(now, is_day), is_day, source, self.readiness(now, is_day),
                        self.quote_cache.fails, dict(self.diag["watchdog"]),
                        self.diag.get("ledger_check"), self.diag.get("ledger_backup"),
                        id(self.greedy))
        elif tab in ("selection", "overview"):
            # 同一只再次入选也会改变排序、理由和入选价，数量不一定变化。
            updates += (agents[0].watchlist_revision,)
        return scope, updates

    def _snapshot_inputs(self):
        now = clock.clock()
        agents = tuple(self.agents)
        get_frame = getattr(self.quote_cache, "published_frame", None)
        published = get_frame() if get_frame else None
        frame = (now.date(), published[1:] if published else None)
        # 仅取已发布的标量。持仓与成交内容仍从同一份只读账本快照取得。
        keys = tuple(self._report_key(a) for a in agents)
        return agents, published, frame, keys, clock.minute(now) >= 900

    def _snapshot_rows(self, ttl):
        if not self._snapshot_lock.acquire(blocking=False):
            # 盘后另一请求正在刷新时，只有心跳变化或定时刷新可短暂沿用上一整组。
            # 个体重启、成交、状态或行情有变时必须等待新组，避免新旧账面混合。
            if ttl is None and self._snap_cache is not None:
                _, _, frame, keys, after_close = self._snapshot_inputs()
                old_frame, previous, completed, rows = self._snap_cache
                if (after_close and frame == old_frame and time.monotonic() - completed < 20
                        and len(keys) == len(previous)
                        and all(k[:-1] == p[:-1] for k, p in zip(keys, previous))):
                    return rows
            self._snapshot_lock.acquire()
        try:
            agents, published, frame, keys, after_close = self._snapshot_inputs()
            if ttl is None:
                ttl = 15.0 if after_close else 1.2
            cached = self._snap_cache
            reuse = (cached is not None and frame == cached[0] and len(agents) == len(cached[1])
                     and time.monotonic() - cached[2] < ttl)
            if reuse and keys == cached[1]:
                return cached[3]
            kwargs = {"published": published} if published else {}
            rows = []
            markers = list(keys)
            for i, agent in enumerate(agents):
                if reuse and keys[i] == cached[1][i]:
                    rows.append(cached[3][i])
                    continue
                row = agent.snapshot(**kwargs)
                row["score"] = score_of(row)["score"]
                rows.append(row)
                # 成交序号可能先于事务提交递增，不能把旧账本标成已含新成交。
                if keys[i][1] is not None and row.get("fill_seq", keys[i][1]) != keys[i][1]:
                    markers[i] = (keys[i][0], row["fill_seq"], *keys[i][2:])
            # 部分刷新不能延长其余个体的寿命。全量刷新从读完时开始计时。
            completed = cached[2] if reuse else time.monotonic()
            self._snap_cache = (frame, tuple(markers), completed, rows)
            return rows
        finally:
            self._snapshot_lock.release()

    def snapshots(self, ttl: float | None = None, *, include_fills: bool = False) -> list[dict]:
        """并发巡检共享一组只读结果，显式 ttl=0 可强制重新读取。"""
        rows = [dict(a) for a in self._snapshot_rows(ttl)]
        if not include_fills:
            for row in rows:
                row.pop("_recent_fills", None)
                row.pop("_profile", None)
        return rows

    def ranking(self, period: str = "day", *, rows=None) -> list[dict]:
        """period: day / month / total / win / score。返回精简行，不含曲线与流水。"""
        snaps = self.snapshots() if rows is None else list(rows)
        month = clock.clock().date().isoformat()[:7]

        def metric(a):
            if period == "day":
                return a["day_pnl"]
            if period == "month":
                return a["months"].get(month, 0)
            if period == "win":
                perf = a["performance"]
                return perf["win_rate"] if perf["trades"] else None
            if period == "score":
                return a["score"]
            return a["equity"] - INITIAL_CENTS

        def order(a):
            value = metric(a)
            samples = a["performance"]["trades"] if period in ("score", "win") else 0
            return (value is not None, value or 0, samples)

        snaps.sort(key=order, reverse=True)
        out = []
        for i, a in enumerate(snaps, 1):
            row = {k: a[k] for k in RANK_FIELDS if k in a}
            value = row["period_value"] = metric(a)
            row["rank"] = None if value is None else (
                out[-1]["rank"] if out and out[-1]["period_value"] == value else i)
            if period == "score":
                row["score_detail"] = score_of(a)
            out.append(row)
        return out

    def heartbeat_stream(self, limit: int = 60, *, snapshots=None) -> list[dict]:
        """聚合个体每分钟心跳，按时间倒序，供主体实时观察思考。"""
        rows = []
        for a in self.snapshots() if snapshots is None else snapshots:
            for h in a["heartbeat"]:
                row = dict(h)
                row.update(agent_id=a["id"], agent_name=a["name"],
                           avatar=a["avatar"], color=a["color"])
                rows.append(row)
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return rows[:limit]

    def review_notes(self, limit: int = 30, *, snapshots=None) -> list[dict]:
        rows = []
        for a in self.snapshots() if snapshots is None else snapshots:
            for r in a["reviews"]:
                row = dict(r)
                row.update(agent_id=a["id"], agent_name=a["name"],
                           avatar=a["avatar"], color=a["color"])
                rows.append(row)
        rows.sort(key=lambda r: r["ts"], reverse=True)
        return rows[:limit]

    # ---------- 上位机数据面 ----------
    def _each_db(self, fn, agent_id=None):
        """对每个个体用独立只读连接执行一次查询；异常隔离，绝不影响主体。"""
        out = []
        for a in self.agents:
            if agent_id and a.spec.id != agent_id:
                continue
            if not a.db_path.exists():
                continue
            try:
                with closing(store.connect(a.db_path, True)) as db:
                    out.append((a, fn(db)))
            except Exception:
                continue
        return out

    def recent_fills(self, limit: int = 40, agent_id: str | None = None) -> list[dict]:
        rows = []
        for a, recs in self._each_db(lambda db: reporting.recent_fills(db, max(0, limit)), agent_id):
            for r in recs:
                r.update(agent_id=a.spec.id, agent_name=a.spec.name,
                         avatar=a.spec.avatar, color=a.spec.color)
                rows.append(r)
        rows.sort(key=lambda r: (r["ts"], r["id"]), reverse=True)
        return rows[:limit]

    def all_fills(self, agent_id: str | None = None) -> list[dict]:
        rows = []
        for a, recs in self._each_db(reporting.all_fills, agent_id):
            for r in recs:
                r.update(agent_id=a.spec.id, agent_name=a.spec.name)
                rows.append(r)
        rows.sort(key=lambda r: (r["ts"], r["id"]))
        return rows

    def ledgers_check(self, agent_id: str | None = None) -> dict:
        """逐笔复算核对所有个体账本（只读）。"""
        details = []
        for a in self.agents:
            if agent_id and a.spec.id != agent_id:
                continue
            if not a.db_path.exists():
                continue
            try:
                with closing(store.connect(a.db_path, True)) as db:
                    db.execute("BEGIN")
                    store.verify(db)
                details.append(dict(id=a.spec.id, name=a.spec.name, ok=True, msg="账实相符"))
            except Exception as exc:
                details.append(dict(id=a.spec.id, name=a.spec.name, ok=False,
                                    msg=f"{type(exc).__name__}: {exc}"))
        return dict(checked=len(details), ok=sum(1 for d in details if d["ok"]),
                    details=details, ts=int(clock.clock().timestamp()))

    def market_state(self) -> dict:
        """从一帧全市场共享快照计算市场温度：涨跌家数、涨跌停、领涨领跌、分布。"""
        key = self._frame_version()
        with self.lock:
            if self._market_cache is not None and self._frame_key == key:
                out = dict(self._market_cache)
                out["quote_fails"] = self.quote_cache.fails
                return out
        qs = [q for q in self.quote_cache.last.values() if q.kind == "stock" and q.prev > 0]
        scored = []
        for q in qs:
            chg = (q.last / q.prev - 1) * 10000
            scored.append(dict(code=q.code, name=q.name, last=q.last, prev=q.prev,
                               chg_bp=round(chg), amount=q.amount,
                               turnover_bp=q.turnover_bp,
                               limit_up=q.at_limit_up, limit_down=q.at_limit_down))
        scored.sort(key=lambda x: x["chg_bp"], reverse=True)
        by_amount = sorted(scored, key=lambda x: x["amount"], reverse=True)[:8]
        up = sum(1 for s in scored if s["chg_bp"] > 0)
        down = sum(1 for s in scored if s["chg_bp"] < 0)
        flat = len(scored) - up - down
        total = max(1, len(scored))
        # 涨跌幅分布直方图（每 2% 一档，-10%~+10%）
        hist = [0] * 11
        for s in scored:
            idx = max(0, min(10, (s["chg_bp"] + 1000) // 200))
            hist[idx] += 1
        out = dict(count=len(scored), pool=len(STOCK_POOL),
                   advance=up, decline=down, flat=flat,
                   limit_up=sum(1 for s in scored if s["limit_up"]),
                   limit_down=sum(1 for s in scored if s["limit_down"]),
                   avg_chg_bp=round(sum(s["chg_bp"] for s in scored) / total),
                   breadth=round(up / total * 100, 1),
                   histogram=hist, amount_top=by_amount,
                   limit_up_list=[s for s in scored if s["limit_up"]][:8],
                   quote_ts=int(self.quote_cache.wall),
                   quote_fails=self.quote_cache.fails,
                   leaders=scored[:6], laggards=list(reversed(scored[-6:])))
        with self.lock:
            self._market_cache, self._frame_key = out, key
        return dict(out)

    def universe_state(self, top: int = 30) -> dict:
        """全市场池与分层覆盖状态；top 为按成交额排序的活跃标的明细。"""
        key = (self._frame_version(), top)
        with self.lock:
            if self._universe_cache is not None and self._universe_key == key:
                return dict(self._universe_cache)
        qs = [q for q in self.quote_cache.last.values() if q.kind == "stock"]
        by_amount = sorted(qs, key=lambda q: q.amount, reverse=True)[:top]
        bars = self._db_status()
        out = dict(pool=self._uni_status(), quotes=self.quote_cache.status(),
                   bars=bars,
                   coverage=bars.get("coverage", BARS_COVERAGE),
                   focus_top=FOCUS_TOP,
                   active=[dict(code=q.code, name=q.name, last=q.last,
                                chg_bp=round((q.last / max(1, q.prev) - 1) * 10000),
                                amount=q.amount, turnover_bp=q.turnover_bp)
                           for q in by_amount],
                   etf=dict(count=len(universe.ETF_POOL), pool=universe.ETF_POOL))
        with self.lock:
            self._universe_cache, self._universe_key = out, key
        return dict(out)

    def readiness(self, now, is_day):
        """仅检查内存中的运行信号。异常只提示，不干预下单、持仓或线程。"""
        t = time.monotonic()
        # 睡眠时间不算运行故障。恢复后须等个体和守护线程完成新一轮。
        resumed = getattr(getattr(self, "schedule", None), "resumed", 0.0)
        age = t - max(self.created_at, resumed)
        issues = {}
        wd = self.diag["watchdog"]
        if t - max(self.last_watch_at or self.created_at, resumed) > 60:
            issues["watchdog"] = "守护巡检超过 60 秒未更新"
        if wd["total"] and wd["alive"] < wd["total"]:
            issues["workers"] = f'个体线程仅 {wd["alive"]}/{wd["total"]} 存活'
        pending, blocked, late, errors = [], [], [], []
        for agent in self.agents:
            name = agent.spec.name
            last = getattr(agent, "last_cycle_at", 0)
            heartbeat = getattr(agent, "last_heartbeat_at", 0)
            created = getattr(agent, "created_at", self.created_at)
            if agent.last_error:
                errors.append(name)
            if t - max(last or created, resumed) > 90:
                blocked.append(name)
            elif not last or last < resumed:
                pending.append(name)
            elif is_day is not None and t - max(heartbeat or created, resumed) > 90:
                late.append(name)
        if errors:
            issues["errors"] = "当前异常 · " + "、".join(errors)
        if blocked:
            issues["cycles"] = "运行循环超过 90 秒未完成 · " + "、".join(blocked)
        if late:
            issues["heartbeat"] = "心跳超过 90 秒未更新 · " + "、".join(late)
        if is_day is None and age > 60:
            issues["calendar"] = "交易日历尚未确认"
        active = is_day and 555 <= clock.minute(now) < 900 and not 690 <= clock.minute(now) < 780
        wall = self.quote_cache.wall
        if active and age > 60 and (not wall or now.timestamp() - wall > 90):
            issues["quotes"] = "交易时段超过 90 秒无新行情" if wall else "未收到交易时段行情"
        if self.diag.get("ledger_check"):
            audit = self.diag["ledger_check"]
            if audit["ok"] != audit["checked"]:
                issues["ledger"] = "账本自检未全部通过"
        starting = bool(pending or not self.last_watch_at or self.last_watch_at < resumed
                        or is_day is None or (active and not wall))
        state = "degraded" if issues else "starting" if starting else "ready"
        return dict(state=state, ready=state == "ready", pending=pending, issues=issues)

    def health(self) -> dict:
        now = clock.clock()
        is_day, _ = clock.cached_calendar_day(now.date())
        return dict(service="trading-master", version=VERSION, ok=True,
                    agents=len(self.agents), phase=clock.phase(now, is_day),
                    **self.readiness(now, is_day))

    def brief_status(self) -> dict:
        """详情页只要导航和状态栏，不读取其他个体的账本、排行榜或曲线。"""
        s = self.system_state()
        agents = [dict(id=a.spec.id, name=a.spec.name, strategy=a.strategy.name,
                       color=a.spec.color, avatar=a.spec.avatar, market=a.market_kind,
                       market_label="ETF T+0" if a.t0 else "主板 T+1",
                       strategy_version=getattr(a.strategy, "version", ""),
                       fill_seq=getattr(getattr(a, "account", None), "seq", None),
                       status=a.status, error=a.last_error) for a in self.agents]
        return dict(now=s["now"], phase=s["phase"], system=s, agents=agents,
                    market=dict(count=s["quotes"].get("stock", 0), pool=s["pool"],
                                quote_ts=s["quote_ts"], quote_fails=s["quote_fails"]))

    def system_state(self) -> dict:
        now = clock.clock()
        is_day, source = clock.cached_calendar_day(now.date())
        u = self._uni_status()
        q = self.quote_cache.status()
        return dict(version=VERSION, url=URL, started=int(self.started),
                    uptime=int(time.time() - self.started),
                    now=int(now.timestamp()), month=now.date().isoformat()[:7],
                    phase=clock.phase(now, is_day),
                    is_trading_day=is_day, calendar_source=source,
                    agents=len(self.agents), t0_agents=sum(1 for a in self.agents if a.t0),
                    pool=u.get("count", len(STOCK_POOL)), etf=len(universe.ETF_POOL),
                    limit_bp=LIMIT_BP, initial_cents=INITIAL_CENTS,
                    max_positions=MAX_POSITIONS,
                    auto=True, policy="模拟仓 · 按各自策略分配新仓 · 主板 T+1 和 ETF T+0",
                    universe=u, quotes=q, databank=self._db_status(),
                    cadence=dict(quote=q.get("interval"), quote_trade=q.get("interval_trade"),
                                 quote_pre=q.get("interval_pre"), quote_idle=q.get("interval_idle"),
                                 decision=TICK_SECONDS, heartbeat=HEARTBEAT_SECONDS,
                                 ui=REFRESH_MS),
                    watchdog=dict(self.diag.get("watchdog") or {}),
                    runtime=self.readiness(now, is_day),
                    ledger_check=self.diag.get("ledger_check"),
                    ledger_backup=self.diag.get("ledger_backup"),
                    quote_ts=int(self.quote_cache.wall),
                    quote_fails=self.quote_cache.fails)

    # ---------- 个体巡检详情（纯只读） ----------
    @staticmethod
    def _description(a, d):
        market_rule = (f"{len(universe.ETF_POOL)} 只 ETF · T+0 当日可买卖 · 无涨跌停 · 免印花税"
                       if a.t0 else f"沪深主板 ±10% 个股（{len(STOCK_POOL)} 只）· T+1 · 无杠杆")
        return dict(score=score_of(d), market_rule=market_rule, read_only=True,
                    rules=describe(a.spec.strategy, d.get("params", {}).get("engine")))

    def _profiles(self, rows):
        # 扩展字段与排名在同一份只读事务中取得。切换个体时无需先等第二个请求。
        profiles = {}
        agents = {a.spec.id: a for a in self.agents}
        for row in rows:
            profile = row.pop("_profile", None)
            a = agents.get(row["id"])
            if not profile or a is None:
                continue
            holding = sorted(row["holdings"])
            candidates = dict(frame=row["frame_size"], focus=row["focus_size"],
                              scan_universe=len(universe.ETF_POOL) if a.t0 else len(STOCK_POOL),
                              focus_limit=FOCUS_TOP, top=[], holding=holding)
            profiles[row["id"]] = dict(profile, id=row["id"], fill_seq=row["fill_seq"],
                                       strategy_version=row["strategy_version"],
                                       candidates=candidates, recent_heartbeat=row["heartbeat"],
                                       **self._description(a, row))
        return profiles

    def _candidates(self, agent: Agent, frame: dict, holding: set[str], limit: int = 24) -> dict:
        """扫描范围与市场成交额榜。策略入选名单另从个体的实际决策记录取得。"""
        # QuoteCache 成功时整体替换字典。按对象身份复用全市场排序，
        # 仅对当前个体合并其持仓及限定标的，不改动行情或策略的候选集合。
        cached = self._candidate_cache
        if cached is None or cached[0] is not frame:
            stocks = {c: q for c, q in frame.items() if q.kind == "stock"}
            etfs = {c: q for c, q in frame.items() if q.kind == "etf"}
            active = set(market.active_ranking(stocks, FOCUS_TOP))
            ordered = [sorted(pool.values(), key=lambda q: q.amount, reverse=True)
                       for pool in (stocks, etfs)]
            cached = (frame, stocks, etfs, active, ordered)
            self._candidate_cache = cached
        _, stocks, etfs, active, ordered = cached
        uni = agent.strategy.params.get("universe")
        fixed = {str(c) for c in uni} if isinstance(uni, (list, tuple, set)) else set()
        mine = etfs if agent.t0 else stocks
        keep = mine.keys() if agent.t0 else active | ((holding | fixed) & mine.keys())
        market_top = []
        for q in ordered[int(agent.t0)][:limit]:
            dev = (q.last - q.vwap) * 10000 // max(1, q.vwap)
            market_top.append(dict(
                code=q.code, name=q.name, last=q.last,
                chg_bp=round((q.last / max(1, q.prev) - 1) * 10000),
                amount=q.amount, turnover_bp=q.turnover_bp, vwap_dev_bp=dev,
                limit_up=q.at_limit_up, limit_down=q.at_limit_down,
                holding=q.code in holding, fixed=q.code in fixed))
        bars = self._db_status()
        return dict(scan_universe=len(universe.ETF_POOL) if agent.t0 else len(STOCK_POOL),
                    frame=len(mine), focus=len(keep), focus_limit=FOCUS_TOP,
                    fixed=sorted(fixed), holding=sorted(holding), top=[], market_top=market_top,
                    bars_covered=bars.get("codes", 0),
                    bars_coverage=bars.get("coverage", BARS_COVERAGE))

    @staticmethod
    def _selected(a: Agent, d: dict, holding: set[str], detail: bool) -> None:
        """只读当日累计开仓信号。无入选或跨日时不以公共榜、持仓或成交代替。"""
        watch = a.watchlist_snapshot(limit=100 if detail else 12)
        today = clock.clock().date().isoformat()
        if watch["day"] != today:
            watch = dict(day=today, count=0, top=[], partial=False, since_m=None)
        rows = watch["top"]
        for row in rows:
            row["held"] = row["code"] in holding
        d["candidates"].update(watch)
        if not detail:
            return
        d["candidates"]["previous"] = (a.previous_watchlist_snapshot()
                                        if a.watchlist_day == today else None)
        # 保留原备案接口的前 20 条。预算按本次只读账本估算，不回写信号。
        d["watchlist"] = dict(watch, top=rows[:20])
        history = d.pop("_sizing_history", None)
        environment = d.pop("_entry_view", None)
        if not history or not d.get("sizing"):
            return
        profile = sizing.profile(a.spec.strategy, a.strategy.params)
        for row in rows:
            plan = sizing.plan(history, d["equity"], d["cash"], d["positions"],
                               trend=a.spec.strategy == "trend_t", strategy=profile,
                               strength=row["strength"], rank=row["rank"],
                               cover=d["sizing"]["cover"], code=row["code"], environment=environment)
            effect = plan.get("environment")
            if effect:
                for key in ("base_weight_bp", "base_budget", "market_bp", "opening_bp", "opening_used",
                            "opening_price", "opening_ts", "opening_amount", "opening_volume"):
                    if key in effect:
                        row[key] = effect[key]
            row.update(symbol_trades=plan["symbol_trades"], symbol_wins=plan["symbol_wins"],
                       adjusted_bp=plan["adjusted_bp"],
                       band_wins=plan["band_wins"], band_trades=plan["band_trades"],
                       weight_bp=plan["weight_bp"] if row["rank"] else 0,
                       budget=0 if row["held"] or not row["rank"] else plan["budget"])

    @staticmethod
    def _trim_detail(d: dict, tab: str) -> None:
        """按巡检页当前 tab 裁剪载荷。

        每个 tab 只拿自己要显示的表：传输体积下降，且某个 tab 的数据变化
        不会让其它 tab 的 ETag 失效 ⇒ 304 命中率更高、重绘更少。
        hero 需要的候选统计字段恒定保留，只裁剪候选明细 top。
        """
        tabs = {
            "overview": {"curve", "recent_heartbeat", "positions_detail", "last_error_meta"},
            "rules": {"params_explained", "reviews_full"},
            "selection": set(), "quality": set(),
            "records": {"fills", "round_trips", "days", "reviews_full"},
        }
        if tab not in tabs:
            tab = "overview"
        keep = tabs[tab]
        for k in ("curve", "recent_heartbeat", "positions_detail", "last_error_meta",
                  "params_explained", "reviews_full", "fills", "round_trips", "days"):
            if k not in keep:
                d.pop(k, None)
        c = d.get("candidates") or {}
        top = c.get("top") or []
        c["top"] = top[:12] if tab == "overview" else (top if tab == "selection" else [])
        # 备案池只在选股视野页下发，其它页签裁掉：保持 ETag 互不干扰、载荷最小
        if tab != "selection":
            d.pop("watchlist", None)
            c.pop("market_top", None)
        d["tab"] = tab

    def agent_detail(self, agent_id: str, tab: str = "overview") -> dict:
        """单个体完整档案。全部来自只读连接与共享帧，不调用个体线程任何可变方法。"""
        for a in self.agents:
            if a.spec.id != agent_id:
                continue
            frame, version, _ = self.quote_cache.published_frame()
            # 确保持仓、现金、成交和心跳来自同一份账本。读取失败交给 HTTP 层报错，
            # 避免把瞬时读错渲染成空仓。
            with a.report_pool.transaction(a.db_path) as db:
                # 第一次读取固定 WAL 快照。账户正文由 read_snapshot 一次性解码。
                if not db.execute("SELECT 1 FROM meta WHERE k='account'").fetchone():
                    raise ValueError(f"account not ready: {agent_id}")
                if tab == "records":
                    d = a.read_snapshot(db, frame, records=True)
                elif tab == "selection":
                    d = a.read_snapshot(db, frame, selection=True)
                elif tab in ("rules", "quality"):
                    d = a.read_snapshot(db, frame, rules=True)
                else:
                    d = a.read_snapshot(db, frame)
                raw = d.pop("_account")
                if not raw:
                    raise ValueError(f"account not ready: {agent_id}")
                d["frame_version"] = version
                if tab == "quality":
                    from .insights import quality
                    d["quality"], a._study_cache = quality(
                        db, agent_id, d["reviews_full"], getattr(a, "_study_cache", None), d["fill_seq"])
                if tab not in ("records", "rules", "selection", "quality"):
                    d.update(d.pop("_profile"))
            d.update(self._description(a, d))
            if tab == "rules":
                d["params_explained"] = [
                    dict(key=k, label=param_label(k),
                         value=", ".join(map(str, v)) if isinstance(v, (list, tuple)) else v)
                    for k, v in (d.get("params") or {}).items()]
            holding = set(raw.get("positions", {}))
            d["candidates"] = self._candidates(a, frame, holding, 24 if tab == "selection" else 0)
            if tab not in ("rules", "records", "quality"):
                self._selected(a, d, holding, tab == "selection")
            self._trim_detail(d, tab)
            return d
        return {}

    def export_csv(self, agent_id: str | None = None) -> str:
        cols = ["agent_id", "agent_name", "id", "ts", "day", "code", "name", "side",
                "price", "qty", "amount", "fee", "stamp", "impact", "pnl", "cash",
                "reason", "strategy", "pnl_raw"]
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore", lineterminator="\r\n")
        w.writeheader()
        for r in self.all_fills(agent_id):
            row = dict(r)
            row["ts"] = clock.datetime.fromtimestamp(r["ts"], clock.CN).strftime("%Y-%m-%d %H:%M:%S")
            row["price"] = r["price"] / 1000
            for k in ("amount", "fee", "stamp", "impact", "cash", "pnl", "pnl_raw"):
                if row.get(k) is not None:
                    row[k] = round(r[k] / 100, 2)
            w.writerow(row)
        return "\ufeff" + buf.getvalue()

    def overview(self) -> dict:
        # 一个请求只生成一次账本快照。即使组装排名时缓存到期，所有区域仍同源。
        rows = self.snapshots(include_fills=True)
        profiles = self._profiles(rows)
        fills = []
        for a in rows:
            for fill in a.pop("_recent_fills", ()):
                fills.append(dict(fill, agent_id=a["id"], agent_name=a["name"],
                                  avatar=a["avatar"], color=a["color"]))
        fills.sort(key=lambda r: (r["ts"], r["id"]), reverse=True)
        system = self.system_state()
        return dict(
            now=system["now"],
            phase=system["phase"],
            system=system,
            market=self.market_state(),
            greedy=self.greedy, greedy_history=True,
            agents=rows, profiles=profiles,
            rankings={p: self.ranking(p, rows=rows) for p in ("day","month","win","total","score")},
            heartbeat=self.heartbeat_stream(snapshots=rows),
            reviews=self.review_notes(snapshots=rows),
            fills=fills[:40],
        )
