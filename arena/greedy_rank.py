"""在各个体当日已入选的股票中滚动比较，每只股票保留最优来源。

预估值来自历史模拟校准，可能与盘中结果存在偏差。只读本轮输入，
不重跑选股、不访问账本，也不使用原个体的持仓限额。
"""
from __future__ import annotations

from datetime import datetime
from math import exp, log

from . import clock, sizing
from .account import Account
from .config import LOT, MARKET_STOCK, tradable

# 仅调整主体模拟的连续评分。两个权重互补，来源个体本身的评分、预算与交易不变。
STRENGTH_WEIGHT = .2
TEMPERATURE_WEIGHT = 1 - STRENGTH_WEIGHT

# 冻结的校准系数。线上只读参数，不在交易时训练。
CALIBRATION = {'intercept': -0.460875246,
 'slope': 0.01,
 'offsets': {'dragon_board': 0.115196595,
             'factor_multi': 0.026476775,
             'full_board': -0.028883821,
             'gap_momentum': 0.305937224,
             'limit_down_bounce': 0.083066964,
             'low_dig': -0.163365218,
             'momentum_break': 0.003520517,
             'seasonality': -0.059191801,
             'tail_overnight': -0.044927933,
             'trend_t': -0.113528776,
             'volatility': -0.147344289},
 'typical': [562.336794, 377.638634, 2.949264],
 'profiles': {'dragon_board': [543.893877, 435.350255, 1.943779],
              'factor_multi': [576.620675, 339.755916, 2.491037],
              'full_board': [491.091088, 408.99161, 2.033235],
              'gap_momentum': [663.141297, 365.642761, 1.860878],
              'limit_down_bounce': [429.979443, 350.43034, 1.704457],
              'low_dig': [581.964775, 265.707702, 7.760794],
              'momentum_break': [545.269325, 371.479545, 1.722549],
              'seasonality': [712.33852, 523.490017, 2.041462],
              'tail_overnight': [531.431694, 445.434047, 1.388743],
              'trend_t': [684.748453, 476.490083, 1.858866],
              'volatility': [517.747261, 306.180133, 5.001994]},
 'amount_prior': 64,
 'days_prior': 48}


def calibrated_rate(raw, strategy, model):
    """原模型预估值和校准结果均使用基点。相同策略内保持单调。"""
    raw = max(100, min(raw, 9900))
    z = (model["intercept"] + model["offsets"].get(strategy, 0.)
         + model["slope"] * log(raw / (10000 - raw)))
    return max(100, min(9900, round(10000 / (1 + exp(-z)))))


def estimates(samples, strategy, model):
    """最近完整平仓的净收益率及交易日跨度，缺少样本时使用历史先验。"""
    up, down, days = model["profiles"].get(strategy, model["typical"])
    n, k = model["amount_prior"], model["days_prior"]
    gains, losses, duration = up * n, down * n, days * k
    wins = others = n
    for _, _, net_bp, age in samples:
        duration += age
        if net_bp > 0:
            gains += net_bp
            wins += 1
        else:
            losses -= net_bp
            others += 1
    return (round(gains / wins, 4), round(losses / others, 4),
            round(max(1., duration / (len(samples) + k)), 6))


def forecast(raw, strategy, stats, model):
    rate = calibrated_rate(raw, strategy, model)
    up, down, days = stats
    net = round((rate * up - (10000 - rate) * down) / 10000, 4)
    return dict(raw_rate_bp=raw, rate_bp=rate, upside_bp=up, downside_bp=down,
                expected_bp=net, expected_days=days, daily_bp=round(net / days, 4))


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
    return (-item["daily_bp"], -item["rate_bp"], -item["score"], item["rank"] or float("inf"),
            item["code"], item["agent_id"])


def rank_today(now: datetime, frame: dict, capital: int, temp: float | None,
               boards: list[tuple[dict, list[dict], dict]]) -> list[dict]:
    """只比较单股全仓时可买至少一手的候选。入参资金为分，行情价格为厘。

    调用方按快照日期隔离当日名单，每个来源每票保留最近一次入选。
    历史基准沿用原个体近 50 次完整平仓的同票、同强度调整，连续分数
    每偏离中性一分修正 20bp。按每交易日预估净收益率择优，同票保留最优来源。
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
        stats = estimates(history.get("payoffs", ()), strategy, CALIBRATION)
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
                        strength=strength, score=score,
                        wins=plan["wins"], trades=plan["trades"], rank=rank, last=q.last,
                        reason=row["reason"], last_m=last_m, adjusted_bp=plan["adjusted_bp"],
                        temperature=temp)
            item.update(forecast(max(100, min(9900, rate)), strategy, stats, CALIBRATION))
            if code not in best or _order(item) < _order(best[code]):
                best[code] = item
    return sorted(best.values(), key=_order)
