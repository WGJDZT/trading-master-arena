"""只使用临时文件和模拟服务，不注册或启动计划任务。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena import launcher as entry
from arena.launch_state import LaunchState, engine_revision, web_revision


class LaunchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("app.py", "run_service.py", "arena/example.py", "web/index.html"):
            p = self.root / name
            p.parent.mkdir(exist_ok=True)
            p.write_text("# sample")
        ctx = patch.object(entry, "DATA", self.root)
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_revisions_ignore_mtime_and_runtime_files(self):
        code, web = engine_revision(self.root), web_revision(self.root)
        (self.root / "app.py").touch()
        (self.root / "service.lock").touch()
        (self.root / "web/app.js").write_text("// update")
        self.assertEqual(engine_revision(self.root), code)
        self.assertNotEqual(web_revision(self.root), web)
        (self.root / "arena/example.py").write_text("# changed")
        self.assertNotEqual(engine_revision(self.root), code)
        (self.root / "arena/example.py").write_text("def invalid(")
        with self.assertRaises(SyntaxError):
            engine_revision(self.root, validate=True)

    def test_ping_uses_memory_and_checks_new_page_after_close(self):
        with patch("arena.launch_state.engine_revision", return_value="code") as backend, \
             patch("arena.launch_state.web_revision", side_effect=["a", "b"]) as web:
            state = LaunchState()
            self.assertFalse(state.status()["visible"])
            self.assertTrue(state.status(page=True)["visible"])
            self.assertTrue(state.status(check=True)["visible"])
            self.assertFalse(state.status()["visible"])
            self.assertIn(b'data-launch="code:b"', state.html(b'<html data-launch="">'))
            self.assertEqual(web.call_count, 2)
            backend.assert_called_once()

    def test_double_click_cannot_start_twice(self):
        with entry.instance_lock(self.root / "launch.lock") as acquired, \
             patch.object(entry, "_health") as health:
            self.assertTrue(acquired)
            entry.launch()
            health.assert_not_called()

    def test_other_directory_is_not_stopped(self):
        with patch.object(entry, "_get", return_value=dict(service="trading-master", version="old")), \
             self.assertRaises(RuntimeError):
            entry.launch()
        self.assertFalse((self.root / "stop.request").exists())

    def test_failed_check_preserves_legacy_service(self):
        with patch.object(entry, "_health", return_value={"version": "old"}), \
             patch.object(entry, "_get", return_value={}), \
             patch.object(entry, "scheduled_python", return_value=None), \
             patch.object(entry, "_preflight", side_effect=RuntimeError("invalid")), \
             patch.object(entry, "_start") as start, self.assertRaises(RuntimeError):
            entry.launch()
        start.assert_not_called()
        self.assertFalse((self.root / "stop.request").exists())

    def test_same_engine_refreshes_web_without_restart(self):
        info = dict(revision=engine_revision(), refresh="new", visible=True)
        with patch.object(entry, "_health", return_value={"version": entry.VERSION}), \
             patch.object(entry, "_get", return_value=info) as get, \
             patch.object(entry, "_start") as start, patch.object(entry.webbrowser, "open") as show:
            entry.launch()
            get.assert_any_call(entry.STATE, check=True)
            start.assert_not_called()
            show.assert_not_called()
            info["visible"] = False
            entry.launch()
            show.assert_called_once_with(entry.URL)
        self.assertFalse((self.root / "stop.request").exists())

    def test_upgrade_waits_for_original_lock_and_opens_new_view(self):
        state = dict(revision=engine_revision(), refresh="new", visible=False)
        def releasing():
            self.assertTrue((self.root / "stop.request").exists())
            (self.root / "stop.request").unlink()
            return False
        def start(*args):
            self.assertFalse((self.root / "stop.request").exists())
        with patch.object(entry, "_health", side_effect=[{"version":"old"}, {"version":entry.VERSION}]), \
             patch.object(entry, "_get", side_effect=[{}, state]), \
             patch.object(entry, "scheduled_python", return_value=None), \
             patch.object(entry, "_preflight"), patch.object(entry, "_start", side_effect=start) as run, \
             patch.object(entry, "_running", side_effect=lambda: releasing() if
                          (self.root / "stop.request").exists() else True), \
             patch.object(entry.webbrowser, "open") as show:
            entry.launch()
            run.assert_called_once()
            show.assert_called_once_with(entry.URL)
