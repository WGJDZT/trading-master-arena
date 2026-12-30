"""模拟仓新开仓预算。选股之后按信号、历史结果和本轮顺位定额。"""
from __future__ import annotations

from math import isqrt

from . import market_weight
from .config import MAX_POSITIONS

WINDOW = 50

# 每种打法的单笔基础比例、上限、现金留存，单位为权益基点。
# 上限不代表目标仓位。只有已通过策略筛选且可成交的信号才有实际投入。
PROFILES = {
    "dragon_board":      (600, 3000,    0),
    "full_board":       (10000, 10000,  0),
    "momentum_break":    (300, 2400,  500),
    "limit_down_bounce": (300, 2400,  500),
    "gap_momentum":      (300, 2300,  500),
    "tail_overnight":    (300, 2200,  500),
    "low_dig":           (250, 2000,  800),
    "factor_multi":      (500, 3000,  500),
    "pair_trading":      (300, 2400,  500),
    "volatility":        (350, 2200,  800),
    "seasonality":       (400, 2800,  800),
    "etf_hft":           (200, 1800, 1000),
    "trend_t":           (250, 1800, 4000),
}


def profile(key, params):
    return params.get("engine", key) if key == "quant" else key


def band(strength):
    return "强" if strength >= 70 else "中" if strength >= 40 else "弱"


def summarize(samples):
    """按已经完整平仓的开仓样本统计同股和同强度表现。"""
    result = {"wins": 0, "trades": len(samples), "symbols": {}}
    for code, won, level in samples:
        item = result["symbols"].setdefault(code, {"wins": 0, "trades": 0})
        item["trades"] += 1
        item["wins"] += won
        result["wins"] += won
        if level:
            group = result.setdefault("bands", {}).setdefault(level, {"wins": 0, "trades": 0, "symbols": {}})
            same = group["symbols"].setdefault(code, {"wins": 0, "trades": 0})
            for stats in (group, same):
                stats["wins"] += won
                stats["trades"] += 1
    return result


def plan(history: dict, equity: int, cash: int, held: int, *,
         trend: bool = False, cover: int = 0, code: str = "", strategy: str = "",
         strength: int = 50, rank: int = 1, environment=None) -> dict:
    """按分和基点计算，向下取预算。回补和卖出不受新仓限制。"""
    wins, trades = history["wins"], history["trades"]
    rate = (wins + 4) * 10000 // (trades + 8)
    strength = min(100, max(0, int(strength)))
    rank = max(1, int(rank))
    # 把历史拆成三个互斥集合。其余样本 → 同强度的其他票 → 同票。
    # 各层按八笔先验收缩。未记录强度的旧成交不臆造分档。
    sample = history["symbols"].get(code, {})
    n, w = sample.get("trades", 0), sample.get("wins", 0)
    group = history.get("bands", {}).get(band(strength), {})
    overlap = group.get("symbols", {}).get(code, {})
    bn = group.get("trades", 0) - overlap.get("trades", 0)
    bw = group.get("wins", 0) - overlap.get("wins", 0)
    num, den = wins-w-bw+4, trades-n-bn+8
    for won, count in ((bw, bn), (w, n)):
        if count:
            num, den = won*den + 8*num, (count+8)*den
    adjusted = num * 10000 // den

    trend = trend or strategy == "trend_t"
    minimum, cap, reserve_bp = PROFILES.get("trend_t" if trend else strategy, (250, 2000, 800))
    # 全仓打板的基础比例和上限都为 100%，强度、胜率和顺位仅供复盘。
    limit = min(MAX_POSITIONS, 6) if trend else MAX_POSITIONS
    if strategy == "full_board":
        limit = 1
    room = max(0, limit - held)
    # 胜率为 50% 时不改变信号强度带来的增量。低胜率不再同时削减仓数。
    # 只比较同批合格信号，上一批持仓数量不参与单笔权重的计算。
    # 龙头已通过高涨幅筛选，区间内涨幅又在信号中平方计分。单独以平方根映射
    # 增配幅度，避免刚过门槛的合格票被二次压低。实际分档仍用原始强度。
    scale = isqrt(strength * 100) if strategy == "dragon_board" else strength
    # 同股或同档表现相对自身常态的偏差单独计入，避免整手取整吞掉差异。
    factor = max(1000, 2000 + adjusted * 8 // 5 + adjusted - rate)
    # 胜率较高时平滑趋近上限，避免多个不同强度都被截成相同的满额。
    denominator = 1_000_000 + max(0, factor - 10000) * scale
    edge = (cap-minimum) * scale * factor // denominator
    # 低波引擎的合格票同分，选股顺序由代码决定，不能把代码大小当作资金依据。
    step = {"volatility": 0, "gap_momentum": 40, "momentum_break": 35,
            "tail_overnight": 25}.get(strategy, 16)
    weight_bp = minimum + edge * 100 // (100 + step * (rank-1))
    equity = max(0, equity)
    floor = (equity * reserve_bp + 9999) // 10000
    available = max(0, cash - floor - cover)
    budget = min(available, equity * weight_bp // 10000) if room else 0
    plan = dict(wins=wins, trades=trades, rate_bp=rate, adjusted_bp=adjusted,
                strength=strength, rank=rank, cap_bp=cap, band_trades=bn, band_wins=bw,
                symbol_trades=n, symbol_wins=w, limit=limit, room=room, held=held,
                reserve_bp=reserve_bp, cash_floor=floor, cover=cover,
                weight_bp=weight_bp, available=available, budget=budget)
    return market_weight.apply(plan, strategy, equity, code, environment, minimum)
