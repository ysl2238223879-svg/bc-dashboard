"""Daily isolated-margin simulation for Quant V12."""

from dataclasses import dataclass
from math import nextafter

import numpy as np
import pandas as pd

INITIAL_EQUITY = 1000.
MAX_MARGIN = .10
MAX_LEVERAGE = 10
MAX_GROSS = 1.
MAX_PLANNED_LOSS = .01


@dataclass(frozen=True)
class Costs:
    name: str
    fee: float
    slippage: float
    daily_funding_charge: float


COSTS = (
    Costs("base", .0005, .0002, .0003),
    Costs("stress", .001, .0004, .0006),
)


@dataclass(frozen=True)
class Candidate:
    signal: str
    stop_atr: float
    reward_risk: float
    leverage: int


@dataclass(frozen=True)
class Market:
    dates: pd.DatetimeIndex
    ohlc: np.ndarray
    atr_fraction: np.ndarray
    signals: dict


@dataclass(frozen=True)
class Trade:
    entry: float
    stop: float
    quantity: float
    margin: float
    leverage: int
    planned_loss: float
    max_gross_ratio: float


def net_per_unit(entry, exit_price, side, costs):
    fill = exit_price * (1 - side * costs.slippage)
    return (side * (fill - entry) - costs.fee * (entry + fill)
            - costs.daily_funding_charge * entry)


def size_trade(equity, open_price, side, stop_fraction, leverage, costs, reward_risk=2.):
    if not (equity > 0 and open_price > 0 and side in (-1, 1)
            and .01 <= stop_fraction <= .06 and 1 <= leverage <= MAX_LEVERAGE):
        raise ValueError("invalid isolated trade parameters")
    entry = open_price * (1 + side * costs.slippage)
    stop = open_price * (1 - side * stop_fraction)
    loss = -net_per_unit(entry, stop, side, costs)
    # Keep a 1%-of-entry-notional buffer within isolated margin in the model.
    if loss >= entry * (1 / leverage - .01):
        raise ValueError("stop and modeled costs exceed isolated margin buffer")
    # Account for the loss in the equity denominator and adverse mark in notional.
    target = open_price * (1 + side * stop_fraction * reward_risk)
    gross_mark = max(entry, open_price, stop, target)
    quantity = nextafter(min(
        equity * MAX_PLANNED_LOSS / loss,
        equity * MAX_MARGIN / (entry / leverage + MAX_MARGIN * loss),
        equity * MAX_GROSS / (gross_mark + MAX_GROSS * loss),
    ), 0.)
    return Trade(entry, stop, quantity, quantity * entry / leverage, leverage,
                 quantity * loss, quantity * gross_mark / (equity - quantity * loss))


def metrics(curve):
    equity = np.asarray(curve)
    returns = equity[1:] / equity[:-1] - 1
    std = returns.std(ddof=1) if len(returns) > 1 else 0.
    return {
        "return_pct": float((equity[-1] / equity[0] - 1) * 100),
        "cagr_pct": float(((equity[-1] / equity[0]) ** (365 / len(returns)) - 1) * 100),
        "max_drawdown_pct": float((1 - equity / np.maximum.accumulate(equity)).max() * 100),
        "sharpe": float(returns.mean() / std * np.sqrt(365)) if std > 0 else None,
        "final_equity": float(equity[-1]),
    }


def replay(market, candidate, window, costs, trade_log=None):
    """Enter at the next open, then stop, take profit, or exit at the daily close."""
    curve = [INITIAL_EQUITY]
    peak = INITIAL_EQUITY
    intraday_drawdown = 0.
    trades = stops = targets = 0
    gross_pnl = modeled_cost = 0.
    max_margin = max_gross = max_risk = worst_loss = 0.
    bars = market.ohlc[window]
    for day, (op, hi, lo, close), atr, side in zip(
            market.dates[window], bars, market.atr_fraction[window],
            market.signals[candidate.signal][window]):
        equity = curve[-1]
        if side == 0:
            curve.append(equity)
            continue
        distance = min(.06, max(.01, atr * candidate.stop_atr))
        trade = size_trade(equity, op, side, distance, candidate.leverage, costs,
                           candidate.reward_risk)
        target = op * (1 + side * distance * candidate.reward_risk)
        adverse, favorable = (lo, hi) if side == 1 else (hi, lo)
        stopped = side * (adverse - trade.stop) <= 0
        reached_target = side * (favorable - target) >= 0
        exit_price = trade.stop if stopped else (target if reached_target else close)

        pnl = trade.quantity * net_per_unit(trade.entry, exit_price, side, costs)
        gross = trade.quantity * side * (exit_price - op)
        gross_pnl += gross
        modeled_cost += gross - pnl
        if trade_log is not None:
            trade_log.append({
                "date": day.date().isoformat(), "side": int(side), "gross_pnl_usdt": float(gross),
                "modeled_cost_usdt": float(gross - pnl), "net_pnl_usdt": float(pnl),
                "exit": "stop" if stopped else ("target" if reached_target else "close"),
            })
        net_equity = equity + pnl
        worst_mark = trade.stop if stopped else adverse
        best_mark = target if reached_target else favorable
        lower = equity + trade.quantity * net_per_unit(trade.entry, worst_mark, side, costs)
        upper = equity + trade.quantity * net_per_unit(trade.entry, best_mark, side, costs)
        # Use the least favorable admissible order of the day's two extremes.
        peak = max(peak, upper, net_equity)
        intraday_drawdown = max(intraday_drawdown, 1 - min(lower, net_equity) / peak)

        trades += 1
        stops += int(stopped)
        targets += int(not stopped and reached_target)
        max_margin = max(max_margin, trade.margin / (equity - trade.planned_loss))
        max_gross = max(max_gross, trade.max_gross_ratio)
        max_risk = max(max_risk, trade.planned_loss / equity)
        worst_loss = max(worst_loss, -pnl / equity)
        curve.append(net_equity)

    epsilon = 1e-10
    if (max_margin > MAX_MARGIN + epsilon or max_gross > MAX_GROSS + epsilon
            or max_risk > MAX_PLANNED_LOSS + epsilon or worst_loss > MAX_PLANNED_LOSS + epsilon):
        raise RuntimeError("simulated position risk constraint violated")
    return {
        **metrics(curve), "days": len(bars), "trades": trades, "stops": stops,
        "targets": targets, "gross_pnl_usdt": float(gross_pnl),
        "modeled_cost_usdt": float(modeled_cost), "max_margin_pct": max_margin * 100,
        "max_gross_pct": max_gross * 100, "max_planned_loss_pct": max_risk * 100,
        "worst_loss_pct": worst_loss * 100,
        "intraday_drawdown_upper_pct": intraday_drawdown * 100,
    }
