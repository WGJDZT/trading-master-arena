"""复盘写入、重试和重启。只使用临时 WAL 账本和模拟报价。"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, market, store
from arena.account import Account
from arena.agent import Agent


DAY = "2026-12-21"
PREVIOUS = "2026-12-18"


class TestReviewAtomic(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "paper.sqlite3"
        self.db = store.connect(self.path)
        self.addCleanup(self.db.close)
        now = patch.object(clock, "clock", return_value=datetime(2026, 12, 21, 15, 31, tzinfo=clock.CN))
        now.start()
        self.addCleanup(now.stop)
        bought = datetime(2026, 12, 18, 10, 0, tzinfo=clock.CN)
        sold = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        account = Account(day=PREVIOUS)

        def quote(code, t):
            return market.Quote(code, int(t.timestamp()), "测试", 10000, 10000,
                                10000, 10100, 9900, 9990, 10010, 5000, 5000, 10000, 100000)

        # 五笔完整亏损触发实际多因子调参，每复盘一次目标增加 50bp。
        with self.db:
            for i in range(5):
                q = quote(f"60000{i}", bought)
                store.write_fill(self.db, account.buy(bought, q, "买入", "quant", budget=200000))
            store.save_day(self.db, PREVIOUS, account, {})
            account.roll_day(DAY, {}, base=store.settlement_base(self.db, DAY))
            for code in list(account.positions):
                store.write_fill(self.db, account.sell(sold, quote(code, sold), "卖出"))
            store.save(self.db, account)
            store.save_day(self.db, DAY, account, {})
            store.put(self.db, "settled", DAY)
            store.put(self.db, "reviewed", PREVIOUS)
        self.agent = self.restart()
        with self.db:
            store.put(self.db, "params", self.agent.strategy.params)

    def restart(self):
        spec = SimpleNamespace(id="test", name="测试", strategy="quant", market="stock",
                               params={"engine": "factor_multi"}, db_path=lambda: self.path)
        quotes = SimpleNamespace(get=lambda now: {}, version=lambda: 1)
        agent = Agent(spec, quotes, None)
        agent.db = self.db
        agent.account = store.load(self.db)
        agent._bootstrap()
        return agent

    def assert_uncommitted(self, db):
        self.assertEqual(store.meta(db, "params")["target_bp"], 400)
        self.assertEqual(store.meta(db, "reviewed"), PREVIOUS)
        self.assertEqual(store.review_rows(db), [])
        self.assertEqual(self.agent.strategy.params["target_bp"], 400)

    def assert_once(self):
        self.assertFalse(self.db.in_transaction)
        self.assertEqual(store.meta(self.db, "reviewed"), DAY)
        self.assertEqual(store.meta(self.db, "params")["target_bp"], 450)
        self.assertEqual(self.agent.strategy.params["target_bp"], 450)
        notes = store.review_rows(self.db)
        self.assertEqual(len(notes), 1)
        self.assertEqual((notes[0]["day"], notes[0]["losses"]), (DAY, 5))
        self.assertTrue(store.verify(self.db))

    def test_report_failure_does_not_publish_parameters_or_partial_note(self):
        save = store.save_review

        def interrupted(db, note):
            save(db, note)
            with closing(store.connect(self.path, read_only=True)) as observer:
                self.assert_uncommitted(observer)
            raise sqlite3.OperationalError("中断")

        with patch.object(store, "save_review", side_effect=interrupted):
            with self.assertRaises(sqlite3.OperationalError):
                self.agent._review(DAY)
        self.assertFalse(self.db.in_transaction)
        self.assert_uncommitted(self.db)
        self.agent._review(DAY)
        self.agent._review(DAY)
        self.assert_once()

    def test_final_write_failure_rolls_back_and_restart_retries_once(self):
        self.db.execute("""CREATE TEMP TRIGGER stop_review BEFORE INSERT ON meta
                           WHEN NEW.k = 'reviewed' BEGIN SELECT RAISE(ABORT,'中断'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.agent._review(DAY)
        self.assert_uncommitted(self.db)
        self.db.execute("DROP TRIGGER stop_review")
        self.agent = self.restart()
        self.agent._review(DAY)
        self.assert_once()

    def test_existing_note_without_marker_is_preserved_after_restart(self):
        self.agent._review(DAY)
        previous_notes = store.review_rows(self.db)
        days = list(self.db.execute("SELECT * FROM days ORDER BY day"))
        with self.db:
            store.put(self.db, "reviewed", PREVIOUS)
        self.agent = self.restart()
        with patch.object(self.agent, "_calendar", return_value=(True, "测试")), \
                patch.object(store, "save_review", side_effect=AssertionError("重复复盘")):
            self.agent._tick()
            self.agent._tick()
        self.assert_once()
        self.assertEqual(store.review_rows(self.db), previous_notes)
        self.assertEqual(list(self.db.execute("SELECT * FROM days ORDER BY day")), days)

    def test_busy_writer_does_not_leak_lock_or_retune(self):
        self.db.execute("PRAGMA busy_timeout=0")
        with closing(store.connect(self.path)) as other:
            other.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                self.agent._review(DAY)
            self.assertFalse(self.db.in_transaction)
            self.assert_uncommitted(self.db)
            other.rollback()
        self.agent._review(DAY)
        self.agent._review(PREVIOUS)
        self.assert_once()


if __name__ == "__main__":
    unittest.main()
