"""仅用临时库和构造的带时标行情，不依赖浏览器、在线服务或真实账本。"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, minute_archive as archive, store


DAY = "2026-12-21"
BASE = datetime(2026, 12, 21, tzinfo=clock.CN)


def quote(code, minute, second=0, px=12340, prev=12200):
    ts = int((BASE + timedelta(minutes=minute, seconds=second)).timestamp())
    return SimpleNamespace(code=code, ts=ts, last=px, prev=prev)


class MinuteArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        db = patch.object(archive, "DB", self.root / "quant" / "minutes.sqlite3")
        db.start()
        self.addCleanup(db.stop)
        self.s = archive._Sampler()
        self.version = 0

    def capture(self, minute, *quotes, second=59):
        now = BASE + timedelta(minutes=minute, seconds=second)
        self.version += 1
        self.s.capture(now, ({q.code: q for q in quotes}, self.version, int(now.timestamp())))
        self.s.flush(now)

    def test_empty_and_clock_validation(self):
        self.assertEqual(archive.load("000001", DAY),
                         dict(code="000001", day=DAY, points=[], prev=0, source=""))
        self.assertFalse(archive.DB.exists())
        self.capture(570, quote("000001", -1), quote("000002", 569),
                     quote("000003", 570, px=0), quote("000004", 580))
        with patch.object(clock, "cached_calendar_day", return_value=(False, "休市")):
            self.capture(600, quote("000001", 600))
        self.capture(770, quote("000002", 691), quote("000003", 769))
        self.capture(940, quote("000001", 901))
        self.assertFalse(archive.DB.exists())

    def test_latest_observation_etf_and_gap(self):
        self.capture(570, quote("000001", 570, 10), quote("513500", 570, 50, 1201, 1200))
        self.capture(570, quote("000001", 570, 58, 12350))
        self.capture(571, quote("000001", 570, 20, 12345))
        self.capture(698, quote("000001", 690))
        self.capture(780, quote("000001", 780))
        self.capture(903, quote("000001", 900))
        record = archive.load("000001", DAY)
        self.assertEqual(record["points"], [[570, 12350], [690, 12340], [780, 12340], [900, 12340]])
        self.assertEqual(record["source"], "本地行情快照")
        self.assertEqual(record["prev"], 12200)
        self.assertEqual(archive.load("513500", DAY)["points"], [[570, 1201]])
        self.s = archive._Sampler()
        self.capture(571, quote("000001", 570, 55))
        self.assertEqual(archive.load("000001", DAY)["points"][0], [570, 12350])

    def test_partial_history_patch_and_local_updates(self):
        self.capture(572, quote("600001", 571, px=11950))
        data = dict(code="600001", day=DAY, source="公开源", prev=12210,
                    points=[[570, 11940], [571, 11970], [777, 11000], [780, 0]])
        archive.save_history(data)
        archive.save_history(dict(data, prev=0, points=[[573, 12005]]))
        self.capture(574, quote("600001", 571, second=59, px=11960))
        self.capture(575, quote("600001", 574, px=12010))
        self.assertEqual(archive.load("600001", DAY),
                         dict(data, points=[[570, 11940], [571, 11970], [573, 12005], [574, 12010]]))
        self.assertFalse(archive.load("600001", "2026-12-18")["points"])

    def test_late_frame_updates_only_its_own_minute(self):
        self.capture(570, quote("000001", 570, 51))
        self.capture(571, quote("000001", 571, 10, 12380))
        self.capture(571, quote("000001", 570, 55, 12370))
        self.capture(572, quote("000001", 571, 1))
        self.assertEqual(archive.load("000001", DAY)["points"], [[570, 12370], [571, 12380]])

    def test_retention_preserves_fills_and_skips_missing_ledgers(self):
        self.capture(571, quote("000001", 570), quote("513500", 570), quote("600001", 570))
        with archive._writer() as db:
            db.executemany("INSERT INTO full_days VALUES (?)",
                           [(d,) for d in (20261222, 20261223, 20261224, 20261225, 20261228, 20261229)])
        agents = []
        for c in ("000001", "513500"):
            path = self.root / (c + ".sqlite3")
            agents.append(SimpleNamespace(db_path=path))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE fills(code TEXT, ts INTEGER)")
                db.execute("INSERT INTO fills VALUES(?,?)", (c, quote(c, 660).ts))
        archive._prune(agents)
        self.assertTrue(archive.load("600001", DAY)["points"])
        with archive._writer() as db:
            db.execute("INSERT INTO full_days VALUES(20261230)")
        with self.assertRaises(sqlite3.OperationalError):
            archive._prune(agents + [SimpleNamespace(db_path=self.root / "missing")])
        self.assertTrue(archive.load("600001", DAY)["points"])
        archive._prune(agents)
        self.assertFalse(archive.load("600001", DAY)["points"])
        for c in ("000001", "513500"):
            self.assertEqual(archive.load(c, DAY)["points"], [[570, 12340]])

    def test_keeper_flush_on_shutdown_without_browser(self):
        t = BASE + timedelta(minutes=605)
        q = quote("600000", 605)
        cache = SimpleNamespace(published_frame=lambda: ({q.code: q}, 1, q.ts))
        event = SimpleNamespace(is_set=lambda: False, wait=lambda timeout: True)
        with patch.object(clock, "clock", return_value=t):
            archive.keeper(event, cache, [])
        self.assertEqual(archive.load(q.code, DAY)["points"], [[605, 12340]])

    def expired_samples(self, codes):
        with archive._writer() as db:
            db.executemany("INSERT INTO full_days VALUES (?)", [(d,) for d in
                (20261221, 20261222, 20261223, 20261224, 20261225, 20261228, 20261229, 20261230)])
            db.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?)",
                [(d, m, code, 0, 12340, 12200) for d in (20261221, 20261222)
                 for m in (570, 899, 900) for code in codes])

    def ledger(self, key):
        agent = SimpleNamespace(db_path=self.root / (key + ".sqlite3"))
        db = store.connect(agent.db_path)
        self.addCleanup(db.close)
        with db:
            db.executemany("INSERT INTO days(day,equity) VALUES(?,30000000)",
                [(f"2026-12-{d}",) for d in (11, 14, 15, 16, 17, 18, 21, 22)])
        return agent, db

    @staticmethod
    def trade(db, code, day, qty):
        ts = int(BASE.replace(day=day, hour=10).timestamp())
        db.execute("INSERT INTO fills(ts,day,code,side,qty) VALUES(?,?,?,?,?)",
                   (ts, f"2026-12-{day}", f"{code:06d}", "买入" if qty > 0 else "卖出", abs(qty)))

    def test_greedy_holding_and_exit_days_survive_without_daily_records(self):
        self.expired_samples((1, 2, 3))
        agent, _ = self.ledger("one")
        _, db = self.ledger("greedy")
        with db:
            db.execute("DELETE FROM days")
            self.trade(db, 1, 18, 100)
            self.trade(db, 1, 22, -100)
            self.trade(db, 2, 18, 100)
            self.trade(db, 2, 21, -100)
        before = list(db.iterdump())
        archive._prune([agent])
        self.assertEqual(before, list(db.iterdump()))
        for code in (1, 2, 3):
            points = archive.load(f"{code:06d}", DAY)["points"]
            self.assertEqual(len(points), 3 if code in (1, 2) else 0)

    def test_old_holding_days_trade_neighbors_and_observation_closes_survive(self):
        self.expired_samples(range(1, 12))
        agent, db = self.ledger("one")
        with db:
            for c in range(1, 9):
                self.trade(db, c, 11, 200 if c in (1, 7) else 100)
            self.trade(db, 1, 18, -100)  # 21 日仍有一手，后来卖完也必须保留整天
            self.trade(db, 1, 22, -100)
            for c, sold in ((2, 18), (3, 16), (4, 14), (5, 17), (6, 15)):
                self.trade(db, c, sold, -100)
            self.trade(db, 7, 16, -100)  # 前第三日只有部分卖出
            self.trade(db, 7, 17, -100)
            self.trade(db, 8, 16, -100)  # 同一日真实清仓再买入
            self.trade(db, 8, 16, 100)
            self.trade(db, 8, 17, -100)
            self.trade(db, 9, 21, 100)
            self.trade(db, 9, 21, -100)
            self.trade(db, 10, 22, 100)  # 21 日为建仓前一交易日，2 号标的在上周五清仓
        raw = list(db.iterdump())
        archive._prune([agent])
        self.assertEqual(raw, list(db.iterdump()))
        for c in range(1, 12):
            with self.subTest(code=c):
                expected = [570, 899, 900] if c in (1, 2, 9, 10) else [900] if c in (3, 4, 8) else []
                record = archive.load(f"{c:06d}", DAY)
                self.assertEqual([m for m, px in record["points"]], expected)
                self.assertEqual(len(archive.load(f"{c:06d}", "2026-12-22")["points"]), 3)
        with closing(store.connect(archive.DB, read_only=True)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM full_days").fetchone()[0], 7)

    def test_committed_position_in_another_ledger_overrides_close_only(self):
        self.expired_samples((1, 2))
        agent, first = self.ledger("one")
        other, second = self.ledger("two")
        with first:
            self.trade(first, 1, 14, 100)
            self.trade(first, 1, 18, -100)
        with second:
            self.trade(second, 1, 11, 100)
        self.trade(second, 1, 17, -100)  # 尚未提交，读取端看不到
        try:
            archive._prune([agent, other])
        finally:
            second.rollback()
        self.assertEqual(len(archive.load("000001", DAY)["points"]), 3)
        self.assertEqual(archive.load("000002", DAY)["points"], [])
