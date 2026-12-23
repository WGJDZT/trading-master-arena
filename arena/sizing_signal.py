"""仅对已选出的新仓评价入场强度。50 为中性，分数不代表历史胜率。

每次只读候选本身的盘口及已完成日线，配对策略再读另一条腿。
归一化区间只决定预算倾斜程度，不增删标的、不改变开仓顺序或门槛。
"""
from __future__ import annotations

from math import atan, isfinite, pi
from statistics import fmean

from .quant import factor_multi, volatility
from .strategies import Context, make
from .strategies.quant_holding import DailyReview


def _unit(x, low, high):
    """映射到 0～1，区间退化时不给方向。"""
    return min(1., max(0., (x - low) / (high - low))) if high > low else .5


def _above(value, midpoint):
    """没有天然上限的正向信号在 midpoint 得 50 分，保留高分段的差异。"""
    value = max(0., value)
    return value / (value + midpoint)


def _centered(value, width):
    """无固定边界的因子在正负一个尺度处分别为 75 和 25 分。"""
    return .5 + atan(value / width) / pi


def _etf_strength(score):
    return _centered(score - 50, 75)


def _open_score(value, low, high):
    """保留原打分排序，超过参考区间七成后平滑趋近上限。"""
    if high <= low:
        return .5
    x = max(0., (value - low) / (high - low))
    return x if x <= .7 else .7 + .3 * _above(x - .7, .3)


def _history(ctx, code, count, *, placeholder=False):
    bars = ctx.bars.get(code, ())
    # 旧样本无日期时，打板、反核、突破按各自原约定忽略末根当日占位。
    if placeholder and bars and "day" not in bars[-1]:
        bars = bars[:-1]
    rows = factor_multi._window(bars, count, ctx.day)
    if any(not isfinite(b["close"]) or b["close"] <= 0 for b in rows):
        return ()
    return rows


def _dragon(ctx, q, p, change, premium):
    rows = _history(ctx, q.code, 10, placeholder=True)
    streak = 0
    for b in reversed(rows):
        if not b.get("high") or b["close"] < b["high"] * .995:
            break
        streak += 1
    # 无日线时连续性取中性。区间内涨幅使用平方，使临近涨停的票仍能分出强弱。
    continuity = _above(streak, 1.5) if rows and rows[-1].get("high") else .5
    rise = _unit(change, p["min_pct"], p["max_pct"])
    near_high = _unit((q.last / q.high - 1) * 10000, -180, 0)
    return (.42 * rise ** 2 + .24 * continuity
            + .19 * _unit(premium, -50, 450) + .15 * near_high)


def _quant(ctx, code, p):
    engine = p["engine"]
    if engine == "pair_trading":
        # DailyReview 会检查配对日期，传入两只股票的子集，避免重新遍历全市场。
        pair = p.get("universe") or ()
        if len(pair) != 2 or code not in pair:
            return .5
        other = pair[1] if code == pair[0] else pair[0]
        subset = {c: ctx.bars.get(c, ()) for c in (code, other)}
        result = DailyReview(engine, ctx.day, subset, (code, other))._pair(code)
        return _open_score(-result[0], 2, 5) if result else .5
    if engine == "volatility":
        rows = _history(ctx, code, 141)
        if len(rows) < 25:
            return .5
        pct = volatility._percentile(tuple(b["close"] for b in rows), 20)
        return 1 - _unit(pct, 0, 20) if pct is not None else .5
    rows = _history(ctx, code, 21)
    if len(rows) < 21:
        return .5
    closes = tuple(b["close"] for b in rows)
    if engine == "seasonality":
        return _centered(closes[-1] / closes[0] - 1, .40)
    if engine == "factor_multi":
        # 截面排名已由原引擎完成。用相同四项原始因子等权描述单票，
        # 不把引擎的二值多头信号当成百分比，也不重新计算全市场 Z 分数。
        volumes = tuple(b.get("volume") for b in rows[-20:])
        if any(v is None or not isfinite(v) or v < 0 for v in volumes):
            return .5
        momentum, reversal, low_vol, ratio = factor_multi._factors(closes, volumes, 20)
        if ratio is None:
            return .5
        return (_centered(momentum, .15) + _centered(reversal, .10)
                + _centered(low_vol + .02, .015) + _centered(ratio - 1, .75)) / 4
    return .5


def daily_strength(engine, day, bars, code, universe=None):
    """供逐日回放使用。量化四种打法只取当日以前的完整日线。"""
    from types import SimpleNamespace
    ctx = SimpleNamespace(day=day, bars=bars)
    try:
        value = _quant(ctx, code, dict(engine=engine, universe=universe))
        return round(100 * value) if isfinite(value) else 50
    except (ArithmeticError, LookupError, TypeError, ValueError):
        return 50


def _signal(key, ctx, q):
    strategy = make(key, ctx.params)
    p = strategy.params
    if key == "quant":
        return _quant(ctx, q.code, p)
    if key == "etf_hft":
        result = strategy._score(q, p)
        return _etf_strength(result[0]) if result else .5
    change = (q.last / q.prev - 1) * 10000
    premium = (q.last - q.vwap) * 10000 // q.vwap
    if key in ("dragon_board", "full_board"):
        return _dragon(ctx, q, p, change, premium)
    if key == "tail_overnight":
        excess = max(0, premium - p["min_strength_bp"])
        return _above(excess ** 1.6, 350 ** 1.6)
    if key == "gap_momentum":
        gap = (q.opening / q.prev - 1) * 10000
        return _open_score(gap + premium, p["min_gap_bp"], p["max_gap_bp"] + 200)
    if key == "momentum_break":
        n = min(5, p["lookback"])
        rows = _history(ctx, q.code, n, placeholder=True)
        if len(rows) < n or any(b["volume"] < 0 for b in rows):
            return .5
        ratio = q.volume / fmean(b["volume"] for b in rows)
        raw = change + premium + int(ratio * 100)
        return _open_score(raw, p["min_chg_bp"] + p["vol_ratio"] * 100, p["max_chg_bp"] + 500)
    if key == "limit_down_bounce":
        n = p["drop_days"]
        # 入场时已核对交易日是否完整，此处不再调用遍历全市场的 _prior_days。
        rows = _history(ctx, q.code, n, placeholder=True)
        if len(rows) < n:
            return .5
        drop = (q.last / rows[0]["close"] - 1) * 10000
        rebound = (q.last / q.low - 1) * 10000
        return _open_score(rebound - drop // 4, p["rebound_bp"], p["rebound_bp"] + 800)
    if key == "trend_t":
        n = p["ma_window"]
        rows = _history(ctx, q.code, n)
        if len(rows) < n:
            return .5
        ma = fmean(b["close"] for b in rows)
        return _above((q.last / ma - 1) * 10000, 500)
    if key == "low_dig":
        rows = _history(ctx, q.code, p["lookback"])
        _, _, detail = strategy._setup(rows, q)
        if not detail or detail["hi"] <= detail["lo"]:
            return .5
        near = min(abs(q.last / detail[k] - 1) for k in ("ma10", "ma20")) * 10000
        # 低于历史低点后仍按贴合均线程度与相对分位区分，不把负分位全部截为零。
        pct = detail["pct"]
        depth = (.85 + .15 * _above(-pct, 10) if pct < 0
                 else .85 * (1 - _unit(pct, 0, p["max_pct"])))
        return .7 * depth + .3 * (1 - _unit(near, 0, p["ma_tol_bp"]))
    return .5


def strength(key: str, ctx: Context, code: str) -> int:
    """原策略选股之后、分配新仓预算之前调用。缺失或无效数据不影响原准入。"""
    try:
        q = ctx.fresh(code)
        if not q or q.code != code:
            return 50
        value = _signal(key, ctx, q)
        return round(100 * value) if isfinite(value) else 50
    except (ArithmeticError, LookupError, TypeError, ValueError):
        return 50
