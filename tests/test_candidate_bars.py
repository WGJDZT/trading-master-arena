"""选股视野 K 线隔离测试。仅用临时公共库、内存报价和离线响应。"""
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import candidate_bars as bars, clock, databank, market, store


class TestCandidateBars(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.now = datetime(2026, 12, 21, 16, 20, tzinfo=clock.CN)
        self.stock = SimpleNamespace(spec=SimpleNamespace(id="gap"), t0=False)
        self.etf = SimpleNamespace(spec=SimpleNamespace(id="hft"), t0=True)
        self.frame = {}
        self.master = SimpleNamespace(agents=[self.stock, self.etf],
                                      quote_cache=SimpleNamespace(last=self.frame))
        for mock in (
                patch.object(clock, "clock", side_effect=lambda: self.now),
                patch.object(clock, "_CAL_CACHE", {}),
                patch.object(databank, "DB", root / "candles.db"),
                patch.object(bars, "_history", bars._History()),
                patch.object(clock, "calendar_day", side_effect=AssertionError("网络日历")),
                patch.object(market, "daily_history", side_effect=AssertionError("交易通道")),
                patch.object(store, "connect", side_effect=AssertionError("个体账本"))):
            mock.start()
            self.addCleanup(mock.stop)
        remote = patch.object(bars, "urlopen", side_effect=TimeoutError())
        self.remote = remote.start()
        self.addCleanup(remote.stop)

    def seed(self, code, day="2026-12-21", n=120):
        d = datetime.fromisoformat(day)
        rows = []
        while len(rows) < n:
            if bars._trading_day(d.date()):
                rows.append((d.date().isoformat(), code, 10000, 10020, 10060, 9900, 150000))
            d -= timedelta(days=1)
        with closing(sqlite3.connect(databank.DB)) as db, db:
            db.executescript(databank.SCHEMA)
            db.executemany("INSERT INTO bars VALUES (?,?,?,?,?,?,?)", rows)
            store.put(db, "refresh", {"day": day, "updated": int(self.now.replace(hour=9).timestamp())})

    def quote(self, code="600467", hour=15):
        self.frame[code] = market.Quote(
            code, int(self.now.replace(hour=hour).timestamp()), "测试", 10080, 10000,
            10010, 10100, 9900, 10070, 10090, 300, 400, 222222, 2100000)

    def get(self, code="600467", agent="gap"):
        return bars.read(self.master, agent, code)

    def done(self, *args):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            row = self.get(*args)
            if not row["pending"]:
                return row
            time.sleep(.005)
        self.fail("候选补查未结束")

    def test_untraded_chart_uses_public_database_and_frame_without_writes(self):
        self.seed("600467")
        self.quote()
        original = self.frame.copy()
        before = databank.DB.read_bytes()
        result = self.get()
        self.assertFalse(result["pending"])
        self.assertEqual(result["volume_unit"], "股")
        self.assertEqual(len(result["bars"]), 120)
        self.assertEqual(result["bars"][-1], dict(day="2026-12-21", open=10010, close=10080,
                                                    high=10100, low=9900, volume=222222, partial=False))
        self.assertEqual(original, self.frame)
        self.assertEqual(before, databank.DB.read_bytes())
        self.remote.assert_not_called()

    def test_date_validation_and_no_future_or_fabricated_values(self):
        self.now = self.now.replace(hour=10)
        self.seed("600467", n=125)
        with closing(sqlite3.connect(databank.DB)) as db, db:
            for d in ["2026-12-22", "2026-12-20", "2026-12-19", "2026-12-1A"]:
                db.execute("INSERT INTO bars VALUES (?, '600467', 100, 110, 120, 90, 200)", (d,))
            db.execute("UPDATE bars SET low=12000 WHERE day='2026-12-16'")
        result = self.done()
        days = [b["day"] for b in result["bars"]]
        self.assertEqual(days, sorted(set(days)))
        self.assertEqual(days[-2:], ["2026-12-18", "2026-12-21"])
        self.assertNotIn("2026-12-16", days)
        self.assertTrue(result["bars"][-1]["partial"])
        self.assertIn("盘中", result["note"])
        self.now = self.now.replace(hour=8)
        self.assertEqual(self.done()["bars"][-1]["day"], "2026-12-18")

    def test_etf_uses_precise_raw_bars_and_rejects_invalid_rows(self):
        payload = {"code": 0, "data": {"sh518880": {"day": [
            ["2026-12-21", "7.530", "7.493", "7.542", "7.476", "3287780.000"],
            ["2026-12-21", "9.000", "7.493", "7.542", "7.476", "1"],
            ["2026-12-22", "7.990", "7.993", "7.996", "7.985", "11"],
            ["bad", "9", "9", "9", "9", "0"]]}}}
        self.remote.side_effect = [io.BytesIO(json.dumps(payload).encode())]
        row = self.done("518880", "hft")
        self.assertEqual(row["volume_unit"], "份")
        self.assertEqual(row["bars"], [dict(day="2026-12-21", open=7530, close=7493, high=7542,
                                            low=7476, volume=328778000, partial=False)])
        self.assertIn("不复权", row["source"])
        self.assertIn("仅有 1 根", row["note"])
        self.assertEqual(self.remote.call_count, 1)
        self.assertNotIn("qfq", self.remote.call_args.args[0].full_url)
        self.assertFalse(databank.DB.exists())

    def test_remote_requests_coalesce_across_agents_and_return_immediately(self):
        start, release = threading.Event(), threading.Event()
        self.master.agents.append(SimpleNamespace(spec=SimpleNamespace(id="tail"), t0=False))

        def delayed(req, timeout):
            start.set()
            if not release.wait(2):
                raise TimeoutError()
            self.assertLessEqual(timeout, 2)
            self.assertTrue(req.full_url.endswith("sh600519,day,,,120,qfq"))
            return io.BytesIO(b'{"code":0,"data":{"sh600519":{"qfqday":'
                              b'[["2026-12-21","10","10.2","10.4","9.8","500"]]}}}')

        self.remote.side_effect = delayed
        try:
            self.assertTrue(self.get("600519")["pending"])
            self.assertTrue(start.wait(1))
            for _ in range(5):
                self.assertTrue(self.get("600519","tail")["pending"])
        finally:
            release.set()
        first = self.done("600519")
        first["bars"][0]["close"] = -1
        self.assertEqual(self.get("600519","tail")["bars"][0]["close"], 10200)
        self.assertEqual(self.remote.call_count, 1)
        self.assertFalse(databank.DB.exists())

    def test_independent_source_timeout_is_cached(self):
        retry_at = market._FQ_RETRY_AT
        empty = self.done("600519")
        self.assertFalse(empty["bars"])
        self.assertIn("暂无", empty["note"])
        self.assertFalse(self.get("600519")["pending"])
        self.assertEqual(self.remote.call_count, 2)
        self.assertEqual(retry_at, market._FQ_RETRY_AT)

    def test_invalid_code_wrong_market_or_unknown_agent_never_fetches(self):
        for value in (None, "60x519", "６００５１９", "600519?key=x", "688001", "518880"):
            self.assertRaises(ValueError, self.get, value)
        self.assertRaises(ValueError, self.get, "600519", "hft")
        self.assertRaises(KeyError, self.get, "600519", "unknown")
        self.remote.assert_not_called()
        self.assertFalse(databank.DB.exists())


if __name__ == "__main__":
    unittest.main()
