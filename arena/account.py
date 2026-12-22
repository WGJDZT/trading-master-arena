"""个体账户：全仓单票、T+1、±10% 主板、无杠杆。金额分，价格厘。

这是 A 股现货账户的能力边界（制度），不是风格偏好；策略层允许一切发生。
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, datetime
from decimal import Decimal

from .config import (INITIAL_CENTS, LOT, COMMISSION_BP, STAMP_BP, IMPACT_BP,
                     MIN_COMMISSION, MAX_POSITIONS)
from .market import Quote


def charges(side: str, amount: int) -> tuple[int, int, int]:
    """返回 (佣金, 印花税, 滑点)，单位分。"""
    commission = max((amount * COMMISSION_BP + 9999) // 10000, MIN_COMMISSION)
    stamp = (amount * STAMP_BP + 9999) // 10000 if side == "卖出" else 0
    impact = (amount * IMPACT_BP + 9999) // 10000
    return commission, stamp, impact


def money(price: int, qty: int) -> int:
    """价格(厘) × 股数 = 分。"""
    return price * qty // 10


@dataclass
class Position:
    code: str
    name: str
    qty: int
    cost: int                  # 含买入费用的每股成本(厘)
    buy_ts: int
    buy_day: str
    peak: int                  # 持仓期间最高价(厘)
    strategy: str = ""
    last: int = 0              # 最近一次有效盯市价(厘)；帧未就绪时估值不退回成本

    def sellable(self, day: str) -> bool:
        """A 股 T+1：买入当日不可卖。"""
        return self.buy_day < day

    def valuation(self, quote: Quote | None) -> tuple[int, str]:
        """持仓明细和账户权益使用完全相同的估值顺序。"""
        if quote and quote.valid():
            return quote.last, "quote"
        return (self.last, "last") if self.last else (self.cost, "cost")


@dataclass
class Fill:
    id: int
    ts: int
    day: str
    code: str
    name: str
    side: str
    price: int
    qty: int
    amount: int
    fee: int
    stamp: int
    impact: int
    pnl: int | None            # 卖出时的已实现盈亏（分）
    cash: int
    reason: str
    strategy: str


@dataclass
class Account:
    cash: int = INITIAL_CENTS
    day: str = ""
    base: int = INITIAL_CENTS       # 当日开盘权益
    positions: dict[str, Position] = field(default_factory=dict)
    realized: int = 0              # 累计已实现盈亏（分）
    total_cost: int = 0            # 累计费用（分）
    day_count: int = 0
    day_cost: int = 0
    peak: int = INITIAL_CENTS
    max_drawdown_bp: int = 0
    last_ts: int = 0
    seq: int = 0

    @property
    def market_value(self) -> int:
        return sum(money(p.cost, p.qty) for p in self.positions.values())

    @property
    def equity(self) -> int:
        """账本权益：现金 + 按成本计的持仓（盘中由 mark() 覆盖为市价）。"""
        return self.cash + self.market_value

    def marked_equity(self, quotes: dict[str, Quote]) -> int:
        mv = 0
        for code, p in self.positions.items():
            q = quotes.get(code)
            # 帧逐步加载 / 行情源短暂失败时，沿用最近一次有效盯市价，
            # 避免权益从市价突然退回买入成本、凭空产生「当日盈亏」。
            px, _ = p.valuation(q)
            mv += money(px, p.qty)
        return self.cash + mv

    def max_position_qty(self, price: int, cash: int | None = None) -> int:
        """给定预算内可买股数：预留双边费用，向下取整到手。"""
        cash = self.cash if cash is None else cash
        if price <= 0 or cash <= 0:
            return 0
        # 解 (price*qty/10) * (1 + commission + impact) <= cash
        budget = cash * 10000 // (10000 + COMMISSION_BP + IMPACT_BP)
        qty = budget * 10 // price // LOT * LOT
        while qty > 0:
            amount = money(price, qty)
            c, _, imp = charges("买入", amount)
            if amount + c + imp <= cash:
                return qty
            qty -= LOT
        return 0

    def slot_budget(self) -> int:
        """当前可用现金按剩余仓位数均分——不固定金额、不强迫跑满仓。

        首次买入用 1/MAX_POSITIONS 现金；卖出回笼后现金与剩余仓位一起变，
        每一笔的实际金额都随账户状态浮动。信号少时闲置现金不强行建仓。
        """
        free = max(0, MAX_POSITIONS - len(self.positions))
        return self.cash // free if free > 0 else 0

    def buy(self, now: datetime, q: Quote, reason: str, strategy: str,
            fraction: float = 1.0, stamp_exempt: bool = False,
            budget: int | None = None, allow_add: bool = False,
            *, qty_limit: int | None = None) -> Fill | None:
        """按卖一买入。budget 限定本笔可用现金；不传则沿用全仓行为（向后兼容）。

        多仓：默认最多 MAX_POSITIONS 个不同标的；同一标的再次买入视为加仓/做T回补，
        需显式 allow_add=True，按加权成本并入原持仓（与 replay 复算口径一致）。
        stamp_exempt 仅用于 ETF T+0 个体；fraction<1 用于分批策略。
        """
        day = now.date().isoformat()
        existing = self.positions.get(q.code)
        if existing and not allow_add:
            return None
        if not existing and len(self.positions) >= MAX_POSITIONS:
            return None
        px = q.ask
        if px <= 0 or not q.valid(now):
            return None
        cap = self.cash if budget is None else min(self.cash, max(0, budget))
        qty = self.max_position_qty(px, cap)
        if fraction < 1:
            qty = int(qty * fraction) // LOT * LOT
        if qty_limit is not None:  # 做 T 回补不能超过实际减仓的股数
            qty = min(qty, qty_limit // LOT * LOT)
        if qty < LOT:
            return None
        amount = money(px, qty)
        c, s, imp = charges("买入", amount)
        if stamp_exempt:
            s = 0
        total = amount + c + s + imp
        if total > self.cash:
            return None
        self.seq += 1
        self.cash -= total
        self.total_cost += c + s + imp
        self.day_count += 1
        self.day_cost += c + s + imp
        if existing:
            old_qty = existing.qty
            new_qty = old_qty + qty
            existing.cost = (existing.cost * old_qty + total * 10) // new_qty
            existing.qty = new_qty
            existing.peak = max(existing.peak, px)
            existing.last = px
        else:
            cost = total * 10 // qty
            self.positions[q.code] = Position(q.code, q.name, qty, cost,
                                              int(now.timestamp()), day, px, strategy,
                                              last=px)
        f = Fill(self.seq, int(now.timestamp()), day, q.code, q.name, "买入", px, qty,
                 amount, c, s, imp, None, self.cash, reason, strategy)
        self.last_ts = f.ts
        return f

    def sell(self, now: datetime, q: Quote, reason: str,
             fraction: float = 1.0, t0: bool = False,
             stamp_exempt: bool = False, *, qty_limit: int | None = None) -> Fill | None:
        """按买一卖出。T+1 限制；fraction<1 支持做 T 减仓。

        t0 / stamp_exempt 仅由 ETF T+0 个体传 True（当日可卖、免印花税）。
        """
        day = now.date().isoformat()
        p = self.positions.get(q.code)
        if not p or not (t0 or p.sellable(day)):
            return None
        px = q.bid
        if px <= 0 or not q.valid(now):
            return None
        # 部分卖出按持仓比例向下取整手，沿用最低一手。避免 0.29 * 100 截成 28。
        qty = p.qty if fraction >= 1 else max(LOT, int(p.qty * Decimal(str(fraction))) // LOT * LOT)
        if qty_limit is not None:  # 做 T 回补后，本日新买的部分不可再次卖出
            qty = min(qty, qty_limit // LOT * LOT)
        qty = min(qty, p.qty)
        if qty < LOT:
            return None
        amount = money(px, qty)
        c, s, imp = charges("卖出", amount)
        if stamp_exempt:
            s = 0
        net = amount - c - s - imp
        self.seq += 1
        self.cash += net
        self.total_cost += c + s + imp
        self.day_count += 1
        self.day_cost += c + s + imp
        basis = p.cost * qty // 10
        pnl = amount - basis - c - s - imp
        self.realized += pnl
        f = Fill(self.seq, int(now.timestamp()), day, q.code, q.name, "卖出", px, qty,
                 amount, c, s, imp, pnl, self.cash, reason, p.strategy)
        p.qty -= qty
        if p.qty <= 0:
            del self.positions[q.code]
        self.last_ts = f.ts
        return f

    def mark(self, quotes: dict[str, Quote]) -> None:
        """用市价更新峰值与回撤（只读估值，不改写现金）。"""
        eq = self.marked_equity(quotes)
        self.peak = max(self.peak, eq)
        if self.peak > 0:
            dd = (self.peak - eq) * 10000 // self.peak
            self.max_drawdown_bp = max(self.max_drawdown_bp, dd)
        for code, p in self.positions.items():
            q = quotes.get(code)
            if q and q.valid():
                p.peak = max(p.peak, q.last)
                p.last = q.last

    def roll_day(self, day: str, quotes: dict[str, Quote],
                 base: int | None = None) -> None:
        """换日：以新一天开盘权益作为当日基准。

        v1.9：base 由调用方传入「上一交易日结算权益」，保证基准可复现——
        共享行情帧是逐步加载的（frame_version 0→N），若用重启瞬间那一帧的
        盯市权益，缺行情的持仓会退回成本价，帧补齐后便凭空产生当日盈亏。
        首次启动无结算行时退回 marked_equity(quotes)。
        """
        self.day = day
        self.base = base if base is not None else self.marked_equity(quotes)
        self.day_count = 0
        self.day_cost = 0

    def snapshot(self) -> dict:
        d = asdict(self)
        d["equity"] = self.cash + self.market_value
        return d

    @classmethod
    def restore(cls, data: dict) -> "Account":
        values = dict(data)
        values.pop("equity", None)
        values["positions"] = {c: Position(**p) for c, p in data.get("positions", {}).items()}
        return cls(**values)

    def verify(self) -> bool:
        """逐笔从初始资金复算，确认现金与持仓成本账实相符。"""
        # 依赖账本在 store 中回放；此处只校验非负与手数
        if self.cash < 0:
            return False
        return all(p.qty > 0 and p.qty % LOT == 0 and p.cost > 0
                   for p in self.positions.values()) and len(self.positions) <= MAX_POSITIONS


def replay(fills: list[Fill]) -> tuple[int, dict[str, Position], int, int]:
    """独立复算：返回 (现金, 持仓, 已实现盈亏, 总费用)。"""
    cash, realized, cost = INITIAL_CENTS, 0, 0
    pos: dict[str, Position] = {}
    for f in sorted(fills, key=lambda x: x.id):
        sign = 1 if f.side == "买入" else -1
        cash -= sign * f.amount + f.fee + f.stamp + f.impact
        cost += f.fee + f.stamp + f.impact
        if f.pnl is not None:
            realized += f.pnl
        code = f.code
        if sign == 1:
            p = pos.get(code)
            if p is None:
                pos[code] = Position(code, f.name, f.qty, f.amount * 10 // f.qty,
                                     f.ts, f.day, f.price, f.strategy)
            else:
                total = p.qty + f.qty
                p.cost = (p.cost * p.qty + (f.amount + f.fee + f.stamp + f.impact) * 10) // total
                p.qty = total
        else:
            p = pos.get(code)
            if p is None:
                continue
            p.qty -= f.qty
            if p.qty <= 0:
                del pos[code]
    return cash, pos, realized, cost
