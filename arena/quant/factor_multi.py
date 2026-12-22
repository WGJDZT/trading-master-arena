"""多因子截面排名：动量 / 反转 / 低波 / 量比。

移植自 scripts/quant/factor_multi.py。只取多头，做空信号降级为观望。
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from math import isfinite
from statistics import fmean, stdev

from .base import zscore


def _window(bars, size, day):
    """共享日线按日期升序。剔除当日及以后的日线，不能改动其他策略的视图。"""
    end = len(bars)
    while end:
        last = bars[end - 1]
        stamp = last.get("day")
        if stamp and not isinstance(stamp, str):
            return []
        if not last.get("partial") and not (day and stamp and stamp >= day):
            break
        end -= 1
    sample = bars[max(0, end - size):end]
    if any(b.get("partial") for b in sample):
        return []
    dates = tuple(b.get("day") or "" for b in sample)
    if any(dates):
        try:
            if not _ordered(dates):
                return []
        except (TypeError, ValueError):
            return []
    return sample


@lru_cache(maxsize=512)
def _ordered(dates):
    days = [date.fromisoformat(d) for d in dates]
    return all(a < b for a, b in zip(days, days[1:]))


@lru_cache(maxsize=4096)
def _factors(closes, volumes, momentum_window):
    """与原版 shift、rolling(...).std(ddof=1) 和 rolling(...).mean() 对齐。"""
    momentum = closes[-1] / closes[-1 - momentum_window] - 1
    reversal = -(closes[-1] / closes[-6] - 1)
    returns = [closes[i] / closes[i - 1] - 1 for i in range(-len(volumes), 0)]
    # 原版为日收益率的样本标准差，不年化。缺失量比不计入该因子的截面统计。
    avg = fmean(volumes) if all(v is not None for v in volumes) else 0
    return momentum, reversal, -stdev(returns), volumes[-1] / avg if avg else None


def signal(bars_by_code: dict[str, list[dict]], momentum_window: int = 20,
           vol_window: int = 20, top_n: int = 1, day: str | None = None) -> dict[str, float]:
    out = {c: 0.0 for c in bars_by_code}
    if momentum_window < 1 or vol_window < 2 or top_n < 1:
        return out
    size = max(momentum_window, vol_window, 5) + 1
    samples = {c: _window(b, size, day) for c, b in bars_by_code.items()}
    # 截面只取同一天。全体都无日期的离线样本可按原顺序计算，不混入有日期行情。
    cutoff = max((b[-1].get("day") or "" for b in samples.values() if b), default="")
    scores = {}
    for code, bars in samples.items():
        if len(bars) < size or (bars[-1].get("day") or "") != cutoff:
            continue
        closes = tuple(b.get("close") for b in bars)
        if any(not isinstance(c, (int, float)) or not isfinite(c) or c <= 0 for c in closes):
            continue
        volumes = tuple(b.get("volume") for b in bars[-vol_window:])
        if any(v is not None and (not isinstance(v, (int, float)) or not isfinite(v) or v < 0)
               for v in volumes):
            continue
        scores[code] = _factors(closes, volumes, momentum_window)

    if len(scores) < 2:
        return out
    composite = dict.fromkeys(scores, 0.0)
    for i in range(4):
        for c, value in zscore({c: f[i] for c, f in scores.items()}).items():
            composite[c] += value
    for c in sorted(composite, key=composite.get, reverse=True)[:top_n]:
        out[c] = 1.0
    return out
