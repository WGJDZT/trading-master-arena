"""基本面因子过滤：PE / PB / ROE。

移植自 scripts/quant/factor_fundamental.py。公开快照不含财务字段，
通过 arena.fundamentals 提供的可选数据源注入；无数据时明确跳过，不臆造数值。
"""
from __future__ import annotations


def signal(bars_by_code: dict[str, list[dict]], pe_max: float = 20.0,
           pb_max: float = 3.0, roe_min: float = 8.0,
           fundamentals: dict[str, dict] | None = None) -> dict[str, float]:
    out = {c: 0.0 for c in bars_by_code}
    fundamentals = fundamentals or {}
    qualified = []
    for code in bars_by_code:
        f = fundamentals.get(code)
        if not f:
            continue
        try:
            pe, pb, roe = float(f["pe"]), float(f["pb"]), float(f["roe"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < pe <= pe_max and 0 < pb <= pb_max and roe >= roe_min:
            qualified.append(code)
    if qualified:
        out[qualified[0]] = 1.0
    return out
