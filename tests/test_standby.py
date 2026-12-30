"""工作时段、人工唤醒和盘后收尾。合成时钟、空目录及临时本机端口。"""
from datetime import datetime, timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from arena import clock, launcher, market, standby
from arena.agent import Agent
from arena.master import Master
from arena.server import Server


FRIDAY = datetime(2024, 6, 21, 9, tzinfo=clock.CN)
SATURDAY = FRIDAY + timedelta(days=1)
MONDAY = FRIDAY + timedelta(days=3)


class StandbyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.marker = Path(tmp.name) / "close.txt"
        local = patch.object(clock, "clock", return_value=FRIDAY - timedelta(seconds=1))
        self.now = local.start()
        self.addCleanup(local.stop)
        self.control = standby.Schedule(marker=self.marker)
        self.addCleanup(self.control.set)

    def at(self, dt, action="", diag=None):
        self.now.return_value = dt
        return self.control.refresh(action, diag)

    def test_daily_window_including_noon_and_weekend(self):
        for n in range(7):
            day = MONDAY + timedelta(days=n)
            for delta in (-1, 0, 3*3600, 6*3600-1, 6*3600, 12*3600):
                expected = n < 5 and 0 <= delta < 6*3600
                t = day + timedelta(seconds=delta)
                self.assertEqual(standby.automatic(t), expected)
                self.assertEqual(self.at(t), "auto" if expected else "standby")
        self.assertEqual(standby.next_start(FRIDAY-timedelta(seconds=1)), FRIDAY)
        for n in range(3):
            self.assertEqual(standby.next_start(FRIDAY+timedelta(days=n)), MONDAY)

    def test_manual_lease_only_explicit_actions_can_wake(self):
        self.assertEqual(self.at(SATURDAY, "activity"), "standby")
        self.assertEqual(self.at(SATURDAY, "wake"), "manual")
        self.assertEqual(self.at(SATURDAY+timedelta(minutes=29), "activity"), "manual")
        for _ in range(5):
            self.assertEqual(self.control.status()["until"], int(SATURDAY.timestamp())+59*60)
        self.assertEqual(self.at(SATURDAY+timedelta(minutes=58)), "manual")
        self.assertEqual(self.at(SATURDAY+timedelta(minutes=59), "activity"), "standby")
        self.assertEqual(self.at(SATURDAY, "wake"), "manual")
        self.assertEqual(self.at(SATURDAY, "sleep"), "standby")
        self.assertFalse(self.marker.exists())

    def test_wake_across_opening_and_resuming_late(self):
        self.assertEqual(self.at(FRIDAY-timedelta(minutes=2), "wake"), "manual")
        self.assertEqual(self.control.status()["until"], int(FRIDAY.timestamp()))
        self.assertEqual(self.at(FRIDAY, "sleep"), "auto")
        self.assertEqual(self.at(FRIDAY+timedelta(hours=6)), "standby")
        self.assertEqual(self.at(SATURDAY+timedelta(hours=3)), "standby")
        self.assertFalse(self.control.jobs)
        self.assertEqual(self.at(MONDAY+timedelta(minutes=85)), "auto")
        self.assertEqual(self.control.status()["until"], 0)

    def test_cold_after_hours_has_no_close_jobs(self):
        for minute in (0, 1, 10, 30, 31, 120):
            self.at(FRIDAY+timedelta(hours=6, minutes=minute))
            self.assertFalse(self.control.jobs)
        self.assertFalse(self.marker.exists())

    def test_close_resume_and_cleanup_only_after_backup_and_audit(self):
        end = FRIDAY + timedelta(hours=6)
        self.at(FRIDAY)
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.at(end), "standby")
        self.assertIn("archive", self.control.jobs)
        self.assertNotIn("regular", self.control.jobs)
        self.at(end+timedelta(minutes=1))
        self.assertIn("agent", self.control.jobs)
        self.at(end+timedelta(minutes=9))
        self.assertFalse(self.control.jobs)
        self.at(end+timedelta(minutes=10))
        self.assertIn("history", self.control.jobs)
        self.now.return_value = end+timedelta(minutes=30)
        again = standby.Schedule(marker=self.marker)
        self.addCleanup(again.set)
        self.assertTrue({"agent", "guard", "backup"} <= set(again.jobs))
        today = end.date().isoformat()
        report = dict(ledger_backup=dict(day=today, state="ready"))
        again.refresh(diag=report)
        self.assertTrue(again.jobs)
        report["ledger_check"] = dict(ts=int((end-timedelta(days=1)).timestamp()))
        again.refresh(diag=report)
        self.assertTrue(again.jobs)
        report["ledger_check"]["ts"] = int((end+timedelta(minutes=31)).timestamp())
        again.refresh(diag=report)
        self.assertFalse(again.jobs)
        self.assertFalse(self.marker.exists())

    def test_event_waits_without_busy_polling_and_stop_releases_all(self):
        entered = threading.Event()
        results = []
        def work():
            entered.set()
            results.append(standby.working(self.control, "agent"))
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        self.assertTrue(entered.wait(2))
        self.assertTrue(worker.is_alive())
        self.at(FRIDAY)
        worker.join(2)
        self.assertEqual(results, [True])
        self.at(SATURDAY)
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        self.control.set()
        worker.join(2)
        self.assertEqual(results, [True, False])

    def test_pc_sleep_and_work_period_changes_interrupt_previous_wait(self):
        self.at(FRIDAY)
        self.assertTrue(self.control.turn("agent"))
        self.now.return_value = SATURDAY
        pending = threading.Thread(target=self.control.turn, args=("agent",), daemon=True)
        pending.start()
        pending.join(.05)
        self.assertTrue(pending.is_alive())
        self.assertEqual(self.control.mode, "standby")
        self.assertFalse(standby.rest(self.control, .5))
        self.at(MONDAY)
        pending.join(1)
        self.assertFalse(pending.is_alive())

    def test_manual_and_automatic_wake_interrupt_idle_page_wait(self):
        for action in ("wake", ""):
            self.at(SATURDAY, "sleep")
            page = threading.Thread(target=self.control.wait_for_wake, daemon=True)
            page.start()
            self.at(SATURDAY if action else MONDAY, action)
            page.join(2)
            self.assertFalse(page.is_alive())

    def test_settled_review_does_not_fetch_market_or_decide(self):
        self.now.return_value = FRIDAY + timedelta(hours=6, minutes=30)
        a = Mock(shutdown=self.control)
        a._calendar.return_value = True, "测试"
        day = FRIDAY.date().isoformat()
        with patch("arena.agent.store.meta", side_effect=[day, "", day, day]):
            Agent._tick(a)
            Agent._tick(a)
        a._review.assert_called_once_with(day)
        a._frame.assert_not_called()
        a._decide_all.assert_not_called()

    def test_resumed_watchdog_distinguishes_sleep_from_failures(self):
        self.at(FRIDAY)
        stale = time.monotonic() - 1000
        agent = SimpleNamespace(spec=SimpleNamespace(name="测试"), last_error="",
                                last_cycle_at=stale, last_heartbeat_at=stale, created_at=stale)
        master = Master([agent], market.QuoteCache())
        master.created_at = master.last_watch_at = stale
        master.schedule = self.control
        s = master.readiness(FRIDAY, True)
        self.assertEqual((s["state"], s["issues"]), ("starting", {}))
        agent.last_cycle_at = agent.last_heartbeat_at = master.last_watch_at = time.monotonic()
        self.assertTrue(master.readiness(FRIDAY, True)["ready"])
        with patch("time.monotonic", return_value=time.monotonic()+100):
            s = master.readiness(FRIDAY, True)
            self.assertIn("watchdog", s["issues"])
            self.assertIn("cycles", s["issues"])

    def _serve(self):
        agent = SimpleNamespace(spec=SimpleNamespace(id="demo", name="测试"), last_cycle_at=0)
        master = Master([agent], market.QuoteCache())
        master.schedule = self.control
        self.server = Server(master, port=0)
        self.port = self.server.server_port
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True).start()

    def _call(self, path, action=None, origin=None):
        c = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            if action is None:
                c.request("GET", path)
            else:
                c.request("POST", path, json.dumps(dict(action=action)), headers={
                    "X-Arena-Power": "manual", "Content-Type": "application/json",
                    "Origin": origin or f"http://127.0.0.1:{self.port}"})
            res = c.getresponse()
            data = res.read()
            return res.status, data if path == "/" else json.loads(data)
        finally:
            c.close()

    def test_page_is_lightweight_and_reads_cannot_wake(self):
        self._serve()
        status, page = self._call("/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="wake"', page)
        self.assertNotIn(b'/app.js', page)
        self.assertEqual(self._call("/health")[1]["state"], "standby")
        self.assertEqual(self._call("/api/overview")[0], 503)
        self.assertEqual(self._call("/api/launch-state?page=1")[1]["power"]["mode"], "standby")
        self.assertEqual(self._call("/api/watch?agent=demo")[1]["mode"], "standby")
        self.assertEqual(self._call("/api/power", "activity")[1]["mode"], "standby")
        self.assertEqual(self._call("/api/power", "wake", "https://example.invalid")[0], 403)
        self.assertEqual(self._call("/api/power", "other")[0], 400)
        self.assertEqual(self.control.mode, "standby")
        self.assertEqual(self._call("/api/power", "wake")[1]["mode"], "starting")
        self.assertEqual(self.control.mode, "manual")
        self.assertEqual(self._call("/api/power", "sleep")[1]["mode"], "standby")
        self.at(FRIDAY)
        self.assertEqual(self._call("/api/power", "sleep")[0], 409)
        self.assertEqual(self.control.mode, "auto")

    def test_launcher_wakes_same_service_only_when_needed(self):
        self._serve()
        with patch.object(launcher, "PORT", self.port):
            launcher.wake_if_needed({})
            launcher.wake_if_needed(dict(power=dict(mode="auto")))
            self.assertEqual(self.control.mode, "standby")
            launcher.wake_if_needed(launcher._get(launcher.STATE))
            self.assertEqual(self.control.mode, "manual")
