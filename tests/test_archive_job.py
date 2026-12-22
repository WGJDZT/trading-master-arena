"""用临时回放存档测试归档作业，不访问交易账本，不加载视频编码器。"""
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import archive_curves
from arena import clock, replay_data, replays


class TestArchiveJob(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.today = date(2026, 12, 21)
        self.now = datetime(2026, 12, 21, 10, 30, tzinfo=clock.CN)
        self.inputs = {}
        self.source = Mock(side_effect=self.inputs.get)
        self.encode = Mock(side_effect=self.encode_fixture)
        for mock in (
            patch.object(replays, "OUTPUT", Path(temp.name) / "回放"),
            patch.object(replays, "load_day", self.source),
            patch.object(clock, "_CAL_CACHE", {}),
            patch.object(clock, "clock", side_effect=lambda: self.now),
            patch.dict(sys.modules, {"arena.replay_video": SimpleNamespace(encode=self.encode)}),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.path = replays.path_for(self.today)

    @staticmethod
    def data(day, end):
        return dict(day=day.isoformat(), end=end, series=[
            dict(id="first", name="一号", color="#ffffff", base=30000000,
                 points={540: 30000000, end: 30000000 + end})])

    @staticmethod
    def encode_fixture(data, path):
        # 只模拟封装头和文件长度，用截至分钟区分盘中与收盘文件。
        path.write_bytes(b"\0\0\0\x20ftyp" + str(data["end"]).encode("ascii") + bytes(1024))

    def preview(self):
        self.inputs[self.today] = self.data(self.today, 630)
        archive_curves.run(self.today, preview=True)
        self.assertEqual(replays.video_end(self.today), 630)
        self.assertEqual(replay_data.load(self.today), self.inputs[self.today])
        return self.path.read_bytes()

    def close_market(self):
        self.now = self.now.replace(hour=15, minute=5)
        self.inputs[self.today] = self.data(self.today, 900)

    def test_preview_replaced_after_close_and_rerun_skips_completed_day(self):
        self.inputs[self.today] = self.data(self.today, 630)
        archive_curves.run(self.today)
        self.encode.assert_not_called()
        self.assertFalse(self.path.exists())
        preview = self.preview()
        self.close_market()
        archive_curves.run(self.today)
        self.assertNotEqual(preview, self.path.read_bytes())
        self.assertEqual(replays.video_end(self.today), 900)
        self.assertEqual(replay_data.load(self.today), self.inputs[self.today])
        self.assertEqual([c.args[0]["end"] for c in self.encode.call_args_list], [630, 900])
        self.source.reset_mock()
        archive_curves.run(self.today)
        self.assertNotIn(self.today, [c.args[0] for c in self.source.call_args_list])
        self.assertEqual(self.encode.call_count, 2)

    def test_incomplete_or_failed_encode_keeps_preview_and_retries_from_saved_close(self):
        preview = self.preview()
        self.close_market()
        for failure in (OSError("编码中断"), lambda data, path: path.write_bytes(b"invalid")):
            with self.subTest(failure=failure):
                self.encode.side_effect = failure
                with self.assertLogs(level="ERROR"), self.assertRaisesRegex(RuntimeError, "2026-12-21"):
                    archive_curves.run(self.today)
                self.assertEqual(self.path.read_bytes(), preview)
                self.assertEqual(replays.video_end(self.today), 630)
                self.assertEqual(replay_data.load(self.today), self.inputs[self.today])
                self.assertEqual(list(replays.OUTPUT.rglob("*.mp4")), [self.path])
        self.encode.side_effect = self.encode_fixture
        self.inputs.clear()
        archive_curves.run(self.today)
        self.assertEqual(replays.video_end(self.today), 900)
        self.assertNotEqual(self.path.read_bytes(), preview)

    def test_tables_only_then_rerender_without_ledger(self):
        self.close_market()
        archive_curves.run(self.today, tables_only=True)
        self.encode.assert_not_called()
        self.assertFalse(self.path.exists())
        saved = self.inputs[self.today]
        self.source.side_effect = AssertionError("重绘不应访问账本")
        archive_curves.run(self.today, render=self.today)
        archive_curves.run(self.today, render=self.today)
        self.assertEqual([c.args[0] for c in self.encode.call_args_list], [saved, saved])
        self.assertEqual(replays.video_end(self.today), 900)
        with self.assertRaises(ValueError):
            archive_curves.run(self.today, render=date(2026, 12, 18))
        with self.assertRaises(ValueError):
            archive_curves.run(self.today, render=date(2026, 12, 10))
        self.assertEqual(self.encode.call_count, 2)

    def fail_registration_at_close(self):
        self.close_market()
        with patch.object(replays, "mark_generated", side_effect=OSError("登记失败")) as mark:
            with self.assertLogs(level="ERROR"), self.assertRaisesRegex(RuntimeError, "2026-12-21"):
                archive_curves.run(self.today)
            mark.assert_called_once_with(self.today, 900)
        self.assertEqual(replay_data.load(self.today), self.inputs[self.today])

    def test_registration_failure_restores_preview_and_marker(self):
        preview = self.preview()
        original = self.path.stat()
        self.fail_registration_at_close()
        self.assertEqual(list(replays.OUTPUT.rglob("*.mp4")), [self.path])
        self.assertEqual(self.path.read_bytes(), preview)
        self.assertEqual(self.path.stat().st_ino, original.st_ino)
        self.assertEqual(replays.video_end(self.today), 630)
        archive_curves.run(self.today)
        self.assertEqual(replays.video_end(self.today), 900)

    def test_registration_failure_on_first_publish_allows_retry(self):
        self.fail_registration_at_close()
        self.assertEqual(list(replays.OUTPUT.rglob("*.mp4")), [])
        self.assertEqual(replays.video_end(self.today), 0)
        archive_curves.run(self.today)
        self.assertEqual(replays.video_end(self.today), 900)

    def test_rolling_window_prunes_only_old_generated_video_and_table(self):
        self.close_market()
        expected = [date(2026, 12, d) for d in (21, 18, 17, 16, 15, 14, 11)]
        old = date(2026, 12, 10)
        replay_data.save(self.data(old, 900))
        archive_curves.publish(replay_data.load(old))
        foreign = replays.path_for(date(2026, 12, 9))
        foreign.write_bytes(b"user file")
        self.inputs.update({day: self.data(day, 900) for day in expected})
        archive_curves.run(self.today)
        self.assertFalse(replays.path_for(old).exists())
        self.assertIsNone(replay_data.load(old))
        self.assertEqual(foreign.read_bytes(), b"user file")
        self.assertEqual(replay_data.days(), [d.isoformat() for d in expected])
        self.assertEqual(replays.list_videos(), replay_data.days())

    def test_same_name_unmarked_file_is_never_replaced(self):
        self.close_market()
        self.path.parent.mkdir()
        self.path.write_bytes(b"user file")
        with self.assertLogs(level="ERROR"), self.assertRaises(RuntimeError):
            archive_curves.run(self.today)
        self.assertEqual(self.path.read_bytes(), b"user file")
        self.assertFalse(replays.is_generated(self.today))
        self.encode.assert_not_called()
        self.assertEqual(replay_data.load(self.today), self.inputs[self.today])

    def test_user_replacement_during_encoding_is_preserved(self):
        self.preview()
        self.close_market()

        def concurrent_edit(data, path):
            self.encode_fixture(data, path)
            self.path.write_bytes(b"user replacement")

        self.encode.side_effect = concurrent_edit
        with self.assertLogs(level="ERROR"), self.assertRaises(RuntimeError):
            archive_curves.run(self.today)
        self.assertEqual(self.path.read_bytes(), b"user replacement")
        self.assertFalse(replays.is_generated(self.today))
        self.assertEqual(replay_data.load(self.today), self.inputs[self.today])

