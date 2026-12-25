"""按一轮贪心模拟的真实持仓区间读取本机归档分时。"""
from datetime import date

from . import clock, config, greedy_history, minute_archive
from .account import money


def read(buy_id: int) -> dict:
    """只返回已归档的完整持仓分钟。浮盈含买入费用，不预扣卖出费用。"""
    path = config.DATA / "greedy.sqlite3"
    if type(buy_id) is not int or buy_id < 1 or not path.is_file():
        raise KeyError(buy_id)
    _, _, fills = greedy_history._book(path)
    # 账本已核验 id 从 1 连续递增、全买全卖交替，同一代码再次买入也不会串轮。
    if buy_id > len(fills) or fills[buy_id - 1]["side"] != "买入":
        raise KeyError(buy_id)
    buy = fills[buy_id - 1]
    sell = fills[buy_id] if buy_id < len(fills) else None
    code = buy["code"]
    invested = buy["amount"] + buy["fee"] + buy["stamp"] + buy["impact"]
    sell_ts = sell["ts"] if sell else None
    if sell:
        last_day, end = sell["day"], sell_ts
    else:
        now = clock.clock()
        last_day, end = now.date().isoformat(), int(now.timestamp())
    # 分钟记录没有可靠的秒级先后，排除成交所在分钟和仍在形成的当前分钟。
    first = (buy["ts"] // 60 + 1) * 60
    end = end // 60 * 60
    points = []
    for day in minute_archive.available_days(code):
        if not buy["day"] <= day <= last_day:
            continue
        midnight, _ = clock.day_bounds(date.fromisoformat(day))
        for minute, price in minute_archive.load(code, day)["points"]:
            ts = midnight + minute * 60
            if first <= ts < end:
                points.append([ts, money(price, buy["qty"]) - invested])
    return dict(id=buy_id, code=code, buy_ts=buy["ts"], sell_ts=sell_ts, points=points)
