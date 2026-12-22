"""五日分时解析与降级。测试使用内存响应，不访问网络。"""
import io
import json
import unittest
from unittest.mock import patch

from arena import minute_sources as source


def response(blocks, sym="sh600467", code="600467"):
    qt = {sym: ["1", "证券", code, "3.25", "3.22"]}
    payload = {"code": 0, "data": {sym: {"data": blocks, "qt": qt}}}
    return io.BytesIO(json.dumps(payload).encode())


class TestMinuteSources(unittest.TestCase):
    def setUp(self):
        request = patch.object(source, "urlopen")
        self.open = request.start()
        self.addCleanup(request.stop)
        self.blocks = [
            {"date": "20261221", "prec": "3.22",
             "data": ["0929 3.01", "0930 3.09 38780 11983020.00", "1130 3.27",
                      "1131 3.26", "1259 3.24", "1300 3.27", "1500 3.25", "1530 3.29"]},
            {"date": "20261218", "prec": "3.15", "data": ["0930 3.15", "1500 3.22"]},
        ]

    def test_windows_dates_and_independent_previous_close(self):
        self.open.return_value = response(self.blocks)
        days = source.fetch_days("600467")
        self.open.assert_called_once()
        self.assertEqual(self.open.call_args.args[0].full_url,
                         "https://web.ifzq.gtimg.cn/appstock/app/day/query?code=sh600467")
        self.assertLessEqual(self.open.call_args.kwargs["timeout"], 3)
        self.assertEqual([row["day"] for row in days], ["2026-12-18", "2026-12-21"])
        self.assertEqual([row["prev"] for row in days], [3150, 3220])
        self.assertEqual(days[-1]["points"], [[570, 3090], [690, 3270], [780, 3270], [900, 3250]])
        self.assertEqual(days[-1]["code"], "600467")
        self.assertIn("腾讯", days[-1]["source"])

    def test_history_never_uses_current_quote_or_alternate_date(self):
        del self.blocks[1]["prec"]
        self.open.return_value = response(self.blocks)
        day = source.fetch("600467", "2026-12-18")
        self.assertEqual(day["prev"], 0)
        self.assertEqual(day["points"], [[570, 3150], [900, 3220]])
        self.open.return_value = response(self.blocks)
        absent = source.fetch("600467", "2026-12-14")
        self.assertEqual((absent["day"], absent["points"], absent["prev"]), ("2026-12-14", [], 0))

    def test_etf_ticks_missing_minutes_and_invalid_values(self):
        blocks = [{"date": "20261218", "prec": "7.557", "data": [
            "1500 7.523", "0930 7.594", "0931 0", "0932 -2", "0960 7.511",
            "0933 7.5551", "0934 NaN", "0935 7.501", "0935 7.502", "bad", [], None]},
            {"date": "20261232", "data": ["1500 7.77"]}, {"data": ["1500 7.88"]},
            {"date": "20261220", "data": ["1500 7.99"]}, None]
        self.open.return_value = response(blocks, "sh518880", "518880")
        days = source.fetch_days("518880")
        self.assertEqual(len(days), 1)
        self.assertEqual(days[0]["prev"], 7557)
        self.assertEqual(days[0]["points"], [[570, 7594], [575, 7502], [900, 7523]])

    def test_symbol_mismatch_and_invalid_requests(self):
        self.assertFalse(source.fetch_days("600467&query=1"))
        self.assertFalse(source.fetch("600467", "2026-12-20")["points"])
        self.assertFalse(source.fetch("600467", "2026-02-30")["points"])
        self.open.assert_not_called()
        self.open.return_value = response(self.blocks)
        self.assertEqual(source.fetch_days("002268"), [])
        self.assertTrue(self.open.call_args.args[0].full_url.endswith("=sz002268"))
        self.open.return_value = response(self.blocks, code="600000")
        self.assertEqual(source.fetch_days("600467"), [])

    def test_timeout_bad_json_and_vendor_errors(self):
        self.open.side_effect = [TimeoutError(), io.BytesIO(b"bad"), io.BytesIO(b'{"code":-1}'),
                                 io.BytesIO(b'{"code":0,"data":null}')]
        for _ in range(4):
            self.assertEqual(source.fetch("600467", "2026-12-21")["points"], [])


if __name__ == "__main__":
    unittest.main()
