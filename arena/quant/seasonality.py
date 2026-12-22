"""日历效应：月份/周内效应，只保留做多信号。

移植自 scripts/quant/seasonality.py。
"""
from __future__ import annotations

from datetime import date

from .base import last_closes


def signal(bars_by_code: dict[str, list[dict]], bullish_months: list[int] | None = None,
           bearish_months: list[int] | None = None, bullish_weekdays: list[int] | None = None,
           use_weekday: bool = False, today: date | None = None) -> dict[str, float]:
    bullish_months = bullish_months or [1, 2, 3, 11, 12]
    bearish_months = bearish_months or [5, 6, 7, 8, 9]
    bullish_weekdays = bullish_weekdays or [4]  # 周五
    today = today or date.today()
    out = {c: 0.0 for c in bars_by_code}
    month_ok = today.month in bullish_months
    week_ok = (not use_weekday) or (today.weekday() in bullish_weekdays)
    bearish = today.month in bearish_months
    if not (month_ok and week_ok) or bearish:
        return out
    # 满足日历多头条件时，选择近期动量最强的一只
    scored = {}
    for code, bars in bars_by_code.items():
        closes = last_closes(bars, 21)
        if len(closes) >= 21:
            scored[code] = closes[-1] / closes[-21] - 1
    if scored:
        best = max(scored, key=scored.get)
        out[best] = 1.0
    return out
