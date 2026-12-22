"""波动率均值回归：历史波动率百分位，低波做多。

移植自 scripts/quant/volatility.py。高波（原做空）降级为观望/平仓。
"""
from __future__ import annotations

from functools import lru_cache

from .base import pct_rank, rolling_hv


@lru_cache(maxsize=2048)
def _percentile(closes: tuple[int | None, ...], window: int) -> float | None:
    # 多轮选股复用同一批日线。按截取后的实际收盘序列及窗口缓存，日线改变即重算。
    series = rolling_hv(closes, window)
    cur = series[-1]
    if cur is None:
        return None
    hist = [v for v in series[window:-1] if v is not None]
    return pct_rank(hist, cur) if hist else None


def signal(bars_by_code: dict[str, list[dict]], hv_window: int = 20,
           lookback: int = 120, low_pct: float = 20.0,
           high_pct: float = 80.0, quotes: dict | None = None) -> dict[str, float]:
    out = {c: 0.0 for c in bars_by_code}
    for code, bars in bars_by_code.items():
        # 日线覆盖全市场，入场报价池已排除持仓、本帧已选和视野外标的。
        # 保留无 quotes 的离线调用，实际下单前仍由 ctx.fresh 核对时效。
        if quotes is not None and code not in quotes:
            continue
        if len(bars) < hv_window + 5 or lookback < 1 or hv_window < 2:
            continue
        # 当前及此前最多 lookback 期，各期取 hv_window 个日收益率。
        sample = bars[-(hv_window + lookback + 1):]
        pct = _percentile(tuple(b.get("close") for b in sample), hv_window)
        if pct is not None and pct < low_pct:
            out[code] = 1.0
        # pct > high_pct 原为做空，此处保持 0（观望）
    return out
