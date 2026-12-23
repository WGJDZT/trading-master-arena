"""桌面盯盘的只读入场预选。选股由原策略执行，此处只解释第一名的排序依据。"""
from __future__ import annotations

from dataclasses import replace
from statistics import mean

from .config import MORNING, AFTERNOON, TAIL_WINDOW
from .quant import volatility
from .strategies import Context, make
from .strategies.etf_hft import AFT_WIN, OPEN_WIN
from .strategies.limit_down_bounce import _base_close, _prior_days


# 左闭右开。低位挖掘自身没有时间门槛，只受个体运行器的交易时段约束。
_RANGES = {
    "dragon_board": (570, 880),
    "full_board": (570, 880),
    "trend_t": (575, 870),
    "momentum_break": (575, 870),
    "limit_down_bounce": (585, 870),
    "low_dig": (MORNING[0], AFTERNOON[1]),
    "tail_overnight": TAIL_WINDOW,
    "quant": (580, 880),
}


def windows(strategy_key: str, params: dict | None = None) -> tuple[tuple[int, int], ...]:
    """北京时间的开仓窗口，午间休市单独切开。"""
    if strategy_key == "etf_hft":
        return OPEN_WIN, AFT_WIN
    if strategy_key == "gap_momentum":
        start, stop = make(strategy_key, params).params["window"]
    else:
        start, stop = _RANGES[strategy_key]
    return tuple((max(a, start), min(b, stop)) for a, b in (MORNING, AFTERNOON)
                 if max(a, start) < min(b, stop))


def _quant_basis(engine, bars):
    # 四个引擎的原始输出是 1 或 0。显示各自的选取依据，不能将 1 解读为 100% 胜率。
    if engine == "factor_multi":
        return "动量、反转、低波、量比综合排名第 1"
    if engine == "pair_trading":
        return "配对价比 Z < −2，做多第一只"
    if engine == "volatility" and len(bars) >= 25:
        pct = volatility._percentile(tuple(b.get("close") for b in bars[-141:]), 20)
        if pct is not None:
            return f"波动率分位 {pct:.1f}% · 同分按代码降序"
    if engine == "seasonality" and len(bars) >= 21 and bars[-21]["close"]:
        momentum = bars[-1]["close"] / bars[-21]["close"] - 1
        return f"多头月份 · 20 日动量 {momentum:+.2%}"
    return "量化多头信号"


def basis(strategy_key: str, ctx: Context, code: str) -> str:
    """为本轮首选或同一帧已成交的首选提供依据，不重跑整个截面。"""
    q = ctx.quotes.get(code)
    if not q:
        return ""
    bars = ctx.bars.get(code, ())
    strategy = make(strategy_key, ctx.params)
    p = strategy.params
    if strategy_key == "quant":
        return _quant_basis(p["engine"], bars)
    if strategy_key == "etf_hft":
        score = strategy._score(q, p)
        return f"日内突破评分 {score[0]}" if score else ""
    if strategy_key == "low_dig":
        _, _, detail = strategy._setup(bars, q)
        return f"{p['lookback']} 日价格分位 {detail['pct']:.1f}% · 最低优先" if detail else ""
    if strategy_key == "trend_t":
        n = p["ma_window"]
        ma = mean(b["close"] for b in bars[-n:]) if len(bars) > n else 0
        return f"现价相对 MA{n} {q.last / ma - 1:+.2%}" if ma else ""
    if strategy_key == "limit_down_bounce":
        n = p["drop_days"]
        base = _base_close(bars, ctx.day, _prior_days(ctx, n), n)
        if not base:
            return ""
        drop = (q.last / base - 1) * 10000
        rebound = (q.last / max(1, q.low) - 1) * 10000
        return f"反核评分 {rebound - drop // 4:.1f} · 反弹 {rebound / 100:.2f}%"
    strength = (q.last - q.vwap) * 10000 // max(1, q.vwap)
    if strategy_key == "tail_overnight":
        return f"相对日内均价 {strength:+d} bp"
    if q.prev <= 0:
        return ""
    if strategy_key == "gap_momentum":
        gap = (q.opening / q.prev - 1) * 10000
        return f"高开与均价强度合计 {gap + strength:.1f} bp"
    if strategy_key in ("dragon_board", "full_board"):
        chg = strategy._change_bp(q)
        streak = 0
        for bar in reversed(bars[:-1]):
            if bar["close"] <= 0 or bar["close"] < bar["high"] * 0.995:
                break
            streak += 1
        return f"连续近高收盘 {streak} 日 · 涨幅 {chg / 100:+.2f}%"
    if strategy_key == "momentum_break" and len(bars) > p["lookback"]:
        chg = (q.last / q.prev - 1) * 10000
        hist = bars[-p["lookback"] - 1:-1]
        vr = q.volume / (mean(b["volume"] for b in hist[-5:]) or 1)
        return f"突破评分 {chg + strength + int(vr * 100):.1f} · 量比 {vr:.2f}"
    return ""


def pick(strategy_key: str, ctx: Context, *, cooldown=None) -> dict:
    """只预演新仓第一轮，ctx.quotes 与个体首轮相同，已排除已有持仓。

    保留原快照时钟以校验报价和清仓冷却。只对分钟窗口做预演，绝不复用正在
    交易的策略实例或调用撮合。筛选通过也不代表预算、仓位及卖一允许成交。
    """
    periods = windows(strategy_key, ctx.params)
    if not periods:
        return dict(code="", reason="无有效开仓时段", basis="", windows=periods)
    # 窗口前或午休时取下一段开始，全部结束后仅用于回看最后一段。
    minute = next((max(ctx.m, a) for a, b in periods if ctx.m < b), periods[-1][1] - 1)
    entry = replace(ctx, m=minute, entry_only=True, view="")
    strategy = make(strategy_key, ctx.params)
    if strategy_key == "etf_hft" and cooldown:
        for code, ts in cooldown.items():
            strategy.record_exit(code, ts)
    decision = strategy.decide(entry)
    if decision.action != "买入" or not decision.code:
        reason = decision.thought if decision.reason == "清仓后等待" else decision.reason
        return dict(code="", reason=reason, basis="", windows=periods)
    return dict(code=decision.code, reason=decision.reason, basis=basis(strategy_key, entry, decision.code),
                windows=periods)
