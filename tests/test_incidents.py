"""用临时账本验证异常生命周期，不对正在运行的模拟账户注入故障。"""
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from arena import config, market, store
from arena.agent import Agent
from arena.master import Master


class TestIncidents(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        for target, key in ((config, "AGENTS_DIR"), (store, "DATA")):
            p = patch.object(target, key, self.root)
            p.start()
            self.addCleanup(p.stop)
        self.quotes = market.QuoteCache()
        self.agent = self.create_agent()
        self.db = self.agent.db
        self.agent._bootstrap()

    def create_agent(self):
        a = Agent(config.AgentSpec("low", "低位挖掘", "low_dig"),
                  self.quotes, threading.Event())
        a.db = store.connect(a.db_path)
        self.addCleanup(a.db.close)
        a.account = store.load(a.db)
        return a

    def cycle(self, ts, failure=None, decision=False):
        def tick():
            if decision:
                self.agent.decision_runs += 1
            if failure:
                raise ValueError(failure)
            self.agent.status = "交易中" if decision else "待新帧"

        with patch.object(self.agent, "_tick", side_effect=tick), \
             patch("arena.agent.time") as timer, patch.object(self.agent.log, "exception"):
            timer.time.return_value = ts
            self.agent._cycle()

    def detail(self):
        m = Master([self.agent], self.quotes)
        with patch.object(m, "_db_status", return_value={}):
            return m.agent_detail("low")

    def test_repeat_recover_and_recur(self):
        self.cycle(100, "报价失败")
        self.cycle(110, "报价失败")
        d = self.detail()
        self.assertEqual(d["error"], "ValueError: 报价失败")
        event, = d["incidents"]["current"]
        self.assertEqual((event["started_at"], event["last_at"], event["count"]), (100, 110, 2))
        self.assertIsNone(event["recovered_at"])
        self.cycle(123)
        d = self.detail()
        self.assertFalse(d["error"] or d["last_error_meta"] or d["incidents"]["current"])
        self.assertEqual(d["incidents"]["history"][0]["recovered_at"], 123)
        self.cycle(135, "报价失败")
        self.cycle(145)
        self.cycle(155)
        h = self.detail()["incidents"]["history"]
        self.assertEqual([(e["started_at"], e["recovered_at"]) for e in h], [(135,145),(100,123)])

    def test_restart_and_waiting_for_quotes_do_not_clear_decision_failure(self):
        self.cycle(20, "策略失败", True)
        self.agent = self.create_agent()
        self.agent._bootstrap()
        self.assertTrue(self.agent.snapshot()["error"])
        self.cycle(30, "其他错误")
        self.assertEqual(len(self.detail()["incidents"]["current"]), 2)
        self.cycle(40)
        self.assertIn("策略失败", self.agent.snapshot()["error"])
        self.cycle(50, decision=True)
        d = self.detail()
        self.assertFalse(d["error"])
        self.assertEqual([e["recovered_at"] for e in d["incidents"]["history"]], [50,40])

    def test_bootstrap_failure_survives_watchdog_replacement(self):
        fresh = Agent(self.agent.spec, self.quotes, threading.Event())
        with patch.object(fresh, "_bootstrap", side_effect=RuntimeError("初始化异常")), \
             self.assertLogs("agent.low", level="ERROR"):
            fresh.run()
        self.agent = self.create_agent()
        self.agent._bootstrap()
        self.assertIn("初始化异常", self.detail()["error"])
        self.cycle(2000000000)
        self.assertFalse(self.detail()["incidents"]["current"])

    def test_legacy_evidence_is_separate_from_new_incidents(self):
        message = "NameError: name 'CN' is not defined"
        stamp = "2026-12-17 22:36:07"
        ts = int(datetime.fromisoformat(stamp).timestamp())
        (self.root / "service.log").write_text(
            stamp + ",809 ERROR tick failed\nTraceback\n" + message + "\n", encoding="utf8")
        with self.db:
            store.put(self.db, "last_error", message)
            self.db.execute("INSERT INTO heartbeat(ts) VALUES(?)", (ts + 21,))
        self.agent._bootstrap()
        self.cycle(ts + 50)
        report = store.incident_report(self.db)
        self.assertFalse(report["current"] or report["history"])
        self.assertEqual(report["legacy"], message)
        self.assertEqual(report["legacy_evidence"], dict(
            first_log_at=ts, last_log_at=ts, next_heartbeat_at=ts + 21))
