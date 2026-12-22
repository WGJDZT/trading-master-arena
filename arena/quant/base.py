"""量化信号公共工具（纯标准库）。"""
from __future__ import annotations

from math import fsum, sqrt
from statistics import mean, stdev


def zscore(values: dict[str, float]) -> dict[str, float]:
    """截面 Z-score 标准化，样本不足返回全 0。"""
    valid = [v for v in values.values() if v is not None]
    if len(valid) < 2:
        return {k: 0.0 for k in values}
    m, sd = mean(valid), stdev(valid)
    if sd < 1e-12:
        return {k: 0.0 for k in values}
    return {k: 0.0 if v is None else (v - m) / sd for k, v in values.items()}


def pct_rank(series: list[float], value: float) -> float:
    """value 在 series 中的百分位（0-100）。"""
    if not series:
        return 50.0
    n = sum(1 for x in series if x <= value)
    return n / len(series) * 100


def returns(closes: list[int]) -> list[float]:
    return [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes)) if closes[i - 1] > 0]


def hv(closes: list[int], window: int = 20) -> float:
    r = returns(closes)
    if len(r) < window:
        return 0.0
    return stdev(r[-window:]) * (252 ** 0.5)


def last_closes(bars: list[dict], n: int) -> list[int]:
    return [b["close"] for b in bars[-n:]]


def realized_vol_by_day(bars: list[dict], window: int = 20) -> list[float | None]:
    """逐日滚动历史波动率。缺样用 None 表示，真实的零波动仍参与排名。"""
    return rolling_hv(tuple(b.get("close") for b in bars), window)


def rolling_hv(closes: tuple[int | None, ...], window: int) -> list[float | None]:
    if window < 2 or len(closes) <= window:
        return [None] * len(closes)
    # window 个日收益率需要 window + 1 个收盘价。无效报价不能跨日拼接。
    changes = [b / a - 1 if a and b and a > 0 and b > 0 else None
               for a, b in zip(closes, closes[1:])]
    out: list[float | None] = [None] * window
    for end in range(window, len(changes) + 1):
        sample = changes[end - window:end]
        if None in sample:
            out.append(None)
            continue
        # 与 hv 相同的样本标准差和年化系数，批量计算避免逐窗构造有理数。
        avg = fsum(sample) / window
        variance = fsum((r - avg) * (r - avg) for r in sample) / (window - 1)
        out.append(sqrt(variance) * sqrt(252))
    return out
