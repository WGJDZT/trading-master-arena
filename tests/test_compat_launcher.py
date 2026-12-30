"""仅模拟后台与进程创建，不启动交易或访问系统计划任务。"""
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from arena import launcher


class CompatibilityLauncherTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.python = self.root / "python.exe"
        self.python.touch()
        source = launcher.ROOT / "启动股市基咪斗-兼容模式.pyw"
        entry = self.root / source.name
        entry.write_bytes(source.read_bytes())
        self.main = runpy.run_path(str(entry))["main"]
        self.data = self.root / "data"
        for context in (
            patch.object(launcher, "DATA", self.data),
            patch.object(launcher.sys, "executable", str(self.root / "pythonw.exe")),
            patch.object(launcher, "engine_revision", return_value="active"),
            patch.object(launcher, "_task", side_effect=AssertionError("unexpected task access")),
            patch.object(launcher, "_running", return_value=False),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.live = {"version": launcher.VERSION}

    def test_cold_start_uses_hidden_python_and_no_scheduler(self):
        with patch.object(launcher, "_health", side_effect=[None, self.live]), \
             patch.object(launcher, "_get", return_value={"revision": "active"}), \
             patch.object(launcher, "_preflight") as check, \
             patch.object(launcher, "HIDDEN", 0x08000000), \
             patch.object(launcher.subprocess, "Popen") as spawn:
            self.assertEqual(self.main(), 0)
            check.assert_called_once_with(self.python, "active")
            spawn.assert_called_once_with(
                [str(self.python), "-X", "utf8", str(launcher.ROOT / "run_service.py")],
                cwd=launcher.ROOT, creationflags=0x08000000, stdin=launcher.subprocess.DEVNULL,
                stdout=launcher.subprocess.DEVNULL, stderr=launcher.subprocess.DEVNULL)

    def test_same_version_reuses_default_or_compat_instance(self):
        with patch.object(launcher, "_health", return_value=self.live), \
             patch.object(launcher, "_get", return_value={"revision": "active"}) as get, \
             patch.object(launcher, "_start") as start:
            self.assertEqual(self.main(), 0)
            get.assert_any_call(launcher.STATE, check=True)
            start.assert_not_called()
        self.assertFalse((self.data / "stop.request").exists())

    def test_manual_launch_wakes_cold_or_existing_service_after_validation(self):
        state = {"revision": "active", "power": {"mode": "standby"}}
        for current in (None, self.live):
            with patch.object(launcher, "_health", side_effect=[current, self.live]), \
                 patch.object(launcher, "_get", return_value=state), \
                 patch.object(launcher, "_preflight"), patch.object(launcher, "_start"), \
                 patch.object(launcher, "wake_if_needed") as wake:
                self.assertEqual(self.main(), 0)
                wake.assert_called_once_with(state)

    def test_missing_interpreter_or_failed_preflight_preserves_running_service(self):
        with patch.object(launcher, "_health", return_value={"version": "old"}), \
             patch.object(launcher, "_get", return_value={}), \
             patch.object(launcher, "_preflight", side_effect=RuntimeError("test failure")) as check, \
             patch.object(launcher, "_start") as start:
            self.assertEqual(self.main(), 1)
            self.python.unlink()
            self.assertEqual(self.main(), 1)
            check.assert_called_once()
            start.assert_not_called()
        self.assertFalse((self.data / "stop.request").exists())
        self.assertIn("test failure", (self.data / "launcher-compat.log").read_text(encoding="utf8"))

    def test_upgrade_waits_for_existing_instance(self):
        stop = self.data / "stop.request"

        def running():
            if not stop.exists():
                return True
            stop.unlink()
            return False

        with patch.object(launcher, "_health", side_effect=[{"version": "old"}, self.live]), \
             patch.object(launcher, "_get", side_effect=[{}, {"revision": "active"}]), \
             patch.object(launcher, "_running", side_effect=running), \
             patch.object(launcher, "_preflight"), patch.object(launcher, "_start") as start:
            self.assertEqual(self.main(), 0)
            start.assert_called_once_with(self.python, scheduled=False)
        self.assertFalse(stop.exists())
