"""网络故障与恢复。所有行情均为桩数据，SQLite 只用临时目录。"""
from __future__ import annotations

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena import clock, databank, market


class TestDataRecovery(unittest.TestCase):
    def test_keeper_outage_keeps_cache_then_retries_once_per_code(self):
        codes = [f"{i:06d}" for i in range(1, 514)] + [str(600000 + i) for i in range(513)]
        bar = market.Bar("2026-12-18", 10, 10, 10, 10, 100)
        requests = []
        waits = []
        stop = threading.Event()

        def history(code, limit, fetch):
            requests.append(code)
            return [bar] if waits else []

        def advance(seconds):
            if not waits:
                self.assertEqual(databank.status(), old_status)
                self.assertIs(databank._bars_cache, old_cache)
                self.assertEqual(len(requests), databank._PROBE_SIZE)
                self.assertEqual({c[0] for c in requests}, {"0", "6"})
                requests.clear()
            else:
                stop.set()
            waits.append(seconds)

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(databank, "QUANT_DIR", Path(tmp)), \
             patch.object(databank, "DB", Path(tmp) / "bars.sqlite3"), \
             patch.object(databank, "_bars_cache", None), \
             patch.object(databank, "_bars_key", ""), \
             patch.object(databank, "plan", return_value=codes), \
             patch.object(stop, "wait", side_effect=advance), \
             patch.object(market, "daily_history", return_value=[bar]) as daily:
            old_status = databank.refresh("2000-01-01", codes=[codes[0]])
            databank.history_all()
            old_cache = databank._bars_cache
            daily.side_effect = history
            with self.assertLogs("databank", level="WARNING") as logs:
                databank.keeper(stop)
            self.assertIn("probe failed", logs.output[0])
            self.assertEqual(waits, [60.0, 60.0])
            self.assertCountEqual(requests, codes)
            status = databank.status()
            self.assertEqual(status["day"], clock.clock().date().isoformat())
            self.assertEqual(status["codes"], len(codes))
            self.assertEqual(status["fails"], 0)

    def test_fq_retries_after_cooldown(self):
        tried = []

        def fetch(url, referer):
            fq = "fqkline" in url
            tried.append(fq)
            if len(tried) == 1:
                raise TimeoutError()
            return b'{"data":{"sh600000":{"day":[["2026-12-18","1","1","1","1","2"]]}}}'

        with patch.object(market, "_FQ_RETRY_AT", 0), patch.object(market, "time") as timer:
            for seconds in (0, market._FQ_COOLDOWN - 1, market._FQ_COOLDOWN):
                timer.monotonic.return_value = seconds
                self.assertTrue(market.daily_history("600000", fetch=fetch))
        self.assertEqual(tried, [True, False, False, True])

    def test_status_does_not_wait_for_network_and_gets_share_refresh(self):
        cache = market.QuoteCache()
        now = clock.clock()
        started, finish = threading.Event(), threading.Event()
        frame = {"600000": SimpleNamespace(kind="stock")}

        def slow(*args):
            started.set()
            self.assertTrue(finish.wait(5))
            return frame

        with patch.object(market, "snapshot", side_effect=slow) as snapshot, \
             ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(cache.get, now, min_age=0)
            try:
                self.assertTrue(started.wait(2))
                second = pool.submit(cache.get, now)
                self.assertEqual(pool.submit(cache.status).result(timeout=1)["rounds"], 0)
            finally:
                finish.set()
            self.assertEqual(first.result(), frame)
            self.assertEqual(second.result(), frame)
            snapshot.assert_called_once()
            self.assertEqual(cache.status()["frame_version"], 1)

    def test_empty_frames_are_logged_once_and_do_not_advance_version(self):
        cache = market.QuoteCache()
        now = clock.clock()
        frame = {"600000": SimpleNamespace(kind="stock")}
        with patch.object(market, "snapshot", side_effect=[frame, {}, {}, frame]), \
             self.assertLogs("market", level="INFO") as logs:
            for version, fails in [(1, 0), (1, 1), (1, 2), (2, 0)]:
                self.assertEqual(cache.get(now, min_age=0), frame)
                self.assertEqual(cache.version(), version)
                self.assertEqual(cache.status()["fails"], fails)
            self.assertEqual(len(logs.output), 2)
            self.assertIn("empty quote frame", logs.output[0])
            self.assertIn("recovered after 2", logs.output[1])
