"""只用环回地址和临时账本验证页面响应协议。"""
import gzip
import json
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from arena import config, market, store
from arena.account import Account
from arena.agent import Agent
from arena.master import Master
from arena.server import Server


class DashboardHTTPTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        quotes = market.QuoteCache()
        with patch.object(config, "AGENTS_DIR", Path(folder.name)):
            a = Agent(config.AgentSpec("low", "低位挖掘", "low_dig"), quotes, threading.Event())
        a.account = Account()
        with closing(store.connect(a.db_path)) as db, db:
            store.save(db, a.account)
        self.a = a
        self.m = Master([a], quotes)
        self.server = Server(self.m, port=0)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)
        self.conn = HTTPConnection(*self.server.server_address, timeout=10)
        self.addCleanup(self.conn.close)
        self.server.dashboard.COLD_WAIT = 5

    def get(self, path, tag="", zipped=False):
        self.conn.request("GET", "/api/"+path,
                          headers={"If-None-Match": tag, "Accept-Encoding": "gzip" if zipped else "identity"})
        r = self.conn.getresponse()
        data = r.read()
        if r.getheader("Content-Encoding") == "gzip":
            self.assertTrue(zipped)
            data = gzip.decompress(data)
        return r, json.loads(data) if data else None

    def test_keepalive_and_conditional_replies_do_not_read_books(self):
        for path in ("overview", "agent/low"):
            with self.subTest(path=path):
                r, data = self.get(path, zipped=True)
                self.assertEqual(r.status, 200)
                self.assertTrue(int(r.getheader("X-Arena-At")))
                self.assertEqual(r.getheader("Content-Encoding"), "gzip")
                sock = self.conn.sock
                self.assertIsNotNone(sock)
                with patch.object(self.a, "read_snapshot", side_effect=AssertionError) as read:
                    same, empty = self.get(path, r.getheader("ETag"))
                    self.assertEqual(same.status, 304)
                    self.assertIsNone(empty)
                    self.assertEqual(same.getheader("X-Arena-At"), r.getheader("X-Arena-At"))
                    self.assertIsNone(same.getheader("X-Arena-Sync"))
                    self.assertEqual(self.get(path)[1], data)
                    self.assertIs(self.conn.sock, sock)
                    read.assert_not_called()
        self.assertEqual(self.get("agent/unknown")[0].status, 404)
        self.assertEqual(self.get("agent/")[0].status, 404)
        self.assertEqual(self.get("agent/low?tab=unknown")[1]["tab"], "overview")
        self.assertGreaterEqual(self.get("timings")[1]["dashboard"]["hits"], 4)

    def test_blocked_refresh_is_labelled_and_fill_never_reuses_old_body(self):
        r, data = self.get("agent/low")
        tag = r.getheader("ETag")
        cache = self.server.dashboard
        cache.CHANGE_WAIT = cache.COLD_WAIT = 0.02
        self.a.last_heartbeat_at += 1
        wait = threading.Event()
        original = self.m.agent_detail

        def blocked(*args):
            wait.wait(timeout=8)
            return original(*args)

        with patch.object(self.m, "agent_detail", side_effect=blocked):
            try:
                r, same = self.get("agent/low")
                self.assertEqual(same, data)
                self.assertEqual(r.getheader("X-Arena-Sync"), "1")
                r, _ = self.get("agent/low", tag)
                self.assertEqual(r.status, 304)
                self.assertEqual(r.getheader("X-Arena-Sync"), "1")
                self.a.account.seq += 1
                r, result = self.get("agent/low", tag)
                self.assertEqual(r.status, 503)
                self.assertEqual(r.getheader("X-Arena-Sync"), "1")
                self.assertEqual(r.getheader("Retry-After"), "1")
                self.assertNotIn("positions", result)
            finally:
                wait.set()
