import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from arena import minute_history as mh


class TestMinuteHistory(unittest.TestCase):
    def test_complete_days_are_not_overwritten(self):
        day = "2026-12-21"
        old = "2026-12-18"
        saved = dict(code="600467", day=day, prev=3220, source="test", points=[[570,3090]])
        rows = [dict(saved, code="000001"), dict(saved, day=old), saved]
        # 同一次请求返回多个日期，不重复写入已完整归档的日期。
        with patch.object(mh, "targets", return_value={"600467":{day, old}}), \
             patch.object(mh.minute_archive,"load", side_effect=lambda c,d:
                 {"prev":3150, "points":[] if d==day else [[0,1]]*242}), \
             patch.object(mh.minute_sources, "fetch_days", return_value=rows) as fetch, \
             patch.object(mh.minute_archive, "save_history") as write:
            result = mh.backfill([], date.fromisoformat(day))
        self.assertEqual(result, dict(fetched=1, saved=1, unavailable=[]))
        fetch.assert_called_once_with("600467")
        write.assert_called_once_with(saved)

    def test_no_substitution_on_empty_response(self):
        day = "2026-12-21"
        with patch.object(mh, "targets", return_value={"600467":{day}}), \
             patch.object(mh.minute_archive,"load", return_value={"points":[]}), \
             patch.object(mh.minute_sources, "fetch_days", return_value=[]), \
             patch.object(mh.minute_archive, "save_history") as write:
            result = mh.backfill([], date.fromisoformat(day))
        write.assert_not_called()
        self.assertEqual(result["unavailable"], [("600467",day)])

    def test_held_symbols_and_neighbour_dates_share_one_request_per_code(self):
        today = date(2026, 11, 13)
        days = [f"2026-11-{d:02d}" for d in (6, 9, 10, 11, 12, 13)]
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(mh.minute_archive, "DB", Path(temp) / "minutes.sqlite3"):
            path = Path(temp) / "ledger.sqlite3"
            with closing(mh.store.connect(path)) as db, db:
                db.executemany("INSERT INTO days(day) VALUES(?)", [(d,) for d in days])
                for code, day in (("600001", days[3]), ("600002", "2026-10-08"),
                                  ("600003", "2026-11-16"), ("invalid", days[2])):
                    start, _ = mh.clock.day_bounds(date.fromisoformat(day))
                    db.execute("INSERT INTO fills(code,day,ts) VALUES(?,?,?)", (code, day, start + 36000))
                mh.store.put(db, "account", {"positions": {
                    "600002": {"qty": 100}, "600004": {"qty": 0}, "bad": {"qty": 100}}})
            other = Path(temp) / "second.sqlite3"
            with closing(mh.store.connect(other)) as db, db:
                mh.store.put(db, "account", {"positions": {"600001": {"qty": 100}}})
            paths = [path, other]
            original = [p.read_bytes() for p in paths]
            expected = {c: set(days[-5:]) for c in ("600001", "600002")}
            self.assertEqual(mh.targets(paths, today), expected)
            points = [[m, 12000] for m in (*range(570, 691), *range(780, 901))]

            def source(code):
                return [dict(code=code, day=d, prev=11900, points=points, source="测试行情")
                        for d in days[-5:]]

            mh.minute_archive.save_history(source("600001")[2])
            with patch.object(mh.minute_sources, "fetch_days", side_effect=source) as fetch:
                result = mh.backfill(paths, today)
                self.assertEqual(result, dict(fetched=2, saved=9, unavailable=[]))
                for code, dates in expected.items():
                    for day in dates:
                        self.assertEqual(mh.minute_archive.load(code, day)["points"], points)
                self.assertEqual(mh.backfill(paths, today)["fetched"], 0)
                self.assertEqual(fetch.call_count, 2)
            self.assertEqual(original, [p.read_bytes() for p in paths])

    def test_short_ledger_uses_known_dates_before_its_first_trade(self):
        today = date(2026, 11, 13)
        days = [f"2026-11-{d:02d}" for d in (6, 9, 10, 11, 12, 13)]
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(mh.databank, "DB", Path(temp) / "daily.sqlite3"):
            ledger = Path(temp) / "ledger.sqlite3"
            with closing(mh.store.connect(ledger)) as db, db:
                start, _ = mh.clock.day_bounds(today)
                db.execute("INSERT INTO fills(code,day,ts) VALUES(?,?,?)",
                           ("600001", today.isoformat(), start + 36000))
            with closing(sqlite3.connect(mh.databank.DB)) as db, db:
                db.execute("CREATE TABLE bars(day TEXT, code TEXT)")
                db.executemany("INSERT INTO bars VALUES(?,?)", [(d, "600002") for d in days])
            self.assertEqual(mh.targets([ledger], today), {"600001": set(days[-5:])})

    def test_keep_only_matching_recent_observations_and_skip_duplicate_partial_data(self):
        code = "600001"
        wanted = {"2026-11-11", "2026-11-13"}
        item = dict(code=code, prev=11800, source="测试行情", points=[[570, 12000]])
        rows = [dict(item, day=day) for day in ("2026-10-01", "2026-11-10", "2026-11-11",
                                                 "2026-11-12", "2026-11-13", "2026-11-16")]
        rows.extend([dict(item, code="600002", day="2026-11-09"), dict(item, day="2026-11-09", points=[])])
        with patch.object(mh, "targets", return_value={code: wanted}), \
             patch.object(mh.minute_archive, "load", side_effect=lambda c, d:
                          item if d == "2026-11-11" else {"points": []}), \
             patch.object(mh.minute_sources, "fetch_days", return_value=rows), \
             patch.object(mh.minute_archive, "save_history") as write:
            result = mh.backfill([], date(2026, 11, 13))
        self.assertEqual(result, dict(fetched=1, saved=3, unavailable=[]))
        self.assertEqual([c.args[0]["day"] for c in write.call_args_list],
                         ["2026-11-10", "2026-11-12", "2026-11-13"])

    def test_preopen_queue_stops_before_requesting_during_session(self):
        with patch.object(mh, "targets", return_value={"600001": {"2026-11-11"}}), \
             patch.object(mh.minute_archive, "load", return_value={"points": []}), \
             patch.object(mh.clock, "clock", return_value=datetime(2026, 11, 12, 9)), \
             patch.object(mh.minute_sources, "fetch_days") as fetch:
            result = mh.backfill([], date(2026, 11, 11), threading.Event())
        fetch.assert_not_called()
        self.assertEqual(result["fetched"], 0)
