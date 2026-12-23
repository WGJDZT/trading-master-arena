"""竞技场核心测试：账户、策略、量化、个体隔离、账本核对。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arena import clock, market, store, quant
from arena.account import Account, charges, replay
from arena.config import AgentSpec, INITIAL_CENTS
from arena.strategies import make
from arena.strategies.base import Context
from arena.quant import base as qbase

CN = timezone(timedelta(hours=8))


def quote(code="600519", last=1500000, prev=1490000, bid=1499990,
          ask=1500010, ts=None, name="贵州茅台"):
    now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
    return market.Quote(code=code, ts=ts or int(now.timestamp()), name=name,
                        last=last, prev=prev, opening=last,
                        high=last + 5000, low=last - 5000, bid=bid, ask=ask,
                        bid_size=50000, ask_size=50000, volume=1000000,
                        amount=1500000000, turnover_bp=30)


class TestAccount(unittest.TestCase):
    def test_charges(self):
        c, s, i = charges("买入", 100000)
        self.assertEqual(c, 500)  # 最低佣金 5 元
        self.assertEqual(s, 0)
        c, s, i = charges("卖出", 100000)
        self.assertEqual(s, 100)  # 成交额 1000 元，印花税千一 = 1 元 = 100 分

    def test_full_position_and_t1(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        q = quote()
        s = Account()
        f = s.buy(now, q, "test", "tail")
        self.assertIsNotNone(f)
        self.assertEqual(f.qty % 100, 0)
        self.assertEqual(len(s.positions), 1)
        # 同日不可卖
        self.assertIsNone(s.sell(now, q, "same day"))
        # 次日可卖
        nxt = datetime(2026, 12, 18, 10, 0, tzinfo=CN)
        q2 = market.Quote(**{**q.to_dict(), "ts": int(nxt.timestamp())})
        f2 = s.sell(nxt, q2, "next day")
        self.assertIsNotNone(f2)
        self.assertEqual(len(s.positions), 0)

    def test_replay(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        q = quote()
        s = Account()
        fills = [s.buy(now, q, "b", "tail")]
        nxt = datetime(2026, 12, 18, 10, 0, tzinfo=CN)
        q2 = market.Quote(**{**q.to_dict(), "ts": int(nxt.timestamp())})
        fills.append(s.sell(nxt, q2, "s"))
        cash, pos, realized, cost = replay([f for f in fills if f])
        self.assertEqual(cash, s.cash)
        self.assertEqual(realized, s.realized)
        self.assertEqual(pos, {})


class TestStrategies(unittest.TestCase):
    def test_all_strategies_decide(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        q = quote()
        bars = {c: [dict(day=f"2026-12-{d:02d}", close=1490000 + d*1000,
                         high=1500000, low=1480000, volume=1000000)
                    for d in range(1, 25)] for c in ["600519", "601318"]}
        for name in ("tail_overnight", "low_dig", "dragon_board", "trend_t", "quant"):
            st = make(name, {"engine": "factor_multi"} if name == "quant" else {})
            ctx = Context(now, "2026-12-17", 895, {q.code: q}, Account(), bars,
                          st.params, {"trades": 0, "win_rate": 0, "max_dd_bp": 0})
            d = st.decide(ctx)
            self.assertIn(d.action, ("买入", "卖出", "观望"))
            self.assertIsInstance(d.thought, str)

    def test_tune_changes_params(self):
        st = make("tail_overnight")
        p, note = st.tune(dict(trades=10, win_rate=20, max_dd_bp=500))
        self.assertNotEqual(note, "")
        self.assertIn("target_bp", p)


class TestQuant(unittest.TestCase):
    def test_zscore(self):
        z = qbase.zscore({"a": 1, "b": 2, "c": 3})
        self.assertAlmostEqual(sum(z.values()), 0, places=6)

    def test_engines_return_scores(self):
        bars = {c: [dict(day=f"d{i}", close=1000 + i * 10 + (i % 3) * 5,
                         high=1020 + i * 10, low=990 + i * 10, volume=1000 + i * 10)
                    for i in range(140)] for c in ("600519", "601318")}
        for name in quant.ENGINES:
            out = quant.run(name, bars)
            self.assertIn("600519", out)
            self.assertTrue(all(v >= 0 for v in out.values()), name)


class TestIsolation(unittest.TestCase):
    def test_agents_have_separate_ledgers(self):
        d = tempfile.mkdtemp()
        dba = dbb = None
        try:
            pa, pb = Path(d) / "a.sqlite3", Path(d) / "b.sqlite3"
            dba, dbb = store.connect(pa), store.connect(pb)
            from arena.account import Fill
            fa = Fill(1, 1, "2026-12-17", "600519", "贵州茅台", "买入",
                      1500000, 100, 15000000, 500, 0, 150, None, 0, "x", "tail")
            store.write_fill(dba, fa)
            self.assertEqual(dba.execute("SELECT count(*) FROM fills").fetchone()[0], 1)
            self.assertEqual(dbb.execute("SELECT count(*) FROM fills").fetchone()[0], 0)
        finally:
            if dba: dba.close()
            if dbb: dbb.close()
            import gc, time
            gc.collect()
            for f in Path(d).glob("*"):
                for _ in range(4):
                    try:
                        f.unlink(); break
                    except OSError:
                        time.sleep(0.05)
            try: Path(d).rmdir()
            except OSError: pass


class TestFullMarket(unittest.TestCase):
    """v1.2 新增：全市场制度过滤、ETF T+0 例外、规则说明书完整性。"""
    def test_board_and_st_filter(self):
        from arena.config import tradable
        self.assertTrue(tradable("600519", "贵州茅台"))
        self.assertTrue(tradable("002594", "比亚迪"))
        for code, name in [("600001", "*ST 某某"), ("000001", "退市某某"),
                           ("300750", "宁德时代"), ("688981", "中芯国际"),
                           ("830001", "北交所某某")]:
            self.assertFalse(tradable(code, name), (code, name))

    def test_etf_t0_and_stamp_exempt(self):
        now = datetime(2026, 12, 17, 10, 5, tzinfo=CN)
        base = quote()
        q = market.Quote(**{**base.to_dict(), "code": "513310",
                            "name": "中韩半导体ETF华泰柏瑞", "kind": "etf",
                            "ts": int(now.timestamp())})
        self.assertTrue(q.valid(now))
        self.assertFalse(q.at_limit_up)
        s = Account()
        f = s.buy(now, q, "日内T", "高频做T", stamp_exempt=True)
        self.assertIsNotNone(f)
        self.assertEqual(f.stamp, 0)
        # 个股账户同日不可卖；T+0 个体放行且免印花税
        self.assertIsNone(s.sell(now, q, "same day"))
        f2 = s.sell(now, q, "T+0 平仓", t0=True, stamp_exempt=True)
        self.assertIsNotNone(f2)
        self.assertEqual(f2.stamp, 0)
        self.assertEqual(s.positions, {})

    def test_etf_hft_decides(self):
        now = datetime(2026, 12, 17, 10, 5, tzinfo=CN)
        base = quote()
        q = market.Quote(**{**base.to_dict(), "code": "513310",
                            "name": "中韩半导体ETF华泰柏瑞", "kind": "etf",
                            "ts": int(now.timestamp())})
        st = make("etf_hft")
        ctx = Context(now, "2026-12-17", 605, {q.code: q}, Account(), {},
                      st.params, {})
        self.assertIn(st.decide(ctx).action, ("买入", "卖出", "观望"))

    def test_rules_cover_registry(self):
        from arena.strategies import REGISTRY, RULES
        for key in REGISTRY:
            self.assertIn(key, RULES, key)
            r = RULES[key]
            for field in ("title", "summary", "entry", "exit", "risk", "universe"):
                self.assertIn(field, r, (key, field))


class TestV13Optimizations(unittest.TestCase):
    """v1.3：数据面瘦身、帧级缓存、综合积分、压缩与条件请求。"""
    def test_score_model(self):
        from arena.master import score_of
        base = dict(equity=INITIAL_CENTS + 300000,
                    performance=dict(win_rate=60, max_dd_bp=200, trades=10))
        s = score_of(base)
        self.assertAlmostEqual(s["confidence"], 1.0)
        worse = score_of({**base, "equity": INITIAL_CENTS})
        risky = score_of({**base, "performance": {**base["performance"],
                                                  "max_dd_bp": 900}})
        lucky = score_of({**base, "performance": {**base["performance"],
                                                  "trades": 1}})
        self.assertGreater(s["score"], worse["score"])
        self.assertGreater(s["score"], risky["score"])
        self.assertGreater(s["score"], lucky["score"])   # 小样本运气打折
        self.assertEqual(s["score"], score_of(base)["score"])

    def test_ranking_rows_are_slim(self):
        from arena.master import Master
        from types import SimpleNamespace

        class FakeAgent:
            def __init__(self, snap):
                self.s = snap
                self.spec = SimpleNamespace(id=snap["id"])
                self.t0 = False
                self.db_path = Path("/nonexistent")
            def snapshot(self):
                return dict(self.s)

        def snap(i, equity, score_perf):
            return dict(id=f"a{i}", name=f"A{i}", strategy="tail", avatar="A",
                        color="#fff", equity=equity, day_pnl=0, months={},
                        performance=score_perf, curve=[[m, equity] for m in range(500)],
                        heartbeat=[{"ts": 1}], reviews=[{"ts": 1}], params={"x": 1})

        a1 = snap(1, INITIAL_CENTS + 900000, dict(trades=8, win_rate=70, max_dd_bp=100))
        a2 = snap(2, INITIAL_CENTS - 300000, dict(trades=8, win_rate=30, max_dd_bp=500))
        m = Master([FakeAgent(a1), FakeAgent(a2)], SimpleNamespace())
        rows = m.ranking("score")
        self.assertEqual(rows[0]["id"], "a1")
        self.assertEqual(rows[0]["rank"], 1)
        for key in ("curve", "heartbeat", "reviews", "params"):
            self.assertNotIn(key, rows[0], key)
        self.assertIn("score", rows[0])
        self.assertEqual(len(m.ranking("day")), 2)

    def test_frame_version_cache(self):
        from arena.master import Master
        from types import SimpleNamespace

        class FakeCache:
            def __init__(self):
                self.rounds = 1
                self.wall = 1766000000.0
                self.fails = 0
                self.last = {}
            def status(self):
                return dict(rounds=self.rounds, ts=int(self.wall),
                            count=len(self.last), cost=0.1, rounds_=self.rounds)

        def q(code, last, prev):
            return market.Quote(code=code, ts=1, name="N" + code, last=last,
                                prev=prev, opening=last, high=last, low=last,
                                bid=last, ask=last, bid_size=1, ask_size=1,
                                volume=1000, amount=last * 1000)

        c = FakeCache()
        c.last = {"600519": q("600519", 1500000, 1490000),
                  "000001": q("000001", 100000, 101000)}
        m = Master([], c)
        first = m.market_state()
        self.assertEqual(first["count"], 2)
        c.last = {"600519": c.last["600519"]}
        same = m.market_state()          # 帧版本号未变 ⇒ 直接复用缓存
        self.assertEqual(same["count"], 2)
        c.rounds += 1
        nxt = m.market_state()          # 新一帧 ⇒ 重算
        self.assertEqual(nxt["count"], 1)
        self.assertEqual(m.system_state()["watchdog"]["enabled"], True)

    def test_etag_and_gzip(self):
        from arena.server import compressed, etag_for
        import gzip
        body = b'{"hello":"world"}' * 200
        self.assertEqual(etag_for(body), etag_for(body))
        self.assertNotEqual(etag_for(body), etag_for(body + b"x"))
        self.assertEqual(compressed(b"tiny", "gzip"), (b"tiny", False))
        zipped, ok = compressed(body, "gzip, deflate")
        self.assertTrue(ok)
        self.assertEqual(gzip.decompress(zipped), body)
        self.assertLess(len(zipped), len(body))
        self.assertEqual(compressed(body, "")[1], False)


class TestCadence(unittest.TestCase):
    """v1.4：行情三档节奏、帧驱动版本号、心跳与曲线解耦。"""
    def test_quote_interval_tiers(self):
        from arena.market import quote_interval
        from arena import config
        at = lambda h, m: datetime(2026, 12, 18, h, m, tzinfo=CN)
        for h, m in ((10, 0), (14, 0), (14, 55)):
            self.assertEqual(quote_interval(at(h, m)), config.QUOTE_INTERVAL)
        for h, m in ((9, 20), (15, 0)):
            self.assertEqual(quote_interval(at(h, m)), config.QUOTE_INTERVAL_PRE)
        for h, m in ((8, 0), (12, 30), (16, 0)):
            self.assertEqual(quote_interval(at(h, m)), config.QUOTE_INTERVAL_IDLE)
        self.assertLess(config.QUOTE_INTERVAL, config.QUOTE_INTERVAL_PRE)
        self.assertLess(config.QUOTE_INTERVAL_PRE, config.QUOTE_INTERVAL_IDLE)

    def test_frame_version_only_on_success(self):
        from arena.market import QuoteCache
        now = datetime(2026, 12, 18, 10, 0, tzinfo=CN)
        c = QuoteCache(fetch=lambda u, r: (_ for _ in ()).throw(OSError("down")))
        c.get(now, min_age=0)
        self.assertEqual(c.version(), 0)
        self.assertEqual(c.rounds, 1)
        self.assertEqual(c.fails, 1)
        f = [""] * 45
        f[1], f[2], f[3], f[4], f[5] = "贵州茅台", "600519", "1500.000", "1490.000", "1500.000"
        f[9], f[10], f[19], f[20] = "1499.900", "500", "1500.100", "500"
        f[30] = "20261218100000"
        f[33], f[34], f[36], f[37], f[38] = "1505.000", "1495.000", "10000", "150000", "0.30"
        body = ('v_sh600519="' + "~".join(f) + '";').encode("gb18030")
        c.fetch = lambda u, r: body
        c.get(now, min_age=0)
        self.assertEqual(c.version(), 1)
        self.assertEqual(c.fails, 0)
        st = c.status()
        self.assertEqual(st["frame_version"], 1)
        self.assertEqual(st["interval_trade"], 10.0)
        self.assertEqual(st["interval_idle"], 60.0)

    def test_heartbeat_30s_but_curve_per_minute(self):
        import tempfile
        import threading
        from types import SimpleNamespace
        from arena import store
        from arena.agent import Agent
        from arena.strategies import Decision
        d = tempfile.mkdtemp()
        p = Path(d) / "a.sqlite3"
        db = store.connect(p)
        try:
            spec = SimpleNamespace(id="t", strategy="tail_overnight", params={},
                                   market="stock", db_path=lambda: p)
            a = Agent(spec, SimpleNamespace(), threading.Event())
            a.db, a.account = db, store.load(db)
            d1 = Decision("观望", "", "思考 1", "主题", "")
            d2 = Decision("观望", "", "思考 2", "主题", "")
            a._maybe_heartbeat(datetime(2026, 12, 18, 10, 0, 10, tzinfo=CN), {}, "交易中", d1, is_day=True)
            a._maybe_heartbeat(datetime(2026, 12, 18, 10, 0, 40, tzinfo=CN), {}, "交易中", d2, is_day=True)
            self.assertEqual(db.execute("SELECT count(*) FROM heartbeat").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM curve").fetchone()[0], 1)
        finally:
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass


    def test_frame_driven_decision_dedup(self):
        """交易时段：同一帧只决策一次，换帧才重新思考。"""
        import tempfile
        import threading
        from types import SimpleNamespace
        from unittest import mock
        from arena import clock as clk, store
        from arena import agent as agent_mod
        from arena.agent import Agent
        d = tempfile.mkdtemp()
        p = Path(d) / "a.sqlite3"
        db = store.connect(p)
        try:
            now = datetime(2026, 12, 18, 10, 0, tzinfo=CN)
            store.put(db, "calendar", dict(day=now.date().isoformat(),
                                           is_day=True, source="test"))
            class FakeQuotes:
                def __init__(self): self.v, self.last = 1, {}
                def get(self, n, codes=None): return dict(self.last)
                def version(self): return self.v
            q = FakeQuotes()
            spec = SimpleNamespace(id="t", strategy="tail_overnight", params={},
                                   market="stock", db_path=lambda: p)
            a = Agent(spec, q, threading.Event())
            a.db, a.account = db, store.load(db)
            with mock.patch.object(clk, "clock", return_value=now), \
                 mock.patch.object(clk, "session", return_value=1), \
                 mock.patch.object(agent_mod.databank, "history_all", return_value={}):
                a._tick(); a._tick(); a._tick()
                self.assertEqual(a.decision_runs, 1)
                q.v += 1
                a._tick()
                self.assertEqual(a.decision_runs, 2)
                self.assertEqual(a.last_frame_version, 2)
        finally:
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass


class TestDetailTrim(unittest.TestCase):
    """v1.5：详情接口按巡检 tab 裁剪载荷，各 tab 的 ETag 互不干扰。"""
    FIELDS = ("curve", "recent_heartbeat", "positions_detail", "last_error_meta",
              "params_explained", "reviews_full", "fills", "round_trips", "days")

    def fresh(self):
        return dict(curve=[1, 2], recent_heartbeat=[1], positions_detail=[1],
                    last_error_meta="e", params_explained=[1], reviews_full=[1],
                    fills=[1], round_trips=[1], days=[1],
                    candidates=dict(focus=3, frame=10, focus_limit=40,
                                    top=[dict(code=str(i)) for i in range(30)]))

    def test_fields_per_tab(self):
        from arena.master import Master
        want = {
            "overview": {"curve", "recent_heartbeat", "positions_detail", "last_error_meta"},
            "rules": {"params_explained", "reviews_full"},
            "selection": set(),
            "records": {"fills", "round_trips", "days", "reviews_full"},
        }
        for tab, keep in want.items():
            d = self.fresh()
            Master._trim_detail(d, tab)
            self.assertEqual(d["tab"], tab)
            self.assertEqual({k for k in self.FIELDS if k in d}, keep)
            # hero KPI 依赖的候选统计字段任何 tab 都必须保留
            c = d["candidates"]
            for k in ("focus", "frame", "focus_limit"):
                self.assertIn(k, c)

    def test_top_length_and_unknown_tab(self):
        from arena.master import Master
        for tab, n in (("overview", 12), ("selection", 30), ("rules", 0),
                       ("records", 0), ("nonsense", 12)):
            d = self.fresh()
            Master._trim_detail(d, tab)
            self.assertEqual(len(d["candidates"]["top"]), n, tab)


class TestMultiPosition(unittest.TestCase):
    """v1.6：最多 10 仓、每仓动态预算、不强迫跑满、逐仓出场。"""
    def test_slot_budget_dynamic(self):
        from arena.config import MAX_POSITIONS, INITIAL_CENTS
        self.assertEqual(MAX_POSITIONS, 10)
        s = Account()
        self.assertEqual(s.slot_budget(), INITIAL_CENTS // 10)  # 首仓 1/10
        # 买一仓后，剩余现金按 9 仓再均分
        s.buy(datetime(2026, 12, 17, 14, 55, tzinfo=CN), quote(), "b", "t")
        self.assertEqual(s.slot_budget(), s.cash // 9)
        self.assertLess(s.cash, INITIAL_CENTS)

    def test_buy_up_to_max_positions(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        s = Account()
        for i in range(12):
            code = f"6005{10 + i:02d}"
            f = s.buy(now, quote(code=code, last=100000, prev=99000,
                                 bid=99990, ask=100010, name=f"票{i}"),
                      "b", "t", budget=s.slot_budget())
            if i < 10:
                self.assertIsNotNone(f, f"slot {i} should open")
            else:
                self.assertIsNone(f, "beyond MAX_POSITIONS must be rejected")
        self.assertEqual(len(s.positions), 10)
        self.assertTrue(s.verify())

    def test_not_forced_full_and_add_back(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        s = Account()
        f = s.buy(now, quote(last=100000, prev=99000, bid=99990, ask=100010),
                  "b", "t", budget=s.slot_budget())
        self.assertIsNotNone(f)
        self.assertGreater(s.cash, 27000000)  # 只用一个 slot 预算，留有大把现金，未强迫满仓
        q = market.Quote(**{**quote(last=100000, prev=99000, bid=99990,
                                    ask=100010).to_dict(), "name": "贵州茅台"})
        self.assertIsNone(s.buy(now, q, "dup", "t"))  # 同标的默认拒绝
        q2 = market.Quote(**{**quote(last=101000, prev=100000, bid=100990,
                                     ask=101010).to_dict(), "name": "贵州茅台"})
        f2 = s.buy(now, q2, "add", "t", budget=s.slot_budget(), allow_add=True)
        self.assertIsNotNone(f2)
        self.assertEqual(len(s.positions), 1)       # 加仓不新增仓位
        self.assertGreater(s.positions["600519"].qty, f.qty)

    def test_multi_position_replay(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        nxt = datetime(2026, 12, 18, 10, 0, tzinfo=CN)
        s = Account()
        fills = []
        for i in range(3):
            code = f"603{200 + i}"
            b = s.buy(now, quote(code=code, last=100000, prev=99000,
                                 bid=99990, ask=100010), "b", "t", budget=s.slot_budget())
            fills.append(b)
            qn = market.Quote(**{**quote(code=code, last=100000, prev=99000,
                                         bid=99990, ask=100010).to_dict(),
                                 "ts": int(nxt.timestamp())})
            fills.append(s.sell(nxt, qn, "s"))
        cash, pos, realized, cost = replay([f for f in fills if f])
        self.assertEqual(cash, s.cash)
        self.assertEqual(realized, s.realized)
        self.assertEqual(pos, {})

    def test_position_view_isolates_exit(self):
        now = datetime(2026, 12, 17, 14, 55, tzinfo=CN)
        s = Account()
        for i in range(3):
            code = f"002{100 + i}"
            s.buy(now, quote(code=code, last=100000, prev=99000,
                             bid=99990, ask=100010), "b", "t", budget=s.slot_budget())
        from arena.strategies.base import Context
        base = dict(now=now, day="2026-12-17", m=900, quotes={}, account=s,
                    bars={}, params={}, performance={"trades": 0, "win_rate": 0, "max_dd_bp": 0})
        code = list(s.positions)[1]
        ctx = Context(**base, view=code)
        self.assertEqual(ctx.position().code, code)   # 出场轮只看指定仓
        ctx_entry = Context(**base, entry_only=True)
        self.assertIsNone(ctx_entry.position())        # 入场轮看不到持仓


class TestBatchEntry(unittest.TestCase):
    """v1.7：入场轮按空位持续选股，一帧可开多仓；观望即停、同帧不重复。"""

    def _agent(self, strategy, n=14):
        import threading
        from types import SimpleNamespace
        from arena.agent import Agent
        from arena import market as mkt
        d = tempfile.mkdtemp()
        p = Path(d) / "a.sqlite3"
        from arena import store
        db = store.connect(p)
        spec = SimpleNamespace(id="t", strategy=strategy, params={},
                               market="stock", db_path=lambda: p)
        class FakeQuotes:
            def __init__(self): self.v, self.last = 1, {}
            def get(self, n, codes=None): return dict(self.last)
            def version(self): return self.v
        q = FakeQuotes()
        frame = {}
        for i in range(n):
            code = f"600{100 + i:03d}"
            frame[code] = mkt.Quote(code=code, ts=1797000000, name=f"票{i}",
                                    last=100000, prev=99000, opening=100000,
                                    high=101000, low=99000, bid=99990, ask=100010,
                                    bid_size=50000, ask_size=50000, volume=1000000,
                                    amount=1500000000, turnover_bp=30)
        q.last = frame
        a = Agent(spec, q, threading.Event())
        a.db, a.account = db, store.load(db)
        return a, db, frame, d, p

    def test_one_frame_uses_adaptive_limit_and_keeps_other_candidates(self):
        from arena.strategies.base import Strategy, Decision
        from arena.strategies import REGISTRY
        class BuyAll(Strategy):
            name = "buy_all_test"
            def decide(self, ctx):
                if ctx.entry_only and ctx.quotes:
                    code = sorted(ctx.quotes)[0]
                    return Decision("买入", code, "test", "t", "t")
                return Decision("观望")
        REGISTRY["buy_all_test"] = BuyAll
        try:
            a, db, frame, d, p = self._agent("buy_all_test")
            dec = a._decide_all(datetime(2026, 12, 18, 10, 0, tzinfo=CN),
                                "2026-12-18", 600, frame, {}, {}, frame)
            buys = [x for x in dec if x.action == "买入"]
            self.assertEqual(len(buys), 10, "缺少平仓样本时不再压缩候选名额")
            self.assertEqual(len({x.code for x in buys}), 10, "同帧不得重复选同一标的")
            self.assertEqual(a.watchlist_snapshot()["count"], 10, "未开仓的候选仍完整备案")
        finally:
            REGISTRY.pop("buy_all_test", None)
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass

    def test_observe_stops_and_no_op_returns_zero(self):
        from arena.strategies.base import Strategy, Decision
        from arena.strategies import REGISTRY
        class Never(Strategy):
            name = "never_test"
            def decide(self, ctx):
                return Decision("观望")
        REGISTRY["never_test"] = Never
        try:
            a, db, frame, d, p = self._agent("never_test", n=3)
            dec = a._decide_all(datetime(2026, 12, 18, 10, 0, tzinfo=CN),
                                "2026-12-18", 600, frame, {}, {}, frame)
            self.assertEqual(dec, [], "策略观望即停，不强行建仓")
        finally:
            REGISTRY.pop("never_test", None)
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass


class TestWatchlist(unittest.TestCase):
    """v1.8：当日候选备案池——持续记录、换日清空、只读不影响开仓。"""

    def _agent(self, strategy, n=14):
        import threading
        from types import SimpleNamespace
        from arena.agent import Agent
        from arena import market as mkt, store
        d = tempfile.mkdtemp()
        p = Path(d) / "a.sqlite3"
        db = store.connect(p)
        spec = SimpleNamespace(id="t", strategy=strategy, params={},
                               market="stock", db_path=lambda: p)
        class FakeQuotes:
            def __init__(self): self.v, self.last = 1, {}
            def get(self, n, codes=None): return dict(self.last)
            def version(self): return self.v
        q = FakeQuotes()
        frame = {}
        for i in range(n):
            code = f"600{100 + i:03d}"
            frame[code] = mkt.Quote(code=code, ts=1797000000, name=f"票{i}",
                                    last=100000, prev=99000, opening=100000,
                                    high=101000, low=99000, bid=99990, ask=100010,
                                    bid_size=50000, ask_size=50000, volume=1000000,
                                    amount=1500000000, turnover_bp=30)
        q.last = frame
        a = Agent(spec, q, threading.Event())
        a.db, a.account = db, store.load(db)
        return a, db, frame, d, p

    def test_records_candidates_and_rolls_over(self):
        from arena.strategies.base import Strategy, Decision
        from arena.strategies import REGISTRY
        class BuyAll(Strategy):
            name = "wl_buy_test"
            def decide(self, ctx):
                if ctx.entry_only and ctx.quotes:
                    code = sorted(ctx.quotes)[0]
                    return Decision("买入", code, "备案测试", "t", "t")
                return Decision("观望")
        REGISTRY["wl_buy_test"] = BuyAll
        try:
            a, db, frame, d, p = self._agent("wl_buy_test")
            a._watchlist_roll("2026-12-18")
            a._decide_all(datetime(2026, 12, 18, 10, 0, tzinfo=CN),
                          "2026-12-18", 600, frame, {}, {}, frame)
            snap = a.watchlist_snapshot()
            self.assertEqual(snap["day"], "2026-12-18")
            self.assertEqual(snap["count"], 10, "一帧扫描应沉淀 10 个候选")
            self.assertTrue(all(r["hits"] == 1 and r["score"] >= 1 for r in snap["top"]))
            # 换日清空
            a._watchlist_roll("2026-12-19")
            self.assertEqual(a.watchlist_snapshot()["count"], 0)
        finally:
            REGISTRY.pop("wl_buy_test", None)
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass

    def test_watchlist_does_not_force_full_position(self):
        """备案池只记录：策略只给 2 个信号时，买入仍只有 2 笔，其余候选仅备案。"""
        from arena.strategies.base import Strategy, Decision
        from arena.strategies import REGISTRY
        class TwoPicks(Strategy):
            name = "wl_two_test"
            ALLOW = {"600100", "600101"}   # 只认这 2 只，其余一律观望
            def decide(self, ctx):
                if ctx.entry_only:
                    for c in sorted(self.ALLOW & set(ctx.quotes)):
                        return Decision("买入", c, "两个信号", "t", "t")
                return Decision("观望")
        REGISTRY["wl_two_test"] = TwoPicks
        try:
            a, db, frame, d, p = self._agent("wl_two_test")
            a._watchlist_roll("2026-12-18")
            dec = a._decide_all(datetime(2026, 12, 18, 10, 0, tzinfo=CN),
                                "2026-12-18", 600, frame, {}, {}, frame)
            buys = [x for x in dec if x.action == "买入"]
            self.assertEqual(len(buys), 2, "只按策略信号开 2 仓，不强制开满")
            # 备案池里也是这 2 只，不会把其余候选伪装成买入
            self.assertEqual(a.watchlist_snapshot()["count"], 2)
        finally:
            REGISTRY.pop("wl_two_test", None)
            db.close()
            for f in Path(d).glob("*"):
                try: f.unlink()
                except OSError: pass
            try: Path(d).rmdir()
            except OSError: pass


class TestWatchlistCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "paper.sqlite3"
        self.cache = self.db.with_name("watchlist.json")
        self.now = datetime(2026, 12, 18, 11, 20, tzinfo=CN)
        self.day = self.now.date().isoformat()

    def agent(self):
        import threading
        from types import SimpleNamespace
        from arena.agent import Agent
        spec = SimpleNamespace(id="test", strategy="quant", params={"engine": "volatility"},
                               market="stock", db_path=lambda: self.db)
        return Agent(spec, market.QuoteCache(), threading.Event())

    @staticmethod
    def add(agent, number, minute, strength=50):
        from arena.strategies.base import Decision
        q = quote(code=f"{number:06d}", name="测试标的")
        agent._watchlist_add(Decision("买入", q.code, "策略命中", strength=strength), q, minute)

    def test_restart_restores_all_hits_without_changing_account(self):
        from unittest.mock import patch
        a, b = self.agent(), self.agent()

        def cycle():
            for n in range(1, 26):
                self.add(a, n, 680)
            self.add(a, 25, 680)
            self.add(a, 24, 680, 90)
            a.shutdown.set()
            self.assertFalse(self.cache.exists())

        with patch.object(clock, "clock", return_value=self.now), patch.object(a, "_cycle", cycle):
            a.run()
            b.shutdown.set()
            b.run()
        self.assertEqual(a.account.snapshot(), b.account.snapshot())
        self.assertFalse(b.watch_event or b.watch_filled or b.account.positions)
        self.assertEqual(len(b.watchlist_snapshot()["top"]), 20)
        self.assertEqual(b.watchlist_snapshot(None), a.watchlist_snapshot(None))
        snap = b.watchlist_snapshot(3)
        self.assertEqual((snap["count"], snap["partial"], snap["since_m"]), (25, True, 680))
        self.assertEqual([row["code"] for row in snap["top"]], ["000024", "000025", "000001"])
        snap["top"][0]["strength"] = 0
        revision = b.watchlist_revision
        self.assertGreater(revision, 0)
        b._watchlist_roll(self.day)
        self.assertEqual(b.watchlist_snapshot(1)["top"][0]["strength"], 90)
        self.add(b, 25, 681)
        self.assertGreater(b.watchlist_revision, revision)
        self.assertEqual(b.watchlist["000025"]["hits"], 3)
        revision = b.watchlist_revision
        b._watchlist_roll("2026-12-19")
        self.assertGreater(b.watchlist_revision, revision)
        self.assertEqual(b.watchlist_snapshot(), dict(day="2026-12-19", top=[], count=0,
                                                      partial=False, since_m=None))

    def test_previous_survives_weekend_and_restart_separate_from_current(self):
        from arena.agent import write_watchlist_cache
        a = self.agent()
        for n in range(1, 26):
            self.add(a, n, 660, 50+n)
        write_watchlist_cache(self.db, a.spec, self.day, a.watchlist.values(),
                              partial=True, since_m=630)
        # 旧版单日缓存也能在次日盘前读取，周末重启不能冲掉周五。
        for offset in (1, 2, 3):
            b = self.agent()
            b._restore_watchlist(self.now.replace(hour=8) + timedelta(days=offset))
            previous = b.previous_watchlist_snapshot()
            self.assertEqual((previous["day"], previous["count"], len(previous["top"])),
                             (self.day, 25, 25))
            self.assertTrue(previous["available"] and previous["partial"])
            self.assertEqual(previous["since_m"], 630)
            self.assertEqual(previous["top"][0], a.watchlist["000025"])
            self.assertEqual(b.watchlist, {})
            b._save_watchlist()
        self.add(b, 25, 600, 99)
        b._save_watchlist()
        c = self.agent()
        c._restore_watchlist(self.now + timedelta(days=3))
        self.assertEqual(c.watchlist["000025"]["strength"], 99)
        previous["top"][0]["strength"] = 0
        self.assertEqual(c.previous_watchlist_snapshot(1)["top"][0]["strength"], 75)
        view = c.previous_watchlist_snapshot()
        view["top"][0]["strength"] = 0
        self.assertEqual(c.previous_watchlist_snapshot()["top"][0]["strength"], 75)
        c._watchlist_roll("2026-12-22")
        self.assertEqual(c.previous_watchlist_snapshot()["top"][0]["strength"], 99)
        c._watchlist_roll("2026-12-23")
        self.assertEqual(c.previous_watchlist_snapshot(), dict(day="2026-12-22", available=True,
                         count=0, top=[], partial=False, since_m=None))
        self.assertFalse(self.db.exists())

    def test_holiday_gap_and_unrelated_or_invalid_history(self):
        import json
        from unittest.mock import patch
        from arena import config, replays
        a = self.agent()
        with patch.object(config, "DATA", self.db.parent):
            a._watchlist_roll("2026-09-30")
            self.add(a, 1, 660)
            a._watchlist_roll("2026-10-08")
            self.assertEqual(a.previous_watchlist_snapshot()["day"], "2026-09-30")
            self.assertEqual(a.previous_watchlist_snapshot()["count"], 1)
            a._watchlist_roll(self.day)
            self.assertFalse(a.previous_watchlist_snapshot()["available"])
            self.add(a, 2, 650)
            replays.remember_closure(self.now.date() + timedelta(days=3))
            a._watchlist_roll("2026-12-22")
            self.assertEqual(a.previous_watchlist_snapshot()["day"], self.day)
            self.add(a, 3, 600)
            a._save_watchlist()
            data = json.loads(self.cache.read_text(encoding="utf-8"))
            data["previous"]["key"]["engine"] = "other"
            self.cache.write_text(json.dumps(data), encoding="utf-8")
            b = self.agent()
            b._restore_watchlist(self.now + timedelta(days=4))
            self.assertFalse(b.previous_watchlist_snapshot()["available"])
            self.assertEqual(b.watchlist, a.watchlist)
            data["previous"]["key"]["engine"] = "volatility"
            data["previous"]["rows"][0]["strength"] = -1
            self.cache.write_text(json.dumps(data), encoding="utf-8")
            c = self.agent()
            with self.assertLogs("agent.test", level="WARNING"):
                c._restore_watchlist(self.now + timedelta(days=4))
            self.assertFalse(c.previous_watchlist_snapshot()["available"])
            self.assertEqual(c.watchlist, a.watchlist)

    def test_partial_import_excludes_derived_fields_and_mismatched_sources(self):
        import json
        from arena.agent import write_watchlist_cache
        a = self.agent()
        self.add(a, 1, 660)
        row = dict(a.watchlist["000001"], held=True, budget=100)
        write_watchlist_cache(self.db, a.spec, self.day, [row], partial=True, since_m=630)
        b = self.agent()
        b._restore_watchlist(self.now)
        self.assertEqual(b.watchlist_snapshot(), dict(day=self.day, count=1, partial=True,
                                                      since_m=630, top=[a.watchlist["000001"]]))
        data = json.loads(self.cache.read_text(encoding="utf-8"))
        for field in ("day", "agent", "strategy", "market", "engine"):
            with self.subTest(field=field):
                changed = dict(data, key={**data["key"], field: "other"})
                self.cache.write_text(json.dumps(changed), encoding="utf-8")
                other = self.agent()
                other._restore_watchlist(self.now)
                self.assertEqual(other.watchlist_snapshot(), dict(day=self.day, count=0,
                                 partial=True, since_m=680, top=[]))
        self.assertFalse(self.db.exists())

    def test_corrupt_and_unwritable_cache_isolated_from_trading(self):
        from unittest.mock import patch
        self.cache.write_text("{", encoding="utf-8")
        a = self.agent()
        with self.assertLogs("agent.test", level="WARNING"):
            a._restore_watchlist(self.now)
            self.assertTrue(a.watchlist_snapshot()["partial"])
            self.add(a, 1, 680)
            with patch.object(Path, "replace", side_effect=PermissionError):
                a._save_watchlist()
        self.assertEqual(self.cache.read_text(encoding="utf-8"), "{")
        self.assertEqual(list(self.db.parent.iterdir()), [self.cache])
        self.assertFalse(a.last_error)
        a._save_watchlist()
        early = self.agent()
        early._restore_watchlist(self.now.replace(hour=9, minute=10))
        self.assertEqual(early.watchlist_snapshot(), dict(day=self.day, count=0, top=[],
                                                          partial=False, since_m=None))


class TestDayPnlConsistency(unittest.TestCase):
    """v1.9：竞赛排名与详情的当日盈亏，必须与同一份盯市权益自洽。

    旧实现读 days 表「最近已结算行」，盘中/休市拿到的是昨日盈亏，
    而权益是实时盯市的 —— 排名、总览卡片、详情页三处同时失真。
    """

    def setUp(self):
        # 该组账本模拟 12/19 的盘中与休市分支，不随执行测试时的真实日期换日。
        from unittest.mock import patch
        frozen = patch.object(clock, "clock", return_value=datetime(2026, 12, 19, 10, 3, tzinfo=CN))
        frozen.start()
        self.addCleanup(frozen.stop)

    @staticmethod
    def _agent(tmp):
        import threading
        from types import SimpleNamespace
        from arena.agent import Agent
        p = Path(tmp) / "a.sqlite3"
        db = store.connect(p)
        spec = SimpleNamespace(id="t", name="T", strategy="tail_overnight",
                               avatar="T", color="#fff", note="", params={},
                               market="stock", db_path=lambda: p)
        qc = SimpleNamespace(last={}, version=lambda: 1)
        a = Agent(spec, qc, threading.Event())
        a.db, a.account = db, store.load(db)
        return a, db, qc

    @staticmethod
    def _stale_days(db, day="2026-12-18", pnl=500000, base=28500000):
        db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                   (day, base, base + pnl, pnl, 0, 0, 1, 0, 0))
        db.commit()

    @staticmethod
    def _hold(a, db, qc, last):
        from arena.account import Position
        acc = a.account
        acc.day = "2026-12-19"
        acc.base = 30000000
        acc.cash = 20000000
        acc.positions["600519"] = Position("600519", "贵州茅台", 1000,
                                           100000, 1, "2026-12-18", 100000)
        store.save(db, acc)
        db.commit()
        frame = {"600519": quote("600519", last=last, prev=100000)}
        qc.last = frame
        return frame

    def test_live_day_pnl_ignores_stale_settled_row(self):
        """昨天结算盈利 5000 元，今天换日后当日盈亏应为 0。"""
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db)
                a.account.day = "2026-12-19"
                a.account.base = 29000000
                a.account.cash = 29000000
                store.save(db, a.account)
                db.commit()
                s = a.snapshot()
                self.assertEqual(s["base"], 29000000)
                self.assertEqual(s["equity"], 29000000)
                self.assertEqual(s["day_pnl"], 0)                  # 已换日
                self.assertEqual(s["day_pnl_settled"], 500000)     # 结算值仍可追溯
                self.assertEqual(s["day_settled"], "2026-12-18")
            finally:
                db.close()

    def test_live_day_pnl_matches_marked_equity_and_settlement(self):
        """有持仓时：实时盈亏 = 盯市权益 - 日基准 = 结算写表口径。"""
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db, base=30000000 - 500000)  # 昨收与 _hold 的日初一致
                frame = self._hold(a, db, qc, 102000)
                s = a.snapshot()
                self.assertEqual(s["equity"], 30200000)
                self.assertEqual(s["day_pnl"], 200000)
                self.assertEqual(s["day_pnl"], s["equity"] - s["base"])
                store.save_day(db, "2026-12-19", a.account, frame)
                self.assertEqual(store.daily_pnl(db)["pnl"], 200000)
            finally:
                db.close()

    def test_intraday_days_upsert_keeps_stats_in_sync(self):
        """交易日按分钟 upsert 当日行，累计/月度/当日统计不再滞后一天。"""
        from arena.strategies import Decision
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db, base=30000000 - 500000)
                frame = self._hold(a, db, qc, 102000)
                d = Decision("观望")
                # 非交易日不写当日行，避免污染 performance().days
                a._maybe_heartbeat(datetime(2026, 12, 19, 10, 0, 10, tzinfo=CN),
                                   frame, "休市", d, False)
                self.assertEqual(store.daily_pnl(db)["day"], "2026-12-18")
                # 交易日第一分钟：当日行出现，三个统计同步
                a._maybe_heartbeat(datetime(2026, 12, 19, 10, 1, 10, tzinfo=CN),
                                   frame, "交易中", d, True)
                self.assertEqual(store.daily_pnl(db)["day"], "2026-12-19")
                self.assertEqual(store.daily_pnl(db)["pnl"], 200000)
                # 历史行的日初偏低 500000 分。前收恰好为初始金额，月累计不应重复加旧偏差。
                self.assertEqual(store.monthly_pnl(db)["2026-12"], 200000)
                self.assertEqual(store.performance(db)["pnl"], 200000)
                # 行情上涨、下一分钟：覆盖同一行而非新增，且跟随盯市
                frame2 = {"600519": quote("600519", last=105000, prev=100000)}
                qc.last = frame2
                a._maybe_heartbeat(datetime(2026, 12, 19, 10, 2, 10, tzinfo=CN),
                                   frame2, "交易中", d, True)
                self.assertEqual(db.execute("SELECT count(*) FROM days").fetchone()[0], 2)
                self.assertEqual(store.daily_pnl(db)["pnl"], 500000)
                self.assertEqual(a.snapshot()["day_pnl"], 500000)
            finally:
                db.close()

    def test_ranking_sorts_by_live_day_pnl(self):
        from types import SimpleNamespace
        from arena.master import Master

        class Fake:
            def __init__(self, s):
                self.s, self.spec, self.t0 = s, SimpleNamespace(id=s["id"]), False
                self.db_path = Path("/nonexistent")
            def snapshot(self):
                return dict(self.s)

        def mk(i, pnl):
            return dict(id=f"a{i}", name=f"A{i}", strategy="tail", avatar="A",
                        color="#fff", equity=INITIAL_CENTS + pnl, day_pnl=pnl,
                        months={}, performance=dict(trades=0, win_rate=0, max_dd_bp=0),
                        curve=[], heartbeat=[], reviews=[], params={})

        m = Master([Fake(mk(1, -500)), Fake(mk(2, 900))], SimpleNamespace())
        rows = m.ranking("day")
        self.assertEqual([r["id"] for r in rows], ["a2", "a1"])
        self.assertEqual(rows[0]["day_pnl"], 900)
        self.assertEqual(rows[0]["rank"], 1)

    def test_settlement_base_ignores_today_intraday_row(self):
        """基准只取上一结算日，盘中已 upsert 的当日行不能把基准挪到重启时刻。"""
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db, base=28500000, pnl=500000)
                db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?,?,?,?,?,?)",
                           ("2026-12-19", 28500000, 29500000, 1000000, 0, 0, 0, 0, 0))
                db.commit()
                self.assertEqual(store.settlement_base(db, "2026-12-19"), 29000000)
                self.assertIsNone(store.settlement_base(db, "2026-12-18"))
            finally:
                db.close()

    def test_roll_day_base_is_frame_independent(self):
        """换日基准与当前帧无关，服务重启、帧逐步加载都不会产生假盈亏。"""
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                frame = self._hold(a, db, qc, 102000)
                a.account.roll_day("2026-12-19", frame, base=29000000)
                self.assertEqual(a.account.base, 29000000)
                # 帧补齐后价格变了，但基准仍是上一结算日权益
                frame2 = {"600519": quote("600519", last=105000, prev=100000)}
                a.account.roll_day("2026-12-19", frame2, base=29000000)
                self.assertEqual(a.account.base, 29000000)
                # 无结算行时仍能用当前帧兜底
                a.account.roll_day("2026-12-19", frame2)
                self.assertEqual(a.account.base, a.account.marked_equity(frame2))
            finally:
                db.close()

    def test_marked_equity_keeps_last_price_when_frame_missing(self):
        """行情帧缺失时沿用最近盯市价，权益不突然退回买入成本。"""
        from arena.account import Position
        acc = Account(cash=20000000)
        acc.positions["600519"] = Position("600519", "贵州茅台", 1000, 100000,
                                           1, "2026-12-18", 100000, last=105000)
        frame = {"600519": quote("600519", last=105000, prev=100000)}
        eq = acc.marked_equity(frame)
        acc.mark(frame)
        self.assertEqual(eq, 30500000)
        self.assertEqual(acc.marked_equity({}), eq)       # 帧空了也不跳变
        self.assertEqual(acc.marked_equity({"600519": quote("600519", last=0,
                                                           prev=100000)}), eq)

    def test_idle_day_has_zero_day_pnl(self):
        """端到端：休市日基准=上一结算日权益，无交易时当日盈亏必须为 0。"""
        from arena.account import Position
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db, base=28500000, pnl=500000)
                acc = a.account
                acc.day, acc.base, acc.cash = "2026-12-18", 28500000, 10000
                acc.positions["600519"] = Position("600519", "贵州茅台", 2000,
                                                   150000, 1, "2026-12-18", 150000,
                                                   last=144950)
                frame = {"600519": quote("600519", last=144950, prev=146000)}
                qc.last = frame
                # 模拟 12-19 换日：基准取上一结算日权益
                acc.roll_day("2026-12-19", frame, base=store.settlement_base(db, "2026-12-19"))
                store.save(db, acc)
                db.commit()
                s = a.snapshot()
                self.assertEqual(s["base"], 29000000)
                self.assertEqual(s["equity"], 29000000)
                self.assertEqual(s["day_pnl"], 0)
                self.assertEqual(s["day_pnl_settled"], 500000)
            finally:
                db.close()

    def test_bootstrap_repairs_stale_base_only_before_any_trade(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            a, db, qc = self._agent(tmp)
            try:
                self._stale_days(db, base=28500000, pnl=500000)
                acc = a.account
                acc.day, acc.base, acc.day_count = "2026-12-19", 29900000, 0
                store.save(db, acc)
                db.commit()
                frozen = lambda *_: datetime(2026, 12, 19, 3, 0, tzinfo=CN)
                with patch("arena.agent.clock.clock", side_effect=frozen):
                    a._bootstrap()
                self.assertEqual(a.account.base, 29000000)
                # 当日已有成交：基准是真实日初值，不再被结算值覆盖
                a.account.base, a.account.day_count = 29900000, 3
                store.save(db, a.account)
                db.commit()
                with patch("arena.agent.clock.clock", side_effect=frozen):
                    a._bootstrap()
                self.assertEqual(a.account.base, 29900000)
            finally:
                db.close()


class TestRankingDisplay(unittest.TestCase):
    """v1.10：主体竞赛排名的显示口径必须与「实际」一致。"""

    @staticmethod
    def _master(months_list):
        from types import SimpleNamespace
        from arena.master import Master

        class Fake:
            def __init__(self, s):
                self.s, self.spec, self.t0 = s, SimpleNamespace(id=s["id"]), False
                self.db_path = Path("/nonexistent")
            def snapshot(self):
                return dict(self.s)

        def mk(i, months):
            return dict(id=f"a{i}", name=f"A{i}", strategy="tail", avatar="A",
                        color="#fff", equity=INITIAL_CENTS, day_pnl=0, months=months,
                        performance=dict(trades=0, win_rate=0, max_dd_bp=0),
                        curve=[], heartbeat=[], reviews=[], params={})
        return Master([Fake(mk(i + 1, m)) for i, m in enumerate(months_list)],
                      SimpleNamespace())

    def test_month_period_uses_current_month_not_best_month(self):
        """按钮写「当月盈亏」，不能拿历史最佳单月冒充当月。"""
        from unittest.mock import patch
        m = self._master([{"2026-11": 999999, "2026-12": 100},
                          {"2026-11": -500, "2026-12": 800}])
        with patch("arena.master.clock.clock",
                   return_value=datetime(2026, 12, 21, 9, 0, tzinfo=CN)):
            rows = m.ranking("month")
        self.assertEqual([r["id"] for r in rows], ["a2", "a1"])
        # 旧口径 max(历史各月) 会把 11 月大赚的 a1 排到第一
        self.assertEqual(rows[0]["months"]["2026-12"], 800)

    def test_http_server_has_connection_timeout_and_backlog(self):
        from arena.server import Server
        self.assertGreaterEqual(Server.request_queue_size, 32)
        self.assertTrue(Server.daemon_threads)


if __name__ == "__main__":
    unittest.main(verbosity=2)
