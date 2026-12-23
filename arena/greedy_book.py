"""主体单票模拟专用账本，和竞技场的资金、排名、复盘相互独立。"""
from __future__ import annotations

from dataclasses import asdict

from . import store
from .account import Account, charges, money
from .config import LOT

INITIAL = 1_000_000  # 分


def restore(db, *, initialize=True):
    """只在新库首次投入本金。已有流水必须从头复算通过，异常时不重置。"""
    raw = store.meta(db, "account")
    info = store.meta(db, "greedy")
    if initialize and raw is None and info is None and not db.execute("SELECT 1 FROM fills LIMIT 1").fetchone():
        account = Account(cash=INITIAL, base=INITIAL, peak=INITIAL)
        info = dict(initial=INITIAL, entry=None, pending="", last_sale=None, pulse=None)
        with db:
            store.save(db, account)
            store.put(db, "greedy", info)
    elif not raw or not info or info.get("initial") != INITIAL:
        raise ValueError("模拟本金或账户记录不完整")
    else:
        account = Account.restore(raw)
    cash = principal = INITIAL
    seq = closed = wins = fees = 0
    opened = None
    for row in db.execute("SELECT * FROM fills ORDER BY id"):
        seq += 1
        qty, price = row["qty"], row["price"]
        amount = money(price, qty)
        costs = charges(row["side"], amount)
        if (row["id"] != seq or price <= 0 or qty <= 0 or qty % LOT or amount != row["amount"]
                or costs != (row["fee"], row["stamp"], row["impact"])):
            raise ValueError("模拟成交记录或费用异常")
        fees += sum(costs)
        if opened is None:
            if row["side"] != "买入" or row["pnl"] is not None:
                raise ValueError("模拟开仓顺序异常")
            principal, opened = cash, row
            cash -= amount + sum(costs)
        else:
            if (row["side"] != "卖出" or row["code"] != opened["code"] or qty != opened["qty"]
                    or row["day"] <= opened["day"]):
                raise ValueError("模拟平仓顺序异常")
            cash += amount - sum(costs)
            if row["pnl"] != cash - principal:
                raise ValueError("模拟净损益不符")
            closed += 1
            wins += cash > principal
            principal, opened = cash, None
        if cash < 0 or cash != row["cash"]:
            raise ValueError("模拟成交后余额不符")
    if (not account.verify() or account.seq != seq or account.cash != cash
            or account.realized != principal - INITIAL or account.total_cost != fees
            or len(account.positions) != int(opened is not None)
            or bool(info["entry"]) != bool(opened) or (info["pending"] and not opened)):
        raise ValueError("模拟账户与成交明细不一致")
    if opened:
        p = account.positions.get(opened["code"])
        entry = info["entry"]
        if (not p or p.qty != opened["qty"] or p.buy_ts != opened["ts"]
                or p.buy_day != opened["day"] or p.cost != (principal-cash)*10//p.qty
                or entry["principal"] != principal or entry["pick"]["code"] != p.code
                or entry["source"]["id"] != entry["pick"]["agent_id"]):
            raise ValueError("模拟持仓或推荐来源不符")
    recent = [dict(r) for r in db.execute("SELECT * FROM fills ORDER BY id DESC LIMIT 20")]
    return account, info, recent, closed, wins


def commit(db, account, info, fill):
    """整笔交割与推荐来源同时提交。拒绝覆盖已存在的成交序号。"""
    with db:
        if fill:
            values = asdict(fill)
            db.execute("INSERT INTO fills (" + ",".join(values) + ") VALUES ("
                       + ",".join("?" for _ in values) + ")", tuple(values.values()))
        store.save(db, account)
        store.put(db, "greedy", info)
