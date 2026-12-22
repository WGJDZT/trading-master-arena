"""心跳显示必须与模拟成交流水一致。"""
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, store
from arena.agent import Agent
from arena.strategies import Decision


class TestExecutionHeartbeat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "test.sqlite3"
        self.db = store.connect(path)
        self.addCleanup(self.db.close)
        spec = SimpleNamespace(id="low", strategy="low_dig", params={},
                               market="stock", db_path=lambda: path)
        self.now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        self.ts = int(self.now.timestamp())
        self.day = self.now.date().isoformat()
        self.cache = market.QuoteCache()
        self.agent = Agent(spec, self.cache, threading.Event())
        self.agent.db = self.db
        self.agent.account = store.load(self.db)

    def quote(self, code, price=10000, **changes):
        q = market.Quote(code, self.ts, code, price, price, price, price, price,
                         price, price, 50000, 50000, 10000000, 100000000)
        return replace(q, **changes)

    def test_low_dig_signal_without_one_lot_does_not_claim_buy(self):
        prior = self.now - timedelta(days=3)
        held = self.quote("600016", 3430, ts=int(prior.timestamp()))
        f = self.agent.account.buy(prior, held, "已有持仓", "low")
        store.write_fill(self.db, f)
        store.save(self.db, self.agent.account)
        self.assertEqual(self.agent.account.slot_budget(), 1756)
        frame = {"600900": self.quote("600900", 30310)}
        bars = {"600900": [{"close": 30310}] * 20}
        with patch.object(clock, "clock", return_value=self.now), \
             patch.object(self.agent, "_calendar", return_value=(True, "test")), \
             patch.object(self.agent, "_load_bars", return_value=bars), \
             patch.object(self.cache, "get", return_value=frame):
            self.agent._tick()
        h = store.recent_heartbeat(self.db)[0]
        self.assertEqual(h["action"], "未成交")
        self.assertIn("新仓预算 0.00 元", h["thought"])
        self.assertIn("现金", h["thought"])
        self.assertIn("600900", h["thought"])
        self.assertIn("600900", self.agent.watchlist)
        self.assertEqual(list(self.agent.account.positions), ["600016"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM fills").fetchone()[0], 1)
        self.assertTrue(store.verify(self.db))

    def test_partial_fill_and_t1_rejection(self):
        frame = {c: self.quote(c) for c in ("600000", "600001")}
        frame["600001"] = replace(frame["600001"], ask=0)
        result = self.agent._execute_all(self.now, [Decision("买入", c) for c in frame], frame)
        self.assertEqual(result.action, "部分成交")
        qty = self.agent.account.positions["600000"].qty
        self.assertIn(f"买入 600000 {qty}股", result.thought)
        self.assertIn("600001 未成交（无卖一报价）", result.thought)
        sell = self.agent._execute_all(self.now, [Decision("卖出", "600000")], frame)
        self.assertEqual(sell.action, "未成交")
        self.assertIn("T+1", sell.thought)
        self.assertTrue(store.verify(self.db))

    def test_fill_is_immediate_between_regular_observations(self):
        frame = {"600000": self.quote("600000")}
        bars = {"600000": [{"close": 10000}] * 20}
        with patch.object(clock, "clock") as now, \
             patch.object(self.agent, "_calendar", return_value=(True, "test")), \
             patch.object(self.agent, "_load_bars", side_effect=[{}, bars, bars, bars]), \
             patch.object(self.cache, "get", return_value=frame):
            for i in range(4):
                now.return_value = self.now + timedelta(seconds=i * 10)
                self.cache.frame_version += 1
                self.agent._tick()
        holding, filled, idle = store.recent_heartbeat(self.db)
        self.assertIn("当前无标的", idle["thought"])
        self.assertEqual(filled["action"], "买入")
        self.assertEqual(filled["ts"], self.ts + 10)
        self.assertIn("T+1 锁仓", holding["thought"])
        self.assertEqual(holding["ts"], self.ts + 30)
        self.assertEqual(self.db.execute("SELECT count(*) FROM curve").fetchone()[0], 1)

    def test_etf_sells_before_buying_and_reports_both_sizes(self):
        self.agent.t0 = True
        frame = {c: self.quote(c, kind="etf") for c in ("513050", "513100")}
        self.agent._execute_all(self.now, [Decision("买入", "513050")], frame)
        result = self.agent._execute_all(self.now, [Decision("买入", "513100"),
                                                   Decision("卖出", "513050")], frame)
        self.assertEqual(result.action, "买卖成交")
        sold, bought = list(self.db.execute("SELECT * FROM fills WHERE id>1 ORDER BY id"))
        self.assertEqual(result.thought,
                         f"卖出 513050 {sold['qty']}份 ｜ 买入 513100 {bought['qty']}份")
        self.assertTrue(store.verify(self.db))

    def test_legacy_uses_same_tick_fills_and_leaves_ambiguous_signals_unverified(self):
        frame = {c: self.quote(c) for c in ("600000", "600001")}
        self.agent._execute_all(self.now, [Decision("买入", c) for c in frame], frame)
        for offset, side in [(0, "买入"), (10, "买入"), (20, "卖出")]:
            store.log_heartbeat(self.db, self.ts + offset, self.day, 600, 1, "信号",
                                "旧策略依据", side, self.agent.account, frame)
        self.agent._maybe_heartbeat(self.now + timedelta(seconds=30), frame, "测试",
                                    Decision("未成交", thought="缺少报价"))
        new, unfilled, unknown, confirmed = store.recent_heartbeat(self.db)
        self.assertEqual(new["thought"], "缺少报价")
        self.assertEqual(unfilled["action"], "未成交")
        self.assertEqual(unknown["thought"], "历史信号，未核实成交")
        self.assertEqual(confirmed["action"], "买入")
        for c, p in self.agent.account.positions.items():
            self.assertIn(f"{c} {p.qty}股", confirmed["thought"])
        self.assertIn("旧策略依据", confirmed["detail"])
        self.assertEqual(self.db.execute("SELECT action FROM heartbeat WHERE id=3").fetchone()[0],
                         "卖出")
