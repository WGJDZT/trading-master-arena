"""策略插件注册中心。每个个体持有一个独立策略实例。"""
from .base import Strategy, Decision, Context
from .tail_overnight import TailOvernight
from .low_dig import LowDig
from .dragon_board import DragonBoard, FullBoard
from .trend_t import TrendT
from .momentum_break import MomentumBreak
from .limit_down_bounce import LimitDownBounce
from .gap_momentum import GapMomentum
from .quant import QuantStrategy
from .etf_hft import EtfHft
from .rules import describe, param_label, RULES

REGISTRY = {
    "tail_overnight": TailOvernight,
    "low_dig": LowDig,
    "dragon_board": DragonBoard,
    "full_board": FullBoard,
    "trend_t": TrendT,
    "momentum_break": MomentumBreak,
    "limit_down_bounce": LimitDownBounce,
    "gap_momentum": GapMomentum,
    "quant": QuantStrategy,
    "etf_hft": EtfHft,
}


def make(strategy: str, params: dict | None = None) -> Strategy:
    cls = REGISTRY.get(strategy)
    if not cls:
        raise ValueError(f"unknown strategy: {strategy}")
    return cls(params or {})


__all__ = ["Strategy", "Decision", "Context", "make", "REGISTRY",
           "describe", "param_label", "RULES"]
