"""只读计算各策略的目标达成情况。开仓指持仓从零变正，趋势做 T 单独按高抛计。"""
from __future__ import annotations

import re
from dataclasses import dataclass


_BOARD_GOAL = ("当日封板率", "买入当日收盘封板次数 ÷ 总开仓次数。收盘价须等于昨收上浮 10% 后按分四舍五入的涨停价。")
_GOALS = {
    "dragon": _BOARD_GOAL,
    "qpair": _BOARD_GOAL,
    "trend": ("做T降本率", "每次高抛当日按原股数接回，扣除双边费用后价差为正。"),
    "hft": ("日内止盈达成率", "开仓当日以“日内T止盈”清仓，超时、止损或尾盘退出不计达标。"),
    "tail": ("隔夜溢价兑现率", "开仓后第一个交易日清仓，扣除双边费用后整轮净盈利。"),
    "low": ("波段目标达成率", "以“达到波段目标”清仓，尚未清仓的开仓待观察。"),
    "break": ("追涨延续率", "开仓日收盘价高于首次买入成交价。"),
    "reverse": ("反核翻红率", "开仓日收盘价高于当日行情记录的昨收价。"),
    "gap": ("高开守住率", "开仓日收盘涨幅保留两位小数，不低于买入记录中的高开涨幅。"),
    "qmulti": ("量化目标达成清仓率", "以“量化目标达成”清仓，尚未清仓的开仓待观察。"),
    "qseason": ("动量延续率", "下一交易日收盘价高于开仓日收盘价。"),
    "qvol": ("波动收敛率", "下一交易日收盘涨跌幅的绝对值小于开仓日，两天各自以昨收为基准。"),
    "pair_trading": ("配对比值回升率", "开仓后仍持仓的收盘时点，601398 与 601988 的收盘价比值曾高于开仓日。"),
}


@dataclass
class _Round:
    first: dict
    remaining: int = 0
    net: int | None = 0
    exit_day: str = ""
    exit_reason: str = ""
    invalid: bool = False

    def cash_flow(self, fill):
        if self.net is None:
            return
        if any(not isinstance(fill.get(k), int) or fill[k] < 0
               for k in ("amount", "fee", "stamp", "impact")) or not fill["amount"]:
            self.net = None
            return
        sign = 1 if fill["side"] == "卖出" else -1
        self.net += sign * fill["amount"] - fill["fee"] - fill["stamp"] - fill["impact"]


def _rounds(agent_id, fills, cutoff):
    """同标的逐次配对。做 T 只认高抛及其后同日的指定回补成交。"""
    active = {}
    trend = agent_id == "trend"
    for row in fills:
        if row["day"] > cutoff:
            continue
        f = dict(row)
        code, side = f["code"], f["side"]
        if side not in ("买入", "卖出"):
            continue
        start = side == ("卖出" if trend else "买入")
        if trend:
            reason = f.get("reason") or ""
            cover = not start and reason == "正T回落接回"
            if code in active and (not cover or active[code].first["day"] != f["day"]):
                yield active.pop(code)
            if not (cover or (start and reason.startswith("冲高做T卖出"))):
                continue
        if start and code not in active:
            active[code] = _Round(f)
        if code not in active:
            continue
        trade = active[code]
        if not isinstance(f.get("qty"), int) or f["qty"] <= 0:
            trade.invalid = True
            yield active.pop(code)
            continue
        trade.remaining += f["qty"] if start else -f["qty"]
        if agent_id in ("tail", "trend"):
            trade.cash_flow(f)
        if trade.remaining <= 0:
            trade.invalid = trade.remaining < 0
            trade.exit_day = f["day"]
            trade.exit_reason = f.get("reason") or ""
            yield active.pop(code)
    yield from active.values()


def _exit_goal(agent_id, trade, next_day):
    day = trade.first["day"]
    if agent_id == "tail":
        if not next_day:
            return "pending", "等待下一交易日收盘"
        if trade.exit_day != next_day:
            return False, "下一交易日未完成清仓"
    elif agent_id == "trend":
        if not trade.exit_day:
            return False, f"当日尚有 {trade.remaining} 股未接回"
    else:
        if agent_id == "hft" and trade.exit_day != day:
            return False, "开仓当日未清仓"
        if not trade.exit_day:
            return "pending", "尚未清仓"
        if not trade.exit_reason:
            return "missing", "缺少清仓原因"
        target = {"low": "达到波段目标", "qmulti": "量化目标达成", "hft": "日内T止盈"}
        return trade.exit_reason.startswith(target[agent_id]), trade.exit_reason
    if trade.net is None:
        return "missing", "缺少成交金额或双边费用"
    what = "次日清仓" if agent_id == "tail" else f"当日接回 {trade.first['qty']} 股"
    return trade.net > 0, f"{what} · 扣费后 {trade.net / 100:+,.2f} 元"


def _pair_goal(trade, days, index, prices):
    if trade.first["code"] != "601398":
        return "missing", "开仓标的与约定的配对多头不符"

    def pair(day):
        a, b = prices("601398", day), prices("601988", day)
        return (a[1], b[1]) if a and b else None

    base = pair(days[index])
    if not base:
        return "missing", "开仓日缺少配对收盘价"
    gap = False
    for i in range(index + 1, len(days)):
        if trade.exit_day and days[i] >= trade.exit_day:
            break  # 当天盘中已清仓，不能借收盘后的比值判定成功
        current = pair(days[i])
        if not current:
            gap = True
        elif current[0] * base[1] > base[0] * current[1]:
            return True, f"{days[i]} 收盘比值回升"
    if gap:
        return "missing", "持仓期间缺少配对收盘价"
    if not trade.exit_day:
        return "pending", f"开仓收盘比值 {base[0] / base[1]:.4f} · 等待回升"
    return False, "清仓前未出现收盘比值回升"


def _price_goal(agent_id, first, next_day, prices):
    code, day = first["code"], first["day"]
    current = prices(code, day)
    if not current:
        return "missing", "开仓日缺少已核实的收盘行情"
    prev, close = current
    evidence = f"收盘 {close / 1000:.3f} 元"
    if agent_id in ("dragon", "qpair"):
        limit = (prev * 110 + 500) // 1000 * 10  # 厘换分，按分四舍五入，再转回厘
        return close == limit, f"{evidence} · 涨停价 {limit / 1000:.2f} 元"
    if agent_id == "reverse":
        return close > prev, f"{evidence} · 昨收 {prev / 1000:.3f} 元"
    if agent_id == "break":
        price = first.get("price")
        if not isinstance(price, int) or price <= 0:
            return "missing", "缺少开仓成交价"
        return close > price, f"{evidence} · 开仓 {price / 1000:.3f} 元"
    if agent_id == "gap":
        match = re.search(r"竞价高开\s*(\d{1,3})(?:\.(\d{1,2}))?\s*[%％]", first.get("reason") or "")
        if not match:
            return "missing", "缺少买入时记录的高开涨幅"
        gap_bp = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
        bp = (abs(close - prev) * 20000 + prev) // (2 * prev)
        bp = bp if close >= prev else -bp
        return bp >= gap_bp, f"记录高开 {gap_bp / 100:.2f}% · 收盘涨幅 {bp / 100:.2f}%"
    if not next_day:
        return "pending", f"{evidence} · 等待下一交易日"
    following = prices(code, next_day)
    if not following:
        return "missing", "下一交易日缺少已核实的收盘行情"
    ref, value = following
    if agent_id == "qseason":
        return value > close, f"{evidence} · 次日收盘 {value / 1000:.3f} 元"
    shrink = abs(value - ref) * prev < abs(close - prev) * ref
    return shrink, f"绝对涨跌幅 {abs(close-prev)/prev:.2%} → {abs(value-ref)/ref:.2%}"


def _counts():
    return dict(total=0, hits=0, eligible=0, pending=0, missing=0)


def evaluate(agent_id, fills, days, prices):
    """归属开仓日（趋势按高抛日），待观察和缺证不进入已判定分母。"""
    if agent_id not in _GOALS or not days:
        return None
    title, formula = _GOALS[agent_id]
    unit = "高抛" if agent_id == "trend" else "开仓"
    cutoff = days[-1]
    indices = {d: i for i, d in enumerate(days)}
    total, today, samples = _counts(), _counts(), []

    def quote(code, day):
        value = prices(code, day)
        if value and len(value) == 2 and all(isinstance(x, int) and x > 0 for x in value):
            return value
        return None

    for trade in _rounds(agent_id, fills, cutoff):
        first = trade.first
        day = first["day"]
        index = indices.get(day)
        if index is None or trade.invalid:
            result, note = "missing", "缺少可核实的开仓日或成交数量"
        else:
            next_day = days[index + 1] if index + 1 < len(days) else None
            if agent_id in ("trend", "tail", "low", "hft", "qmulti"):
                result, note = _exit_goal(agent_id, trade, next_day)
            elif agent_id == "pair_trading":
                result, note = _pair_goal(trade, days, index, quote)
            else:
                result, note = _price_goal(agent_id, first, next_day, quote)
        hit = result if isinstance(result, bool) else None
        for bucket in ((total, today) if day == cutoff else (total,)):
            bucket["total"] += 1
            bucket["eligible" if hit is not None else result] += 1
            bucket["hits"] += hit is True
        if day == cutoff:
            samples.append((first["id"], dict(code=first["code"], name=first.get("name") or first["code"],
                                              day=day, hit=hit, pending=result == "pending", note=note)))
    samples.sort(key=lambda item: item[0])
    return dict(title=title, formula=formula, unit=unit, day=cutoff, **total, today=today,
                samples=[item for _, item in samples])
