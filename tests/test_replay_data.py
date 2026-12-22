"""回放存档和 CSV 往返核对，临时目录内运行。"""
import csv
import io
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, time
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from arena import replay_data, replays


class TestReplayData(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        output = patch.object(replays, "OUTPUT", Path(temp.name) / "资金曲线视频")
        output.start()
        self.addCleanup(output.stop)
        self.day = date(2026, 12, 21)

    def snapshot(self, end=900):
        return dict(day=self.day.isoformat(), end=end, series=[
            dict(id="b", name="低位,挖掘", color="#ffffff", base=100000,
                 points={m: 100000 + m for m in range(540, end + 1) if m != 541}),
            dict(id="a", name="=test", color="#000000", base=0,
                 points={540: 0, 541: -1, end: 1})])

    def test_unknown_date_does_not_create_database(self):
        self.assertEqual(replay_data.days(), [])
        self.assertEqual(replay_data.coverage(), {})
        self.assertIsNone(replay_data.load(self.day))
        self.assertEqual(replay_data.export_csv(self.day), b"")
        replay_data.prune(self.day)
        self.assertFalse(replays.OUTPUT.exists())

    def test_empty_archive_and_foreign_database_are_safe(self):
        replays.OUTPUT.mkdir()
        path = replays.OUTPUT / "分钟数据.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE curve(day TEXT, m INTEGER, equity INTEGER)")
            self.assertEqual(replay_data.days(), [])
            self.assertEqual(replay_data.coverage(), {})
            self.assertIsNone(replay_data.load(self.day))
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            replay_data.save(self.snapshot())
        with self.assertRaises(ValueError):
            replay_data.prune(self.day)
        self.assertEqual(path.read_bytes(), before)

    def test_coverage_counts_each_incomplete_minute_once_and_preserves_zero(self):
        complete = self.snapshot()
        complete["day"] = "2026-12-18"
        for series in complete["series"]:
            series["points"] = dict.fromkeys(range(540, 901), 0)
        replay_data.save(complete)
        partial = self.snapshot(544)
        a, b = partial["series"]
        a["points"] = {540: 0, 541: 1, 542: None, 543: -1, 544: 1}
        b["points"] = {540: 0, 544: 2}
        partial["series"].append(dict(a, id="c", points={540: 0, 541: 2, 544: 3}))
        replay_data.save(partial)
        with patch.object(replay_data, "_reader", wraps=replay_data._reader) as reader:
            result = replay_data.coverage()
            reader.assert_called_once()
        # 09:01 缺 1，09:02 缺全体 3，09:03 缺 2。09:00 虽全是零，仍是完整分钟。
        self.assertEqual(result, {
            "2026-12-21": dict(end=544, missing_minutes=3, missing_cells=6, agent_count=3),
            "2026-12-18": dict(end=900, missing_minutes=0, missing_cells=0, agent_count=2),
        })
        self.assertEqual(list(result), replay_data.days())

    def test_coverage_no_observed_points(self):
        snapshot = self.snapshot(541)
        for series in snapshot["series"]:
            series["points"] = {}
        replay_data.save(snapshot)
        self.assertEqual(replay_data.coverage(), {
            "2026-12-21": dict(end=541, missing_minutes=2, missing_cells=4, agent_count=2)})

    def test_full_csv_exact_round_trip(self):
        source = self.snapshot()
        replay_data.save(source)
        self.assertEqual(replay_data.load(self.day), source)
        payload = replay_data.export_csv(self.day)
        self.assertTrue(payload.startswith(b"\xef\xbb\xbf"))
        rows = list(csv.reader(io.StringIO(payload.decode("utf-8-sig"))))
        self.assertEqual(rows.pop(0), ["日期", "北京时间", "权益（元）·低位,挖掘", "权益（元）·=test"])
        self.assertEqual(len(rows), 361)
        self.assertEqual(rows[0][3], "0.00")
        self.assertEqual(rows[1][2:], ["", "-0.01"])
        self.assertEqual(rows[180][1], "12:00")
        self.assertEqual(rows[-1][1:], ["15:00", "1009.00", "0.01"])
        sums = [0, 0]
        for m, row in enumerate(rows, start=540):
            self.assertEqual(date.fromisoformat(row[0]), self.day)
            self.assertEqual(time.fromisoformat(row[1]), time(m // 60, m % 60))
            for i, s in enumerate(source["series"]):
                cell = row[2 + i]
                cents = Decimal(cell) * 100 if cell else None
                self.assertEqual(cents, s["points"].get(m))
                if cents is not None:
                    sums[i] += cents
        self.assertEqual(sums, [sum(s["points"].values()) for s in source["series"]])

    def test_partial_final_and_failed_replacement(self):
        early, final = self.snapshot(600), self.snapshot()
        replay_data.save(early)
        self.assertEqual(replay_data.load(self.day), early)
        rows = replay_data.export_csv(self.day).decode("utf-8-sig").splitlines()
        self.assertEqual(len(rows), 62)
        self.assertIn(",10:00,", rows[-1])
        replay_data.save(final)
        replay_data.save(early)
        self.assertEqual(replay_data.load(self.day), final)
        broken = self.snapshot()
        broken["series"][1]["id"] = "b"
        with self.assertRaises(sqlite3.IntegrityError):
            replay_data.save(broken)
        self.assertEqual(replay_data.load(self.day), final)
        self.assertEqual(replay_data.days(), [self.day.isoformat()])

    def test_keep_seven_workdays_including_sparse_days(self):
        dates = [date(2026, 12, d) for d in (21, 18, 17, 16, 15, 14, 11, 10)]
        for day in reversed(dates):
            replay_data.save(dict(self.snapshot(542), day=day.isoformat()))
        replay_data.prune(self.day)
        self.assertEqual(replay_data.days(), [d.isoformat() for d in dates[:7]])
        self.assertIsNone(replay_data.load(dates[-1]))
        with closing(sqlite3.connect(replays.OUTPUT / "分钟数据.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM replay_agents").fetchone()[0], 14)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM replay_points").fetchone()[0], 35)

