"""临时端口与临时归档，检查列表、下载、时间窗及异常隔离。"""
import json
import tempfile
import threading
import unittest
from datetime import date, datetime
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from arena import clock, replay_data, replays, store
from arena.server import Server


class TestReplayHTTP(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.now = datetime(2026, 12, 21, 15, 10, tzinfo=clock.CN)
        self.today = self.now.date()
        for override in [
            patch.object(replays, "OUTPUT", Path(temp.name)),
            patch.object(clock, "clock", return_value=self.now),
            patch.object(clock, "_CAL_CACHE", {}),
            patch.object(store, "connect", side_effect=AssertionError("不得访问交易账本")),
        ]:
            override.start()
            self.addCleanup(override.stop)
        self.server = Server(None, port=0)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def get(self, suffix="", expected=200):
        http = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            http.request("GET", "/api/replays" + suffix)
            response = http.getresponse()
            body = response.read()
            self.assertEqual(response.status, expected)
            self.assertEqual(int(response.getheader("Content-Length")), len(body))
            if expected == 200 and suffix:
                self.assertIn("attachment", response.getheader("Content-Disposition"))
            return body
        finally:
            http.close()

    def add_table(self, day):
        replay_data.save(dict(day=day.isoformat(), end=900, series=[
            dict(id="a", name="低位挖掘", base=10000, color="#fff", points={540: 123, 900: 456})]))

    def test_validated_downloads_and_two_different_cutoffs(self):
        self.assertEqual(json.loads(self.get()), [])
        self.add_table(self.today)
        movie = replays.path_for(self.today)
        movie.write_bytes(b"fake mp4" * 23000)
        # 用户同名文件不提供下载。
        self.get("/2026-12-21.mp4", 404)
        replays.mark_generated(self.today, 657)
        self.assertEqual(json.loads(self.get()), [
            dict(day="2026-12-21", table=True, table_end=900, video=True, end=657,
                 missing_minutes=359, missing_cells=359, agent_count=1)])
        csv = self.get("/2026-12-21.csv")
        self.assertEqual(csv, replay_data.export_csv(self.today))
        self.assertEqual(len(csv.decode("utf-8-sig").splitlines()), 362)
        self.assertEqual(self.get("/2026-12-21.mp4"), movie.read_bytes())

    def test_old_file_and_other_dates_not_exposed(self):
        old = date(2026, 12, 10)
        self.add_table(old)
        replays.path_for(old).write_bytes(b"old")
        replays.mark_generated(old)
        self.assertEqual(json.loads(self.get()), [])
        for path in ("/2026-12-10.mp4", "/2026-12-10.csv", "/2026-12-18.csv",
                     "/../2026-12-10.mp4", "/2026-12-21.json", "/.replays"):
            self.get(path, 404)

    def test_video_can_be_downloaded_even_when_table_unavailable(self):
        replays.path_for(self.today).write_bytes(b"still available")
        replays.mark_generated(self.today)
        (replays.OUTPUT / "分钟数据.sqlite3").write_bytes(b"foreign")
        with self.assertLogs(level="ERROR"):
            self.assertFalse(json.loads(self.get())[0]["table"])
            self.get("/2026-12-21.csv", 503)
        self.assertEqual(self.get("/2026-12-21.mp4"), b"still available")
