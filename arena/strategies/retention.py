"""卖出前复核同一帧的真实开仓选择。只读推演，不备案、不撮合。"""
from __future__ import annotations

from copy import copy
from dataclasses import replace

from .base import Context, Decision, Strategy
from .low_dig import LowDig


def reselected(strategy: Strategy, ctx: Context, orders: list[Decision], limit: int) -> dict[str, str]:
    """把普通出场的持仓放回原候选池，按策略顺位竞争可用名额。

    复核选股时无需另备一份现金。原有数量、底仓成本、股龄不动。
    止损、硬到期、计划内做 T 等指令不参与复选，也不能被此处取消。
    """
    pending = {d.code: d for d in orders if d.action == "卖出" and d.review_entry}
    if not pending:
        return {}
    held = ctx.account.positions
    free = {code: q for code, q in ctx.quotes.items()
            if (code in pending or code not in held) and q.ask > 0 and q.valid(ctx.now)}
    if not pending.keys() & free.keys():
        return {}
    # 保留完整日线截面、持仓以外的竞争者和原策略参数。多因子仍只取第一。
    # 同帧还有必须退出且有买一的仓位时，一并计算腾出的名额。它们本身不参加复选。
    exits = {d.code for d in orders if d.action == "卖出" and
             (quote := ctx.fresh(d.code)) is not None and quote.bid > 0}
    remaining = {c: p for c, p in held.items() if c not in pending and c not in exits}
    probe = replace(ctx, quotes=free, entry_only=True, view="",
                    account=replace(ctx.account, positions=remaining))
    # 低位挖掘会记住上一轮的备选，不用推演结果覆盖它。量化复用当日截面。
    picker = copy(strategy) if isinstance(strategy, LowDig) else strategy
    retained = {}
    for rank in range(1, limit - len(remaining) + 1):
        if not free or not pending:
            break
        pick = picker.decide(probe)
        if pick.action != "买入" or pick.code not in free:
            break
        del free[pick.code]
        sell = pending.pop(pick.code, None)
        if sell:
            retained[pick.code] = f"{sell.reason}，开仓复选第{rank}顺位，保留原仓"
    return retained
