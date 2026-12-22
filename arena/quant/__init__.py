"""量化策略引擎（标准库移植版）。

来源：WorkBuddy 金融技能 scripts/quant/ 下的 6 个信号引擎。
这里用 Python 标准库实现以下信号。
- zscore 截面标准化、动量/反转/低波/量比多因子
- 配对价差 Z-score 均值回归
- 历史波动率百分位
- 月份/周内日历效应
- 基本面 PE/PB/ROE 过滤（行情端无财务字段时降级为跳过）
- 分钟 VWAP/TWAP 偏离

账户制度适配：现货账户不能卖空，原引擎的做空信号统一降级为「观望/平仓」，
不做融资融券、不加杠杆。全仓单票只取排名第一的多头标的。
（这是账户能力边界，不是风格纪律；追涨停、追高等一律放行。）
"""
from . import factor_multi, pair_trading, volatility, seasonality, fundamental, minute_vwap

ENGINES = {
    "factor_multi": factor_multi,
    "pair_trading": pair_trading,
    "volatility": volatility,
    "seasonality": seasonality,
    "fundamental": fundamental,
    "minute_vwap": minute_vwap,
}


def run(engine: str, bars_by_code: dict[str, list[dict]], **kwargs) -> dict[str, float]:
    """统一入口：返回 {code: score}，score>0 看多，0 观望。

    universe 用于限定参与截面排名的标的（如配对交易的两条腿），
    未指定时使用全部有日线的标的。
    """
    mod = ENGINES.get(engine)
    if not mod:
        raise ValueError(f"unknown engine: {engine}")
    universe = kwargs.pop("universe", None)
    if universe:
        bars_by_code = {c: b for c, b in bars_by_code.items() if c in universe}
    # 各引擎参数不同（只有 minute_vwap 用 quotes），按签名过滤，避免 TypeError
    import inspect
    accepted = inspect.signature(mod.signal).parameters
    return mod.signal(bars_by_code, **{k: v for k, v in kwargs.items() if k in accepted})
