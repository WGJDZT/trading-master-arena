"""股票持有期评估。仅使用当前盘口和此前已完成的交易日，股龄以开仓日为零。"""
from __future__ import annotations

from .base import Decision


def short_exit(kind, age, minute, q, cost, peak, p):
    """返回当前应执行的出场原因。没有报价、T+1 和跌停封板由调用方处理。"""
    return _exit_rule(kind, age, minute, q, cost, peak, p)[0]


def _exit_rule(kind, age, minute, q, cost, peak, p):
    """第二项表示可以复选续持。止损和持有上限不参与复选。"""
    last = q.last
    if kind == "dragon":
        if last * 10000 <= cost * (10000 + p["stop_bp"]):
            return "打板止损", False
        base = max(1, int(p["max_hold_days"]))
        if age < base or (age == base and minute < 590):
            return "", False
        sealed = last == (q.prev * 11 + 50) // 100 * 10
        # 收在板上允许连续持有。开板后以涨幅和距日高的回落判断承接。
        continued = (last > cost and last >= q.opening and last * 100 >= q.prev * 105
                     and last * 100 >= q.high * 99)
        if sealed or (age < max(5, base) and continued):
            return "", False
        return "打板持有期复核，强度不足", age < max(5, base)

    target = cost * (10000 + p["target_bp"]) // 10000
    stop = cost * (10000 - p["stop_bp"]) // 10000
    if last <= stop or (kind == "break" and last < q.vwap * 985 // 1000):
        if kind == "tail":
            return f"跌破失效线 -{p['stop_bp']}bp", False
        return ("动量衰减/破失效线" if kind == "break" else "跌破失效线"), False

    firm = last > cost and last > q.prev and last >= q.opening and last * 100 >= q.high * 99
    if kind == "tail":
        days = max(1, int(p["max_hold_days"]))
        if age > days or (age == days and minute >= 895):
            return "隔夜持仓到期，纪律出清", False
        if firm:
            return "", False
        if last >= target:
            return f"达到隔夜溢价目标 +{p['target_bp']}bp", True
        if minute >= 585 and last > cost:
            return "次日冲高落袋（正收益）", True
        return ("隔夜持仓到期，强度不足", True) if minute >= 680 and age >= days else ("", False)

    if kind == "break":
        days, minute_due, label = 5, 680, "追涨"
        strong = firm and last > q.opening and last >= q.vwap
    elif kind == "gap":
        days, minute_due, label = 3, 680, "高开"
        strong = firm and q.opening >= q.prev and last >= q.vwap
    elif kind == "reverse":
        # 11:30 已休市，给下一帧和无买一的重试留出可交易时间。
        days, minute_due, label = 3, 685, "反核"
        strong = firm and last > q.opening and last * 100 >= q.prev * 102 and last >= q.vwap
    else:
        raise ValueError(kind)
    if age > days or (age == days and minute >= minute_due):
        return label + "持仓到期", False
    # 突破和反核保留原止盈，强势延持只接替原本的定点退出。
    if strong and (kind == "gap" or last < target):
        return "", False
    if last >= target:
        if kind == "break":
            return f"动量目标 +{p['target_bp']}bp 达成", True
        return ("高开目标达成" if kind == "gap" else "反弹目标达成"), True
    if kind == "gap" and peak >= target and last > cost and last * 100 <= peak * 99:
        return label + "冲高回落兑现", True
    if minute >= minute_due or (age > 1 and last <= q.prev):
        return label + "持仓到期，强度不足", True
    return "", False


def swing_exit(kind, age, minute, price, cost, closes, alternative=False):
    """只复核波段/底仓，原止损、止盈独立生效。尾盘用实时报价对比完整日线。"""
    if age < 5 or (minute < 870 and age <= (20 if kind == "low" else 30)):
        return ""
    if kind == "low":
        if age >= 20:
            return "低位持仓到期"
        if len(closes) < 5:
            return ""
        weak = price * 5 < sum(closes[-5:])
        if weak and price <= cost and (alternative or age >= 10):
            return "低位持有期复核，弱于五日均线"
    elif kind == "trend" and len(closes) >= 11:
        below = price * 10 < sum(closes[-10:])
        if below and (age >= 30 or closes[-1] < closes[-11]):
            return "趋势持有期复核，跌破十日均线"
    return ""


def short_decision(kind, ctx, pos, p):
    q = ctx.fresh(pos.code)
    if not q:
        return Decision("观望", pos.code, "无有效报价", "持仓跟踪", "等待报价恢复")
    if not pos.sellable(ctx.day):
        return Decision("观望", pos.code, "T+1 锁仓", "持仓跟踪", "买入当日不卖出")
    if q.at_limit_down:
        return Decision("观望", pos.code, "跌停封板无法成交", "持仓跟踪", "等待开板后重新评估")
    age = ctx.age()
    reason, review = _exit_rule(kind, age, ctx.m, q, pos.cost, pos.peak, p)
    detail = f"{pos.code} 已跨 {age} 个交易日 · 成本 {pos.cost/1000:.3f} · 现价 {q.last/1000:.3f}"
    if reason:
        return Decision("卖出", pos.code, reason, "持仓出场", f"{reason} · {detail}",
                        review_entry=review)
    review = {"dragon":"打板接力", "gap":"高开承接", "break":"突破延续",
              "tail":"隔夜溢价", "reverse":"反弹延续"}[kind]
    return Decision("观望", pos.code, review, "动态持有", f"{detail} · 跟踪{review}")


def prior_closes(ctx, code, count):
    """只取最近完整收盘，跳过当天快照，不跨过缺数拼接均线。"""
    values = []
    for bar in reversed(ctx.bars.get(code, ())):
        day = bar.get("day")
        if not day or day >= ctx.day:
            continue
        if (bar.get("partial") or not isinstance(bar.get("close"), (int, float))
                or not bar["close"] > 0):
            break
        if len(ctx.prior_days) > len(values) and day != ctx.prior_days[-1-len(values)]:
            break
        values.append(bar["close"])
        if len(values) == count:
            break
    return values[::-1]
