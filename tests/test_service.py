"""只用临时库和模拟网络，检查后台服务及巡检数据一致性。"""
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import app
from arena import clock, config, market, store, universe
from arena.account import Account, Position
from arena.agent import Agent
from arena.master import Master


class TestService(unittest.TestCase):
    def test_single_writer_and_release(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "service.lock"
            with app.instance_lock(path) as first, app.instance_lock(path) as second:
                self.assertTrue(first)
                self.assertFalse(second)
            with app.instance_lock(path) as again:
                self.assertTrue(again)

    def test_network_warning_limited_and_redacted(self):
        with patch.object(clock, "_warned_at", {}), \
             patch.object(clock, "getproxies", return_value={"https": "http://private"}), \
             patch.object(clock, "urlopen", side_effect=URLError(ConnectionResetError(10054, "reset"))), \
             self.assertLogs(level="WARNING") as logs:
            for _ in range(5):
                with self.assertRaises(URLError):
                    clock.download("https://example.test/private")
        self.assertEqual(len(logs.output), 1)
        self.assertIn("10054", logs.output[0])
        self.assertNotIn("private", logs.output[0])

    def test_offline_first_boot_does_not_claim_success(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(universe, "CACHE", Path(tmp) / "universe.json"), \
             patch.object(universe, "DATA", Path(tmp)), \
             patch.object(universe, "_state", None), \
             patch.object(universe, "MAX_PAGES", 1), patch.object(universe, "MIN_ACCEPT", 1):
            with self.assertLogs("universe", "WARNING"):
                universe.refresh(fetch=lambda *_: b"[]")
            self.assertFalse(universe.status()["ready"])
            universe.refresh(fetch=lambda *_: '[{"code":"600016","name":"民生银行"}]'.encode())
            self.assertEqual(universe.status()["day"], clock.clock().date().isoformat())

    def test_detail_is_one_snapshot_even_if_writer_commits(self):
        with tempfile.TemporaryDirectory() as root, patch.object(config, "AGENTS_DIR", Path(root)):
            quotes = market.QuoteCache()
            agent = Agent(config.AgentSpec("low", "低位挖掘", "low_dig"), quotes, threading.Event())
            master = Master([agent], quotes)
            with closing(store.connect(agent.db_path)) as writer:
                old = Account(cash=15804)
                old.positions["600016"] = Position("600016", "民生银行", 87400, 3430,
                                                   1, "2026-12-18", 3430, "low_dig")
                with writer:
                    store.save(writer, old)
                read = agent.read_snapshot

                def concurrent_commit(db, frame):
                    with writer:
                        store.save(writer, Account())
                    return read(db, frame)

                with patch.object(agent, "read_snapshot", side_effect=concurrent_commit), \
                     patch.object(master, "_db_status", return_value={}):
                    detail = master.agent_detail("low")
                self.assertEqual(detail["cash"], 15804)
                self.assertEqual(detail["positions"], 1)
                self.assertEqual(detail["positions_detail"][0]["qty"], 87400)
                self.assertEqual(detail["candidates"]["holding"], ["600016"])
                self.assertEqual(agent.snapshot()["positions"], 0)

    def test_unavailable_ledger_is_not_an_empty_portfolio(self):
        with tempfile.TemporaryDirectory() as root, patch.object(config, "AGENTS_DIR", Path(root)):
            quotes = market.QuoteCache()
            agent = Agent(config.AgentSpec("low", "低位挖掘", "low_dig"), quotes, threading.Event())
            with closing(store.connect(agent.db_path)):
                with self.assertRaises(ValueError):
                    Master([agent], quotes).agent_detail("low")
