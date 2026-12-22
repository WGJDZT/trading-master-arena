import unittest
from datetime import date
from unittest.mock import patch
from arena import minute_history as mh


class TestMinuteHistory(unittest.TestCase):
    def test_only_missing_transaction_days_are_saved(self):
        day = "2026-12-21"
        old = "2026-12-18"
        saved = dict(code="600467", day=day, prev=3220, source="test", points=[[570,3090]])
        rows = [dict(saved, code="000001"), dict(saved, day=old), saved]
        # 同一次请求返回多个日期，仅写入有成交且缺失的那一天。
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
