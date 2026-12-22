"""回放读取和保留测试。只使用临时账本与占位文件。"""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from arena import clock, config, replays


class TestReplays(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = date(2026, 12, 21)
        self.prev = date(2026, 12, 18)
        self.now = datetime(2026, 12, 21, 10, 0, tzinfo=clock.CN)
        for obj, field, val in (
            (config, "DATA", self.root),
            (config, "AGENTS_DIR", self.root / "agents"),
            (replays, "OUTPUT", self.root / "videos"),
            (clock, "_CAL_CACHE", {}),
        ):
            mock = patch.object(obj, field, val)
            mock.start()
            self.addCleanup(mock.stop)
        now = patch.object(clock, "clock", return_value=self.now)
        self.clock = now.start()
        self.addCleanup(now.stop)
        specs = [dict(id=n, name=n.upper(), color="#abcdef", strategy="quant",
                      enabled=n != "disabled") for n in ("first", "second", "disabled")]
        (self.root / "agents.json").write_text(json.dumps(specs), encoding="utf8")

    def ledger(self, agent, day, points):
        directory = config.AGENTS_DIR / agent
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "paper.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE curve(day TEXT,m INTEGER,equity INTEGER)")
            db.execute("CREATE TABLE days(day TEXT,base INTEGER,equity INTEGER)")
            db.executemany("INSERT INTO curve VALUES(?,?,?)",
                           [(day.isoformat(), m, v) for m, v in points.items()])
            db.executemany("INSERT INTO days VALUES(?,?,?)",
                           [("2026-12-18", 88888, 60000), ("2026-12-19", 0, 77777),
                            ("2026-12-21", 99999, 66000)])
        return path

    def test_workdays_skip_weekend_holiday_and_cached_closure_offline(self):
        clock._CAL_CACHE["2026-09-30"] = (False, "模拟休市")
        with patch.object(clock, "calendar_day", side_effect=AssertionError("联网")):
            self.assertEqual(replays.workdays(date(2026, 10, 8)), [
                date(2026, 10, 8), date(2026, 9, 29), date(2026, 9, 28),
                date(2026, 9, 24), date(2026, 9, 23), date(2026, 9, 22), date(2026, 9, 21)])
            self.assertEqual(replays.workdays(date(2026, 12, 20))[0], self.prev)

    def test_weekday_closure_survives_archive_process_restart(self):
        simulated = date(2027, 2, 17)
        self.assertEqual(replays.workdays(simulated)[0], simulated)
        replays.remember_closure(simulated)
        clock._CAL_CACHE.clear()
        self.assertEqual(replays.workdays(simulated)[0], date(2027, 2, 16))

    def test_closed_day_preserves_actual_minutes_and_gaps(self):
        first = self.ledger("first", self.prev, {539: 1, 540: 2, 550: 3, 720: 4, 900: 5, 901: 6})
        self.ledger("second", self.prev, {540: 8, 899: 9})
        self.ledger("disabled", self.prev, {540: 8, 900: 9})
        before = first.read_bytes()
        result = replays.load_day(self.prev)
        self.assertEqual(result["end"], 900)
        a, b = result["series"]
        self.assertEqual(a["points"], {540: 2, 550: 3, 720: 4, 900: 5})
        self.assertIsNone(b["points"].get(900))
        self.assertEqual(a["base"], config.INITIAL_CENTS)
        self.assertEqual(first.read_bytes(), before)

    def test_today_common_endpoint_and_previous_workday(self):
        self.ledger("first", self.day, {540: 10, 570: 11, 580: 12, 590: 13, 620: 14})
        self.ledger("second", self.day, {540: 15, 570: 16, 582: 17, 620: 18})
        result = replays.load_day(self.day)
        self.assertEqual(result["end"], 570)
        for s in result["series"]:
            self.assertEqual(s["base"], 60000)
            self.assertEqual(list(s["points"]), [540, 570])
        self.clock.return_value = self.now.replace(hour=8)
        self.assertIsNone(replays.load_day(self.day))

    def test_no_empty_weekend_or_initialization_replay(self):
        self.assertIsNone(replays.load_day(self.prev))
        self.assertFalse(config.AGENTS_DIR.exists())
        self.ledger("first", self.prev, {900: 30000000, 901: 30000000})
        self.assertIsNone(replays.load_day(self.prev))
        sunday = date(2026, 12, 20)
        self.ledger("second", sunday, {540: 30000000, 900: 30000000})
        self.assertIsNone(replays.load_day(sunday))
        self.assertIsNone(replays.load_day(date(2026, 12, 22)))

    def register(self, day, end=900):
        path = replays.path_for(day)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"placeholder")
        replays.mark_generated(day, end)
        return path

    def test_only_our_marked_videos_rolling_seven_workdays(self):
        keep = replays.workdays(self.day)
        for day in keep:
            self.register(day, 600 if day == self.day else 900)
        oldest = self.register(date(2026, 12, 10))
        future = self.register(date(2026, 12, 22))
        foreign = replays.path_for(date(2026, 12, 9))
        foreign.write_bytes(b"unrelated")
        other = replays.OUTPUT / "demo.mp4"
        other.write_bytes(b"unrelated")
        self.assertEqual(replays.video_end(self.day), 600)
        self.assertEqual(replays.list_videos(), [day.isoformat() for day in keep])
        replays.prune(self.day)
        self.assertFalse(oldest.exists())
        self.assertTrue(all(path.is_file() for path in (future, foreign, other)))
        self.assertTrue(all(replays.is_generated(day) for day in keep))
        self.assertEqual(replays.video_end(date(2026, 12, 10)), 0)

    def test_replacement_is_not_listed_or_pruned(self):
        day = date(2026, 12, 10)
        path = self.register(day)
        path.write_bytes(b"another creator")
        self.assertFalse(replays.is_generated(day))
        self.assertEqual(replays.list_videos(), [])
        replays.prune(self.day)
        self.assertEqual(path.read_bytes(), b"another creator")
        with self.assertRaises(ValueError):
            replays.mark_generated(day, 901)
        replays.mark_generated(day, 900)
        self.assertTrue(replays.is_generated(day))
        self.assertEqual(replays.video_end(day), 900)

