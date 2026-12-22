"""桌面浮窗显示和本地唤起校验。无须图形环境，不实际启动程序。"""
import unittest
import time
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from arena import config, watch_launch, watch_ui


class WatchUiTests(unittest.TestCase):
    def test_only_local_dashboard_can_request_desktop(self):
        host = f"127.0.0.1:{config.PORT}"
        h = {"Host": host, "Content-Type": "application/json",
             "Origin": "http://"+host, "X-Desktop-Watch": "open"}
        self.assertTrue(watch_launch.trusted_request(h, config.PORT))
        for header in h:
            self.assertFalse(watch_launch.trusted_request({**h, header: ""}, config.PORT))
        self.assertFalse(watch_launch.trusted_request(h, 1234))
        with self.assertRaises(ValueError):
            watch_launch.launch("bad/name", SimpleNamespace(agents=[]))
        with self.assertRaises(ValueError):
            watch_launch.launch("unknown", SimpleNamespace(agents=[]))

    def test_user_settings_file(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp)/"watch-window.json"
            self.assertEqual(watch_launch.read_json(f), {})
            d = dict(agent="tail", name="尾盘隔夜", threshold=4)
            watch_launch.write_json(f, d)
            self.assertEqual(watch_launch.read_json(f), d)
            f.write_text("[]", encoding="utf8")
            self.assertEqual(watch_launch.read_json(f), {})

    def test_different_alerts_and_gates(self):
        q = dict(code="600001", name="模拟", fresh=True, pct=-3.23)
        d = dict(mode="live", entry=dict(quote=q, stage="买入预选", at=1080),
                 exits=[], fills=[])
        result = watch_ui.alerts(d, q, 3, 1000)
        self.assertEqual(len(result), 2)
        self.assertTrue(any("跌幅" in v for v in result.values()))
        result = watch_ui.alerts(d, q, 4, 1021)
        self.assertEqual(len(result), 1)
        self.assertTrue("开仓窗口将至" in next(iter(result.values())))
        for mode in ("history", "stale", "waiting"):
            self.assertFalse(watch_ui.alerts(dict(d, mode=mode), q, 3, 1020))
        d["entry"]["stage"] = "仅候选"
        result = watch_ui.alerts(d, q, 0, 1021)
        self.assertNotIn("开仓窗口将至", next(iter(result.values())))
        d["entry"] = None
        d["exits"] = [dict(quote=q, code="600001", priority=100, at=1022, side="卖出")]
        d["fills"] = [dict(q, ts=1021, side="买入", price=10000)]
        self.assertEqual(len(watch_ui.alerts(d, q, 0, 1022)), 2)
        self.assertEqual(len(watch_ui.alerts(d, q, 0, 1042)), 1)

    def test_suppress_repeated_or_stale_alert_audio(self):
        w = watch_ui.Window.__new__(watch_ui.Window)
        log = []
        w.issued, w.threshold, w.beep, w.last_beep = 0, 0, True, 0
        w.feed, w.gen, w.notice = watch_ui.FocusFeed(), 0, ""
        self.addCleanup(w.feed.close)
        w.pin, w.sent, w.current = "", {}, set()
        w.root = SimpleNamespace(bell=lambda:log.append(True))
        q = dict(code="600001", name="模拟", fresh=True, pct=-3.23, ts=int(time.time()))
        d = dict(mode="live", now=int(time.time()), entry=dict(quote=q, stage="仅候选", at=0),
                 agents=[dict(id="tail", name="尾盘隔夜")])
        for t in (100, 110, 130, 185):
            w.receive(d, t)
        self.assertEqual(log, [True])
        w.receive(None, 200)
        self.assertFalse(w.data)
        self.assertFalse(w.until)

    def test_price_and_eta(self):
        self.assertEqual(watch_ui.price(0), "—")
        self.assertEqual(watch_ui.price(1032), "1.032")
        self.assertEqual(watch_ui.price(19900), "19.90")
        self.assertEqual(watch_ui.eta(500, 470), "约 30 秒后")
        self.assertEqual(watch_ui.eta(500, 400), "约 2 分钟后")
        self.assertEqual(watch_ui.eta(500, 501), "等待复核")

    def test_strip_position_across_monitors(self):
        self.assertEqual(watch_ui.clip_position(-1480, 50, 312, 60, (-1920, 0, 0, 1080)), (-1480, 50))
        self.assertEqual(watch_ui.clip_position(1750, 980, 312, 60, (0, 0, 1920, 1040)), (1608, 980))
        self.assertEqual(watch_ui.clip_position(13, -1200, 312, 60, (0, -1080, 1920, 0)), (13, -1080))

    def test_bottom_dock_drag_restore_and_undock(self):
        screen, work = (0, 0, 2560, 1440), (0, 0, 2560, 1392)
        # 鼠标抓住横条下缘时，条的中心仍在桌面内。
        self.assertEqual(watch_ui.strip_layout(1890, 1345, 1, screen, work, False, 1394),
                         (1890, 1392, 48, 1, True))
        self.assertEqual(watch_ui.strip_layout(1890, 1392, 1, screen, work, True),
                         (1890, 1392, 48, 1, True))
        self.assertEqual(watch_ui.strip_layout(1890, 1200, 1, screen, work, True, 1210),
                         (1890, 1200, 60, 1, False))
        self.assertEqual(watch_ui.strip_layout(1890, 1332, 1, screen, work, False),
                         (1890, 1332, 60, 1, False))

    def test_taskbar_height_is_in_device_pixels(self):
        screen, work = (-1920, 0, 0, 1080), (-1920, 0, 0, 1008)
        self.assertEqual(watch_ui.strip_layout(-799, 988, 1.5, screen, work, False, 1030),
                         (-799, 1008, 72, 1.5, True))
        self.assertEqual(watch_ui.strip_layout(-799, 1008, 1.5, screen, screen, True),
                         (-799, 990, 90, 1.5, False))
        self.assertEqual(watch_ui.strip_layout(-700, 1080, 1, screen, screen, False, 1079),
                         (-700, 1020, 60, 1, False))

    def test_transparent_background_and_hover(self):
        w = watch_ui.Window.__new__(watch_ui.Window)
        values = {}
        w.root = SimpleNamespace(attributes=lambda name, value: values.update({name:value}))
        w.colors = watch_ui.DARK
        w.opacity, w.hovered = 75, False
        with patch.object(watch_ui.os, "name", "nt"):
            w.transparency()
            self.assertAlmostEqual(values["-alpha"], .75)
            w.opacity = 0
            w.transparency()
            self.assertEqual(values["-transparentcolor"], watch_ui.DARK.bg)
            w.hovered = True
            w.transparency()
            self.assertEqual(values["-transparentcolor"], "")

    def test_transparent_taskbar_uses_system_theme_and_no_outline(self):
        w = watch_ui.Window.__new__(watch_ui.Window)
        values, items = {}, []
        w.root = SimpleNamespace(attributes=lambda key, value: values.update({key:value}),
                                 configure=lambda bg: values.update(root=bg))
        w.cv = SimpleNamespace(configure=lambda bg: values.update(canvas=bg),
                               create_text=lambda x, y, **opts: items.append(opts))
        w.colors, w.hovered, w.scale = watch_ui.DARK, False, 1
        w.font = lambda size, family: SimpleNamespace(measure=lambda s: len(s)*size)
        with patch.object(watch_ui.os, "name", "nt"), patch.object(watch_ui, "light_taskbar") as theme:
            for docked, opacity, light, palette in (
                (True, 0, True, watch_ui.LIGHT), (True, 0, False, watch_ui.DARK),
                (True, 0, True, watch_ui.LIGHT), (False, 0, True, watch_ui.DARK),
                (True, 0, True, watch_ui.LIGHT), (True, 75, True, watch_ui.DARK),
            ):
                w.docked, w.opacity, theme.return_value = docked, opacity, light
                w.sync_palette()
                self.assertIs(w.colors, palette)
                self.assertEqual(values["root"], palette.bg)
                self.assertEqual(values["canvas"], palette.bg)
                self.assertEqual(values["-transparentcolor"], "" if opacity else palette.bg)
                if docked and not opacity:
                    items.clear()
                    w.text(11, 13, "茂硕电源", 16, palette.ink, 86)
                    self.assertEqual([t["fill"] for t in items], [palette.ink])

    def test_reopen_remains_a_strip_and_preserves_transparency(self):
        w = watch_ui.Window.__new__(watch_ui.Window)
        w.data = None
        w.feed, w.notice = watch_ui.FocusFeed(), ""
        self.addCleanup(w.feed.close)
        w.root = SimpleNamespace(after=lambda *_:None, lift=lambda:None, deiconify=lambda:None)
        w.opacity, w.pending, w.top, w.beep = 60, True, True, False
        w.docked = True
        w.threshold = w.x = w.y = w.wake = w.gen = w.issued = 0
        w.agents = {"low": "低位挖掘", "tail": "尾盘隔夜"}
        w.agent = "low"
        w.position = w.draw = lambda:None
        w.last_render = None
        w.queue = watch_ui.Queue()
        with TemporaryDirectory() as tmp, patch.object(watch_ui, "WAKE", Path(tmp)/"wake"), \
                patch.object(watch_ui, "SETTINGS", Path(tmp)/"settings"):
            watch_launch.write_json(watch_ui.WAKE, dict(agent="tail"))
            with self.assertNoLogs(level="ERROR"):
                w.loop()
            saved = watch_launch.read_json(watch_ui.SETTINGS)
            self.assertNotIn("mini", saved)
            self.assertEqual(saved["opacity"], 60)
            self.assertTrue(saved["docked"])
            self.assertEqual(saved["agent"], "tail")
            self.assertLessEqual(watch_ui.HEIGHT, 64)
            self.assertLessEqual(watch_ui.WIDTH, 320)
