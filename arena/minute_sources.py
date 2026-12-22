"""按证券代码读取腾讯五日分时。无账本依赖，不补点，不以最新日替代历史日。"""
from __future__ import annotations

import json
import re
from datetime import date
from http.client import HTTPException
from urllib.request import Request, urlopen

from . import market


_URL = "https://web.ifzq.gtimg.cn/appstock/app/day/query?code="
_SOURCE = "腾讯财经五日分时"


def _price(raw) -> int:
    text = str(raw)
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,8})?", text):
        return 0
    try:
        return market.ticks(text)
    except ValueError:
        return 0


def _points(rows) -> list[list[int]]:
    # 原始记录形如 "0930 3.09 38780 11983020.00"，时间为北京时间。
    # 源可能还含 15:30 等盘后记录。只保留两个时段内真实返回的分钟价。
    values = {}
    for row in rows:
        if not isinstance(row, str):
            continue
        fields = row.split()
        if len(fields) < 2 or not re.fullmatch(r"[0-9]{2}[0-5][0-9]", fields[0]):
            continue
        hh, mm = divmod(int(fields[0]), 100)
        minute = hh * 60 + mm
        if 570 <= minute <= 690 or 780 <= minute <= 900:
            price = _price(fields[1])
            if price > 0:
                values[minute] = price
    return [[m, values[m]] for m in sorted(values)]


def _parse(payload, code: str) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
        return []
    sym = market.symbol(code)
    data = payload.get("data")
    obj = data.get(sym) if isinstance(data, dict) else None
    if not isinstance(obj, dict) or not isinstance(obj.get("data"), list):
        return []
    qt = obj.get("qt")
    quote = qt.get(sym) if isinstance(qt, dict) else None
    if isinstance(quote, list) and len(quote) >= 3 and str(quote[2]) != code:
        return []
    result = {}
    for block in obj["data"]:
        if not isinstance(block, dict) or not isinstance(block.get("data"), list):
            continue
        raw = str(block.get("date", ""))
        if not re.fullmatch(r"[0-9]{8}", raw):
            continue
        try:
            day = date(int(raw[:4]), int(raw[4:6]), int(raw[6:]))
        except ValueError:
            continue
        if day.weekday() >= 5:
            continue
        points = _points(block["data"])
        if points and (day not in result or len(points) > len(result[day]["points"])):
            # qt 只代表最新行情。历史前收必须取对应日期块自己的 prec。
            result[day] = dict(day=day.isoformat(), code=code, source=_SOURCE,
                               points=points, prev=_price(block.get("prec")))
    return [result[d] for d in sorted(result)]


def fetch_days(code: str) -> list[dict]:
    """单次请求获得可用的五日分时，按日升序，无数据或网络异常返回空列表。"""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        return []
    req = Request(_URL + market.symbol(code),
                  headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    try:
        with urlopen(req, timeout=2.5) as response:
            payload = json.loads(response.read(1_000_000))
    except (OSError, HTTPException, ValueError):
        return []
    return _parse(payload, code)


def fetch(code: str, day: str) -> dict:
    """只返回指定交易日。无对应日时保持请求日期，返回空点列和未知前收。"""
    empty = dict(day=day, code=code, source="", points=[], prev=0)
    try:
        target = date.fromisoformat(day)
    except (ValueError, TypeError):
        return empty
    if target.isoformat() != day or target.weekday() >= 5:
        return empty
    return next((row for row in fetch_days(code) if row["day"] == day), empty)
