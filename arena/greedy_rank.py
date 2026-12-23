"""在各个体当日已入选的股票中滚动比较，每只股票保留最优来源。

温度和强度的权重是模拟假设，预估值未经概率校准。只读本轮输入，
不重跑选股、不访问账本，也不使用原个体的持仓限额。
"""
from __future__ import annotations

from datetime import datetime

from . import clock, sizing
from .account import Account
from .config import LOT, MARKET_STOCK, tradable

# 仅调整主体模拟的连续评分。两个权重互补，来源个体本身的评分、预算与交易不变。
STRENGTH_WEIGHT = .2
TEMPERATURE_WEIGHT = 1 - STRENGTH_WEIGHT


def temperature(frame: dict) -> tuple[float | None, int, int]:
    """与市场看板一致，按整帧整数基点划分涨跌，平盘也计入分母。"""
    total = up = down = 0
    for q in frame.values():
        if q.kind != MARKET_STOCK or q.prev <= 0:
            continue
        change = round((q.last / q.prev - 1) * 10000)
        total += 1
        up += change > 0
        down += change < 0
    return (round(up / total * 100, 1) if total else None), up, down


def _style(strategy: str) -> float:
    if strategy in ("dragon_board", "full_board", "momentum_break", "gap_momentum", "tail_overnight"):
        return 1.
    if strategy in ("low_dig", "limit_down_bounce"):
        return -1.
    return .5


def _order(item: dict) -> tuple:
    # 备案时没有卖一的票原顺位为 0。现在可买时仍参与，但同分不抢第一顺位。
    return (-item["rate_bp"], -item["score"], item["rank"] or float("inf"),
            item["code"], item["agent_id"])


def rank_today(now: datetime, frame: dict, capital: int, temp: float | None,
               boards: list[tuple[dict, list[dict], dict]]) -> list[dict]:
    """只比较单股全仓时可买至少一手的候选。入参资金为分，行情价格为厘。

    调用方按快照日期隔离当日名单，每个来源每票保留最近一次入选。
    历史基准沿用原个体近 50 次完整平仓的同票、同强度调整，连续分数
    每偏离中性一分修正 20bp。返回全部候选，首项即当前最优解。
    """
    minute = clock.minute(now)
    if capital <= 0 or temp is None or not 0 <= temp <= 100 or not clock.session(minute):
        return []
    day = now.date().isoformat()
    account = Account(cash=capital)
    best = {}
    for source, rows, history in boards:
        strategy = sizing.profile(source["strategy"], source["params"])
        if strategy == "etf_hft" or source.get("day", day) != day:
            continue
        adjustment = TEMPERATURE_WEIGHT * (temp - 50) * _style(strategy)
        for row in rows:
            code, last_m = row["code"], row["last_m"]
            if row.get("day", day) != day or not clock.session(last_m) or last_m > minute:
                continue
            q = frame.get(code)
            if (not q or q.code != code or q.kind != MARKET_STOCK or q.ask <= 0
                    or not tradable(code, q.name) or not q.valid(now)
                    or datetime.fromtimestamp(q.ts, now.tzinfo).date() != now.date()
                    or account.max_position_qty(q.ask) < LOT):
                continue
            # 备案的 score 是成交额档位。策略给出的原始选股分保存在 strength。
            strength, rank = row["strength"], row["rank"]
            plan = sizing.plan(history, capital, capital, 0, code=code, strategy=strategy,
                               strength=strength, rank=rank)
            score = round(50 + STRENGTH_WEIGHT * (strength - 50) + adjustment, 2)
            rate = plan["adjusted_bp"] + round((score - 50) * 20)
            item = dict(code=code, name=q.name, agent=source["name"], agent_id=source["id"],
                        strength=strength, score=score, rate_bp=max(100, min(9900, rate)),
                        wins=plan["wins"], trades=plan["trades"], rank=rank, last=q.last,
                        reason=row["reason"], last_m=last_m, adjusted_bp=plan["adjusted_bp"],
                        temperature=temp)
            if code not in best or _order(item) < _order(best[code]):
                best[code] = item
    return sorted(best.values(), key=_order)
