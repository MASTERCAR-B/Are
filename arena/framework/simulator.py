"""Vendored trade simulator for arena replays.

Pinned snapshot of ``src/backtest/simulator.py``. Pin date: 2026-05-06.

Resolves a setup against future candles using conservative bar ordering
(stop-and-target both touched in the same bar => stop wins). Applies the
arena-global round-trip cost (``arena.framework.fees.round_trip_cost_pct``)
as an R-multiple haircut on every trade so net PnL reflects fees.

NOTE (2026-05-06 forensic finding from
``astlin-investigation/WHY_THE_STRAT_IS_BLEEDING.md``):
the cost model is the dominant bleeder on the HOB lane (~27,000R fee bill
on a strategy that's gross +4,843R). When the cost model or simulator
exit ordering changes, edit the source file under src/backtest/ AND
repin this file in lock-step.

Repin step: copy ``simulate_trade`` plus the four helpers
(``_simulate_long``, ``_simulate_short``, ``_outcome_from_r``,
``_stop_exit_reason``, ``_trade_result``, ``_cost_r``,
``_fee_breakeven_stop``, ``_fee_breakeven_offset``) from the source file.
Imports must point at ``arena.models`` and ``arena.framework.fees``.
"""

from __future__ import annotations

from collections.abc import Sequence

from arena.framework.fees import round_trip_cost_pct
from arena.models import Candle, Setup, TradeResult


# --- Arena-global cost model (fees + slippage) -----------------------------
# Applied as a round-trip haircut to every simulated trade's r_multiple.
# Default: 0.04% commission/side + 0.01% slippage/side = 0.10% round-trip.
# The R haircut depends on risk-per-trade (tight-stop trades pay more R for same %).
# Override via env var:
#   EVALSAUTO_RT_COST_PCT=0.0  to disable (legacy fee-less mode for reproduction).
#   EVALSAUTO_RT_COST_PCT=0.10 to use 0.10% round-trip (current default).


def _cost_r(entry_price: float, risk: float) -> float:
    """Return R-multiple cost to subtract from gross r_multiple."""
    if risk <= 0 or entry_price <= 0:
        return 0.0
    cost_frac = round_trip_cost_pct() / 100.0
    return entry_price * cost_frac / risk


def _fee_breakeven_stop(entry_price: float, side: str) -> float:
    offset = _fee_breakeven_offset(entry_price)
    if side == "LONG":
        return entry_price + offset
    return entry_price - offset


def _fee_breakeven_offset(entry_price: float) -> float:
    return abs(entry_price) * (round_trip_cost_pct() / 100.0)


def simulate_trade(
    setup: Setup,
    future_candles: Sequence[Candle],
    *,
    breakeven_trigger_r: float | None = None,
    trail_step_r: float | None = None,
) -> TradeResult:
    """Resolve a setup against future candles using conservative bar ordering.

    Optional trailing-stop parameters:
        breakeven_trigger_r: When MFE reaches this multiple of risk, move SL
            to fee-aware breakeven.
        trail_step_r: After breakeven is active, each additional
            ``trail_step_r`` of MFE ratchets the SL up (long) or down (short)
            by ``trail_step_r * risk``.
    """

    if not future_candles:
        raise ValueError("simulate_trade requires future candles.")

    is_short = setup.stop_loss > setup.entry_price

    if is_short:
        risk = setup.stop_loss - setup.entry_price
        if risk <= 0:
            return _trade_result(setup, future_candles[0], "LOSS", setup.entry_price, -1.0)
        return _simulate_short(
            setup, future_candles, risk, breakeven_trigger_r, trail_step_r,
        )

    risk = setup.entry_price - setup.stop_loss
    if risk <= 0:
        return _trade_result(setup, future_candles[0], "LOSS", setup.entry_price, -1.0)

    return _simulate_long(
        setup, future_candles, risk, breakeven_trigger_r, trail_step_r,
    )


# ── Long ────────────────────────────────────────────────────────────────

def _simulate_long(
    setup: Setup,
    future_candles: Sequence[Candle],
    risk: float,
    breakeven_trigger_r: float | None,
    trail_step_r: float | None,
) -> TradeResult:
    """Simulate a long trade with optional breakeven / trailing stop."""

    active_sl = setup.stop_loss
    trailing_active = False
    mfe = 0.0
    mae = 0.0

    for candle in future_candles:
        candle_mfe = candle.high - setup.entry_price
        if candle_mfe > mfe:
            mfe = candle_mfe
        candle_mae = setup.entry_price - candle.low
        if candle_mae > mae:
            mae = candle_mae

        if breakeven_trigger_r is not None:
            be_trigger_distance = breakeven_trigger_r * risk
            be_threshold = max(be_trigger_distance, _fee_breakeven_offset(setup.entry_price))
            if mfe >= be_threshold:
                new_sl = _fee_breakeven_stop(setup.entry_price, "LONG")

                if trail_step_r is not None and trail_step_r > 0:
                    excess = mfe - be_trigger_distance
                    steps = int(excess / (trail_step_r * risk))
                    stepped_sl = setup.entry_price + steps * trail_step_r * risk
                    new_sl = max(new_sl, stepped_sl)

                if new_sl > active_sl:
                    active_sl = new_sl
                    trailing_active = True

        stop_hit = candle.low <= active_sl
        target_hit = candle.high >= setup.take_profit

        if stop_hit and target_hit:
            exit_price = active_sl
            r_mult = round((exit_price - setup.entry_price) / risk, 4)
            outcome = _outcome_from_r(r_mult)
            return _trade_result(
                setup, candle, outcome, exit_price, r_mult,
                trailing_stop_active=trailing_active,
                exit_reason=_stop_exit_reason(trailing_active, active_sl, setup.stop_loss),
                mfe=mfe,
                mae=mae,
            )
        if stop_hit:
            exit_price = active_sl
            r_mult = round((exit_price - setup.entry_price) / risk, 4)
            outcome = _outcome_from_r(r_mult)
            return _trade_result(
                setup, candle, outcome, exit_price, r_mult,
                trailing_stop_active=trailing_active,
                exit_reason=_stop_exit_reason(trailing_active, active_sl, setup.stop_loss),
                mfe=mfe,
                mae=mae,
            )
        if target_hit:
            return _trade_result(
                setup, candle, "WIN", setup.take_profit, setup.risk_reward,
                trailing_stop_active=trailing_active,
                exit_reason="TAKE_PROFIT",
                mfe=mfe,
                mae=mae,
            )

    last = future_candles[-1]
    timeout_r = round((last.close - setup.entry_price) / risk, 4)
    return _trade_result(
        setup, last, "TIMEOUT", last.close, timeout_r,
        trailing_stop_active=trailing_active,
        exit_reason="TIMEOUT",
        mfe=mfe,
        mae=mae,
    )


# ── Short ───────────────────────────────────────────────────────────────

def _simulate_short(
    setup: Setup,
    future_candles: Sequence[Candle],
    risk: float,
    breakeven_trigger_r: float | None,
    trail_step_r: float | None,
) -> TradeResult:
    """Simulate a short trade with optional breakeven / trailing stop."""

    active_sl = setup.stop_loss
    trailing_active = False
    mfe = 0.0
    mae = 0.0

    for candle in future_candles:
        candle_mfe = setup.entry_price - candle.low
        if candle_mfe > mfe:
            mfe = candle_mfe
        candle_mae = candle.high - setup.entry_price
        if candle_mae > mae:
            mae = candle_mae

        if breakeven_trigger_r is not None:
            be_trigger_distance = breakeven_trigger_r * risk
            be_threshold = max(be_trigger_distance, _fee_breakeven_offset(setup.entry_price))
            if mfe >= be_threshold:
                new_sl = _fee_breakeven_stop(setup.entry_price, "SHORT")

                if trail_step_r is not None and trail_step_r > 0:
                    excess = mfe - be_trigger_distance
                    steps = int(excess / (trail_step_r * risk))
                    stepped_sl = setup.entry_price - steps * trail_step_r * risk
                    new_sl = min(new_sl, stepped_sl)

                if new_sl < active_sl:
                    active_sl = new_sl
                    trailing_active = True

        stop_hit = candle.high >= active_sl
        target_hit = candle.low <= setup.take_profit

        if stop_hit and target_hit:
            exit_price = active_sl
            r_mult = round((setup.entry_price - exit_price) / risk, 4)
            outcome = _outcome_from_r(r_mult)
            return _trade_result(
                setup, candle, outcome, exit_price, r_mult,
                trailing_stop_active=trailing_active,
                exit_reason=_stop_exit_reason(trailing_active, active_sl, setup.stop_loss),
                mfe=mfe,
                mae=mae,
            )
        if stop_hit:
            exit_price = active_sl
            r_mult = round((setup.entry_price - exit_price) / risk, 4)
            outcome = _outcome_from_r(r_mult)
            return _trade_result(
                setup, candle, outcome, exit_price, r_mult,
                trailing_stop_active=trailing_active,
                exit_reason=_stop_exit_reason(trailing_active, active_sl, setup.stop_loss),
                mfe=mfe,
                mae=mae,
            )
        if target_hit:
            return _trade_result(
                setup, candle, "WIN", setup.take_profit, setup.risk_reward,
                trailing_stop_active=trailing_active,
                exit_reason="TAKE_PROFIT",
                mfe=mfe,
                mae=mae,
            )

    last = future_candles[-1]
    timeout_r = round((setup.entry_price - last.close) / risk, 4)
    return _trade_result(
        setup, last, "TIMEOUT", last.close, timeout_r,
        trailing_stop_active=trailing_active,
        exit_reason="TIMEOUT",
        mfe=mfe,
        mae=mae,
    )


# ── Helpers ─────────────────────────────────────────────────────────────

def _outcome_from_r(r_mult: float) -> str:
    """Derive WIN / LOSS label from the R-multiple."""
    if r_mult > 0:
        return "WIN"
    return "LOSS"


def _stop_exit_reason(
    trailing_stop_active: bool,
    active_stop: float,
    initial_stop: float,
) -> str:
    if trailing_stop_active and active_stop != initial_stop:
        return "TRAILING_STOP"
    return "STOP_LOSS"


def _trade_result(
    setup: Setup,
    candle: Candle,
    outcome: str,
    exit_price: float,
    r_multiple: float,
    *,
    trailing_stop_active: bool = False,
    exit_reason: str = "",
    mfe: float | None = None,
    mae: float | None = None,
) -> TradeResult:
    risk = abs(setup.entry_price - setup.stop_loss)
    cost = _cost_r(setup.entry_price, risk)
    net_r = r_multiple - cost
    if outcome != "TIMEOUT":
        outcome = "WIN" if net_r > 0 else "LOSS"
    return TradeResult(
        asset=setup.asset,
        strategy_id=setup.strategy_id,
        lane_id=setup.lane_id,
        setup_id=setup.setup_id,
        entry_timestamp=setup.timestamp,
        exit_timestamp=candle.timestamp,
        outcome=outcome,
        r_multiple=round(net_r, 4),
        entry_price=setup.entry_price,
        exit_price=round(exit_price, 4),
        stop_loss=setup.stop_loss,
        take_profit=setup.take_profit,
        trailing_stop_active=trailing_stop_active,
        exit_reason=exit_reason,
        mfe_r=round(float(mfe) / risk, 4) if mfe is not None and risk > 0 else None,
        mae_r=round(float(mae) / risk, 4) if mae is not None and risk > 0 else None,
        tp_distance_r=(
            round(abs(setup.take_profit - setup.entry_price) / risk, 4)
            if risk > 0
            else None
        ),
    )
