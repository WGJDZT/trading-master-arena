"""只在临时目录验证盘后备份与失败重试。"""
import json
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, ledger_backup, store
from arena.account import Account, Fill


class LedgerBackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.output = self.root / "账本备份"
        for override in (patch.object(ledger_backup, "OUTPUT", self.output),
                         patch.object(clock, "_CAL_CACHE", {})):
            override.start()
            self.addCleanup(override.stop)
        self.now = datetime(2026, 12, 21, 15, 31, tzinfo=clock.CN)
        self.day = self.now.date().isoformat()
        self.daily = self.output / self.day
        self.agents = []
        self.sources = {}
        for key in ("one", "two"):
            path = self.root / (key + ".sqlite3")
            spec = SimpleNamespace(id=key, name="样本" + key, strategy="test_" + key)
            strategy = SimpleNamespace(version="1.0", params={"size": 99})
            self.agents.append(SimpleNamespace(spec=spec, strategy=strategy, db_path=path))
            # 保持 WAL 写端连接，证明快照包含未 checkpoint 的已提交交易和复盘数据。
            db = self.sources[key] = store.connect(path)
            self.addCleanup(db.close)
            with db:
                account = Account(day=self.day)
                store.save(db, account)
                store.save_day(db, self.day, account, {})
                store.put(db, "settled", self.day)
                store.put(db, "reviewed", self.day)
                store.put(db, "params", {"size": 3})
                store.save_review(db, dict(ts=int(self.now.timestamp()), day=self.day,
                                           agent_id=key, wins=0, losses=0, win_rate=0,
                                           pnl=0, max_dd_bp=0, summary="完成", tuning="", report=""))

    def backup(self, **kwargs):
        return ledger_backup.run_once(self.agents, now=self.now, **kwargs)

    def test_only_after_all_settlements_and_reviews(self):
        with patch.object(store, "connect", side_effect=AssertionError("盘中不得读账")) as read:
            for t in (self.now.replace(hour=10), self.now.replace(minute=29), self.now.replace(day=20)):
                self.assertEqual(ledger_backup.run_once(self.agents, now=t)["state"], "idle")
            read.assert_not_called()
        db = self.sources["two"]
        for flag in ("settled", "reviewed"):
            with db:
                store.put(db, flag, "2026-12-18")
            waiting = self.backup()
            self.assertEqual((waiting["state"], waiting["pending"]), ("waiting", ["two"]))
            with db:
                store.put(db, flag, self.day)
        with db:
            db.execute("DELETE FROM reviews")
        self.assertEqual(self.backup()["state"], "waiting")
        self.assertFalse(self.output.exists())

    def test_readonly_wal_snapshot_and_version_snapshot_survive_restart(self):
        opened = []
        real = store.connect

        def strict(path, read_only=False):
            self.assertTrue(read_only)
            opened.append(path)
            return real(path, read_only=read_only)

        traces = []
        with patch.object(store, "connect", strict):
            status = self.backup(publish=traces.append)
        self.assertEqual((status["state"], status["ok"], status["total"]), ("ready", 2, 2), status)
        self.assertIn(self.agents[0].db_path, opened)
        self.assertEqual(traces[-1], status)
        self.assertEqual(traces[0]["ok"], 0)
        self.assertEqual({p.name for p in self.daily.iterdir()},
                         {"one.sqlite3", "two.sqlite3", "versions.json"})
        snapshot = self.daily / "one.sqlite3"
        with closing(store.connect(snapshot, read_only=True)) as db:
            self.assertTrue(store.verify(db))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(store.meta(db, "params"), {"size": 3})
            self.assertEqual(store.review_rows(db)[0]["agent_id"], "one")
        metadata = self.daily / "versions.json"
        versions = json.loads(metadata.read_text(encoding="utf-8"))
        self.assertEqual(versions["day"], self.day)
        self.assertEqual(versions["agents"]["one"], dict(name="样本one", strategy="test_one",
                                                         version="1.0", params={"size": 3}))
        first = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.daily.iterdir()}
        self.agents[0].strategy.version = "2.0"
        source = self.sources["one"]
        with source:
            store.put(source, "params", {"size": 4})
        self.assertEqual(self.backup()["state"], "ready")
        for path, original in first.items():
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), original)
        self.assertEqual(store.meta(source, "params"), {"size": 4})

    def test_failed_verification_does_not_publish_and_can_retry(self):
        db = self.sources["two"]
        with db:
            store.save(db, Account(day=self.day, cash=1234))
        failed = self.backup()
        self.assertEqual((failed["state"], failed["ok"]), ("error", 1))
        self.assertIn("two", failed["errors"])
        self.assertEqual([p.name for p in self.daily.iterdir()], ["one.sqlite3"])
        self.assertEqual(store.load(db).cash, 1234)
        with db:
            store.save(db, Account(day=self.day))
        self.assertEqual(self.backup()["state"], "ready")
        self.assertTrue((self.daily / "versions.json").is_file())

    def test_snapshot_reads_committed_trades_not_an_uncommitted_transaction(self):
        db = self.sources["one"]
        account = Account(day=self.day)
        with db:
            for index, side in enumerate(("买入", "卖出"), 1):
                account.cash += (-10000 if index == 1 else 10000) - 5
                store.write_fill(db, Fill(index, int(self.now.timestamp()) - 3600 + index,
                                          self.day, "513310", "样本", side, 1000, 100, 10000,
                                          5, 0, 0, None if index == 1 else -10,
                                          account.cash, "测试成交", "样本策略"))
            account.realized, account.seq, account.total_cost = -10, 2, 10
            store.save(db, account)
            store.save_day(db, self.day, account, {})
        store.put(db, "params", {"size": 42})  # 让生产端模拟事务保持未提交
        self.assertTrue(db.in_transaction)
        self.assertEqual(self.backup()["state"], "ready")
        self.assertTrue(db.in_transaction)
        with closing(store.connect(self.daily / "one.sqlite3", read_only=True)) as snap:
            self.assertEqual(store.meta(snap, "params"), {"size": 3})
            self.assertEqual(store.load(snap).cash, account.cash)
            self.assertEqual(store.round_trips(snap)[0]["pnl"], -10)
            self.assertTrue(store.verify(snap))
        db.rollback()

    def test_missing_source_cancel_and_unrelated_file(self):
        source = self.agents[1].db_path
        missing = self.root / "missing.sqlite3"
        self.agents[1].db_path = missing
        self.assertEqual(self.backup()["state"], "error")
        self.assertFalse(missing.exists())
        self.agents[1].db_path = source
        stop = threading.Event()
        stop.set()
        self.assertNotEqual(self.backup(shutdown=stop)["state"], "ready")
        self.daily.mkdir(exist_ok=True, parents=True)
        user = self.daily / "two.sqlite3"
        user.write_bytes(b"unrelated")
        self.assertEqual(self.backup()["state"], "error")
        self.assertEqual(user.read_bytes(), b"unrelated")
        self.assertFalse((self.daily / "versions.json").exists())

    def test_keeper_retries_failed_backup_and_stops_rechecking_after_success(self):
        master = SimpleNamespace(agents=self.agents, diag={})
        stop = threading.Event()
        states = []

        def advance(seconds):
            states.append(master.diag["ledger_backup"]["state"])
            if len(states) == 3:
                stop.set()

        original = ledger_backup._versions
        attempts = []

        def fail_once(*args):
            attempts.append(True)
            if len(attempts) == 1:
                raise OSError("模拟磁盘暂时不可用")
            return original(*args)

        with patch.object(clock, "clock", return_value=self.now), \
                patch.object(stop, "wait", side_effect=advance), \
                patch.object(ledger_backup, "_versions", side_effect=fail_once), \
                self.assertLogs("arena.ledger_backup", level="WARNING"):
            ledger_backup.keeper(stop, master)
        self.assertEqual(states, ["error", "ready", "ready"])
        self.assertEqual(len(attempts), 2)
