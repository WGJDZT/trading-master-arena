"""浮窗专用单票行情。只更新展示和涨跌幅提醒，不接入交易行情缓存。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.request import Request, urlopen

from . import clock, market
from .config import PRE_OPEN, is_main_board
from .watch_board import quote_dict

# 按发起时间计，配合浮窗 450 ms 的事件循环，通常每三个节拍请求一次。
INTERVAL = 1.25


def load_quote(code):
    if (not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdecimal()
            or not (is_main_board(code) or market.kind_of(code) == "etf")):
        raise ValueError("invalid watch symbol")
    req = Request("https://qt.gtimg.cn/q=" + market.symbol(code),
                  headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/",
                           "Cache-Control": "no-cache"})
    with urlopen(req, timeout=1.2) as response:
        # 浮窗没有主程序每日扩展的股票池，直接按当前代码过滤、解析。
        return market.parse_snapshot(response.read(16384), pool={code}).get(code)


class FocusFeed:
    """仅 UI 线程改状态。单个后台线程至多保留一个在途请求。"""

    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="watch-quote")
        self.key = self.latest = self.future = self.request_key = None
        self.next_at = self.failures = 0

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)

    def follow(self, generation, data, base, pin):
        code = pin or (base or {}).get("code")
        active = data and data["mode"] in ("live", "preview")
        key = (generation, code) if active and code else None
        changed = key != self.key
        if changed:
            self.key = key
            # 即使 A → B → A，中途换标的之前发出的请求也作废。
            self.request_key = self.latest = None
            self.next_at = self.failures = 0
        if key and base and base["code"] == code and (
                not self.latest or base["ts"] > self.latest["ts"]):
            self.latest = base
        return changed

    def display(self, base, epoch):
        q = self.latest or base
        if q and q["fresh"] and "ts" in q and not -5 <= epoch - q["ts"] <= 60:
            return dict(q, fresh=False)
        return q

    def poll(self, now, wall):
        m = clock.minute(wall)
        if not self.key or not (clock.session(m) or PRE_OPEN[0] <= m < PRE_OPEN[1]):
            return False
        changed = False
        code = self.key[1]
        if self.future is not None:
            if not self.future.done():
                return False
            result, self.future = self.future, None
            if self.request_key == self.key:
                try:
                    q = result.result()
                except (OSError, HTTPException, ValueError):
                    q = None
                if not q or q.code != code or not q.valid(wall):
                    # 出错时沿用较新的可用报价，退避期间主程序的数据仍可更新。
                    self.failures = min(self.failures + 1, 4)
                    self.next_at = now + 2 ** self.failures
                else:
                    self.failures = 0
                    if not self.latest or q.ts > self.latest["ts"]:
                        self.latest = quote_dict(q, wall)
                        changed = True
        if now >= self.next_at:
            self.request_key = self.key
            self.next_at = now + INTERVAL
            self.future = self.pool.submit(load_quote, code)
        return changed
