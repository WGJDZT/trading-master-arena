"""配对交易：价差 Z-score 均值回归。

移植自 scripts/quant/pair_trading.py。A 股不能卖空，做空腿降级为观望，
只保留「比值偏低做多 A 腿」这一符合现货纪律的方向。
"""
from __future__ import annotations

from statistics import mean, stdev


def signal(bars_by_code: dict[str, list[dict]], lookback: int = 60,
           entry_z: float = 2.0, exit_z: float = 0.5) -> dict[str, float]:
    codes = list(bars_by_code)[:2]
    out = {c: 0.0 for c in bars_by_code}
    if len(codes) != 2:
        return out
    a, b = codes
    da = {x["day"]: x["close"] for x in bars_by_code[a]}
    db = {x["day"]: x["close"] for x in bars_by_code[b]}
    common = sorted(set(da) & set(db))
    if len(common) < lookback + 1:
        return out
    ratio = [da[d] / db[d] for d in common if db[d] > 0]
    if len(ratio) < lookback + 1:
        return out
    window = ratio[-lookback - 1:-1]
    current = ratio[-1]
    m, sd = mean(window), stdev(window)
    if sd <= 0:
        return out
    z = (current - m) / sd
    if z < -entry_z:
        out[a] = 1.0          # 比值偏低 → 做多 A（放弃做空 B）
    elif abs(z) < exit_z:
        pass                  # 回归 → 平仓观望
    return out
