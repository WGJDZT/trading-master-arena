"""贪心单仓只跟随推荐策略的首次卖出意图，不执行撮合。"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from threading import local

from . import clock, databank
from .account import Account
from .strategies import Context, REGISTRY, make
from .strategies.quant_holding import WINDOWS


_quant = local()


def _strategy(source, pos, day):
    kind = source["strategy"]
    params = deepcopy(source.get("params") or {})
    if kind != "quant":
        return make(kind, params)
    # 量化实例只供本线程、本笔持仓复用。原引擎在日线变化时自行重算截面。
    key = (day, source.get("id"), pos.code, pos.buy_ts, params)
    if getattr(_quant, "key", None) != key:
        _quant.strategy = make(kind, params)
        _quant.key = key
    return _quant.strategy


def exit_signal(source: dict, account: Account, now: datetime, frame: dict,
                prior_days: tuple[str, ...]) -> str:
    """按建仓时的策略参数和贪心账户自身的成本、峰值与股龄复核卖点。"""
    kind = source.get("strategy")
    minute = clock.minute(now)
    if (kind not in REGISTRY or kind == "etf_hft" or len(account.positions) != 1
            or not clock.session(minute)):
        return ""
    day = now.date().isoformat()
    pos = next(iter(account.positions.values()))
    q = frame.get(pos.code)
    if (not pos.sellable(day) or not q or q.code != pos.code
            or q.kind != "stock" or not q.valid(now)):
        return ""

    strategy = _strategy(source, pos, day)
    quotes = {pos.code: q}
    if kind == "low_dig":
        # 仅借用推荐者上一轮的备选代码，是否仍能换股由独立实例复验。
        other = source.get("low_other")
        alt = frame.get(other) if other else None
        if alt and alt.code == other and alt.kind == "stock":
            strategy._other = other
            quotes[other] = alt

    ctx = Context(now=now, day=day, m=minute, quotes=quotes, account=deepcopy(account),
                  bars={}, params=strategy.params, performance={}, view=pos.code,
                  prior_days=prior_days)
    window = WINDOWS.get(strategy.params.get("engine")) if kind == "quant" else None
    if ((window and ctx.age() >= window[0])
            or (kind in ("low_dig", "trend_t") and ctx.age() >= 5)):
        ctx.bars = databank.history_all(260)

    decision = strategy.decide(ctx)
    if decision.action == "卖出" and decision.code == pos.code:
        if kind == "quant":
            # 卖点由调用方锁定，不再保留本笔持仓引用的全市场日线快照。
            _quant.__dict__.clear()
        return decision.reason
    return ""
