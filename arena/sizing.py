"""模拟仓新开仓预算。只读当前权益和已完整平仓历史，不决定选股或离场。"""
from __future__ import annotations

from .config import MAX_POSITIONS


def plan(history: dict, equity: int, cash: int, held: int, *,
         trend: bool = False, cover: int = 0, code: str = "") -> dict:
    """按分和基点计算，向下取预算。回补和卖出不受新仓限制。"""
    wins, trades = history["wins"], history["trades"]
    rate = (wins + 4) * 10000 // (trades + 8)
    # 同标的以其他样本的平滑胜率为 8 笔先验，不重复计入同一笔胜负。
    # 用整数分式一次取整。没有同标的历史时，直接使用个体平滑胜率。
    sample = history["symbols"].get(code, {})
    n, w = sample.get("trades", 0), sample.get("wins", 0)
    others = trades - n + 8
    adjusted = (w * others + 8 * (wins - w + 4)) * 10000 // ((n + 8) * others)
    max_slots, span, reserve_bp = (6, 5, 4000) if trend else (8, 7, 1500)
    limit = min(MAX_POSITIONS, max_slots, 2 + (wins + 4) * span // (trades + 8))
    room = max(0, limit - held)
    # 仓位越多，下一笔预算越小。用成交后的实际在仓数，同一行情帧也逐笔重算。
    weight_bp = (300 * 10000 + 1200 * adjusted) * max(0, 100 - 5 * held) // 1000000
    equity = max(0, equity)
    floor = (equity * reserve_bp + 9999) // 10000
    available = max(0, cash - floor - cover)
    budget = min(available, equity * weight_bp // 10000) if room else 0
    return dict(wins=wins, trades=trades, rate_bp=rate, adjusted_bp=adjusted,
                symbol_trades=n, symbol_wins=w, limit=limit, room=room, held=held,
                reserve_bp=reserve_bp, cash_floor=floor, cover=cover,
                weight_bp=weight_bp, available=available, budget=budget)
