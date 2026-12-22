"""北京时间、交易日历与交易时段。复用原潮汐盘的上交所核验思路。"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import Request, getproxies, urlopen

from .config import AFTERNOON, MORNING, REVIEW_MINUTE

CN = timezone(timedelta(hours=8))
HOLIDAYS_2026 = ((101, 103), (215, 223), (404, 406), (501, 505),
                 (619, 621), (925, 927), (1001, 1007))
_CAL_CACHE: dict[str, tuple[bool | None, str]] = {}
_calendar_lock = threading.Lock()
_retry_at: dict[str, float] = {}
_warned_at: dict[str, float] = {}
_warn_lock = threading.Lock()


def clock() -> datetime:
    return datetime.now(CN)


def minute(t: datetime) -> int:
    return t.hour * 60 + t.minute


def download(url: str, referer: str = "https://gu.qq.com/") -> bytes:
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": referer,
                                "Cache-Control": "no-cache"})
    try:
        with urlopen(req, timeout=4) as r:
            return r.read(1_000_000)
    except (OSError, HTTPException) as exc:
        # 仅记录目标域名、错误类型和错误码，避免泄露代理地址或请求参数。
        host = urlsplit(url).hostname
        with _warn_lock:
            now = time.monotonic()
            if host not in _warned_at or now - _warned_at[host] >= 60:
                _warned_at[host] = now
                cause = getattr(exc, "reason", exc)
                code = (getattr(exc, "code", None) or getattr(cause, "winerror", None)
                        or getattr(cause, "errno", None))
                logging.warning("download failed host=%s error=%s code=%s proxy_configured=%s",
                                host, type(exc if isinstance(cause, str) else cause).__name__,
                                code, bool(getproxies().get(req.type)))
        if isinstance(exc, HTTPException):
            raise OSError("HTTP response interrupted") from exc
        raise


def cached_calendar_day(day: date) -> tuple[bool | None, str]:
    """巡检只读守护线程的日历，不同步等待外部请求。"""
    return _CAL_CACHE.get(day.isoformat(), (None, "等待交易日历"))


def calendar_day(day: date, fetch=download) -> tuple[bool | None, str]:
    """(是否交易日, 依据)。周末直接否；优先上交所，再本地休市公告。

    按自然日缓存，避免上位机高频刷新反复打上交所日历接口。
    """
    iso = day.isoformat()
    hit = _CAL_CACHE.get(iso)
    if hit and hit[0] is not None:
        return hit
    # 十二个个体共用首次查询。未知结果一分钟后重试，不能把断网当作整日休市。
    with _calendar_lock:
        hit = _CAL_CACHE.get(iso)
        if hit and (hit[0] is not None or time.monotonic() < _retry_at.get(iso, 0)):
            return hit
        result = _query_calendar(day, fetch)
        if result[0] is None:
            _retry_at[iso] = time.monotonic() + 60
        else:
            _retry_at.pop(iso, None)
        _CAL_CACHE[iso] = result
        return result


def _query_calendar(day, fetch):
    iso = day.isoformat()
    if day.weekday() >= 5:
        result = (False, "周末")
    else:
        result = None
        try:
            body = fetch("https://www.sse.com.cn/js/common/systemDate_global.js",
                         "https://www.sse.com.cn/").decode("utf-8", "replace")
            stamp = re.search(r'systemDate_global\s*=\s*"([\d-]+)"', body)
            flag = re.search(r'whetherTradeDate_global\s*=\s*(true|false)\b', body)
            if stamp and flag and stamp[1] == iso:
                result = (flag[1] == "true", "上交所交易日历")
        except (OSError, ValueError) as exc:
            logging.debug("SSE calendar unavailable: %s", exc)
        if result is None and day.year == 2026:
            key = day.month * 100 + day.day
            result = (not any(a <= key <= b for a, b in HOLIDAYS_2026),
                      "上交所 2026 休市公告")
        if result is None:
            result = (None, "未能确认交易日")
    return result


def session(m: int) -> int:
    if MORNING[0] <= m < MORNING[1]:
        return 1
    if AFTERNOON[0] <= m < AFTERNOON[1]:
        return 2
    return 0


def phase(t: datetime, is_trading_day: bool | None) -> str:
    if is_trading_day is None:
        return "日历待核实"
    if not is_trading_day:
        return "休市"
    m = minute(t)
    if m < 555:
        return "开盘前"
    if m < 570:
        return "集合竞价"
    if m < 690:
        return "上午交易"
    if m < 780:
        return "午间休市"
    if m < 900:
        return "下午交易"
    if m < REVIEW_MINUTE:
        return "收盘结算"
    return "已复盘"


def holding_seconds(start: int, end: int) -> int:
    """持仓秒数扣除午休。T+1 跨日按自然秒保留。"""
    if not start or end <= start:
        return 0
    a = datetime.fromtimestamp(start, CN)
    b = datetime.fromtimestamp(end, CN)
    if a.date() != b.date():
        return end - start
    left = max(minute(a) * 60 + a.second, MORNING[1] * 60)
    right = min(minute(b) * 60 + b.second, AFTERNOON[0] * 60)
    return end - start - max(0, right - left)


def day_bounds(day: date) -> tuple[int, int]:
    s = int(datetime.combine(day, datetime.min.time(), CN).timestamp())
    return s, s + 86400
