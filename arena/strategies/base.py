"""策略插件接口。

上下文由个体运行器构造；策略只返回意图（Decision），不直接碰账本。
模拟仓允许一切发生：不设「不追涨停 / 日线相对低位」等风格纪律，
每个个体只验证自己的策略。账户层面遵循 A 股 T+1、最多 MAX_POSITIONS 仓、
只做多、不加杠杆，标的限定 ±10% 主板；每仓金额动态分配，不强迫跑满。
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import datetime

from ..market import Quote
from ..account import Account


@dataclass
class Context:
    now: datetime
    day: str
    m: int
    quotes: dict[str, Quote]
    account: Account
    bars: dict[str, list[dict]]          # code -> 日线（升序）
    params: dict
    performance: dict                    # 胜率/盈亏/回撤，用于自优化
    seq: int = 0
    view: str = ""                       # 出场轮：聚焦的持仓代码
    entry_only: bool = False             # 入场轮：忽略现有持仓，只选新标的

    prior_days: tuple[str, ...] = ()       # 已记录的交易日，升序，仅在换日时刷新

    def age(self) -> int:
        """已跨过的交易日；买入为 0，次交易日为 1。节假日不制造股龄。"""
        pos = self.position()
        if pos is None or not pos.buy_day or pos.buy_day >= self.day:
            return 0
        # 旧账本如缺少买入日结，仅补已由成交确认的开仓日，不推断未知日期。
        start = bisect_left(self.prior_days, pos.buy_day)
        end = bisect_left(self.prior_days, self.day)
        return end - start + int(start == end or self.prior_days[start] != pos.buy_day)

    def fresh(self, code: str) -> Quote | None:
        q = self.quotes.get(code)
        return q if q and q.valid(self.now) else None

    def position(self):
        """策略统一取"当前要评估的持仓"。

        出场轮 view=具体代码 → 逐仓处理；入场轮已剔除持仓行情且 entry_only → 返回 None；
        直接单仓调用（旧测试/巡检）→ 退化为取第一个，行为不变。
        """
        if self.entry_only or not self.account.positions:
            return None
        if self.view and self.view in self.account.positions:
            return self.account.positions[self.view]
        return next(iter(self.account.positions.values()), None)

    def held(self) -> list:
        """当前持仓列表（多仓逐仓评估用，顺序稳定）。"""
        return list(self.account.positions.values())


@dataclass
class Decision:
    action: str = "观望"                  # 买入 / 卖出 / 观望
    code: str = ""
    reason: str = ""
    theme: str = ""                       # 心跳主题
    thought: str = ""                     # 心跳思考
    detail: str = ""                      # 心跳附加
    code_tag: str = ""                    # 逐仓评估时的持仓标记（心跳展示用）
    strength: int = field(default=50, kw_only=True)  # 通过准入后的信号强度
    rank: int = field(default=1, kw_only=True)       # 该轮有卖一的候选顺位
    review_entry: bool = field(default=False, kw_only=True)  # 普通出场先用本帧原策略复选


class Strategy:
    name = "base"
    version = "1.0"

    def __init__(self, params: dict | None = None):
        self.params = dict(params or {})

    # ---- 自优化接口：复盘后可调整自己的参数 ----
    def default_params(self) -> dict:
        return {}

    def tune(self, performance: dict) -> tuple[dict, str]:
        """返回 (新参数, 调整说明)。默认不动。"""
        return dict(self.params), ""

    def reset(self) -> None:
        self.params = {**self.default_params(), **self.params}

    # ---- 决策接口 ----
    def decide(self, ctx: Context) -> Decision:
        raise NotImplementedError

    def heartbeat(self, ctx: Context, decision: Decision) -> str:
        return decision.thought or decision.reason or "等待信号"
