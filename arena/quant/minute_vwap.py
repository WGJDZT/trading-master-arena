"""分钟 VWAP / TWAP 偏离信号。

移植自 scripts/quant/minute_data.py 的指标计算（原脚本仅支持加密分钟数据，
此处改为 A 股快照累计均价口径）。价格偏离 VWAP 且企稳时做多。
"""
from __future__ import annotations


def signal(bars_by_code: dict[str, list[dict]], quotes: dict | None = None,
           disc_bp: int = 30) -> dict[str, float]:
    out = {c: 0.0 for c in bars_by_code}
    quotes = quotes or {}
    for code, q in quotes.items():
        if code not in out or not hasattr(q, "vwap"):
            continue
        if q.vwap > 0 and q.last < q.vwap and q.last >= q.prev:
            # 价格低于当日均价但未破昨收，视为相对低位企稳
            if (q.vwap - q.last) * 10000 // max(1, q.vwap) <= disc_bp:
                out[code] = 1.0
    return out
