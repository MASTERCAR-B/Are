"""Vendored signal-to-setup adapter for arena lanes.

Pinned snapshot of ``src/strategy/adapter.py``. Pin date: 2026-05-06.

Enriches a portable ``Signal`` produced by a lane's strategy into the
canonical ``Setup`` contract (entry/stop/TP, expiry, timeframe analysis,
deterministic setup_id from a content hash).

Repin step: copy ``signal_to_setup`` and ``_risk_reward`` from the source
file. Imports must point at ``arena.models``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any, Mapping

from arena.models import MarketContext, Setup, Signal


_TIMEFRAME_MINUTES = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "1H": 60,
    "4H": 240,
    "1D": 1_440,
}


def signal_to_setup(
    signal: Signal,
    context: MarketContext,
    *,
    schema_version: str = "1.0.0",
    config_hash: str = "dev",
    setup_defaults: Mapping[str, Any] | None = None,
) -> Setup:
    """Enrich a portable specialist signal into the canonical setup contract."""

    defaults = dict(setup_defaults or {})
    entry_timeframe = defaults.get("entry_timeframe", "15m")
    expires_after_bars = int(defaults.get("expires_after_bars", 12))
    entry_type = str(signal.metadata.get("entry_type", defaults.get("entry_type", "MARKET")))
    minutes_per_bar = _TIMEFRAME_MINUTES.get(entry_timeframe, 15)
    expires_at = context.timestamp + timedelta(minutes=minutes_per_bar * expires_after_bars)

    take_profit_2 = signal.metadata.get("take_profit_2")
    risk_reward = _risk_reward(signal.entry_price, signal.stop_loss, signal.take_profit)
    signals = list(signal.metadata.get("signals", []))
    timeframe_analysis = {
        "daily": {
            "trend": context.daily_trend,
            "rsi": context.daily_rsi,
            "supertrend_direction": context.daily_supertrend_direction,
            "log_return_20": context.daily_log_return_20,
        },
        "4H": {
            "trend": context.h4_trend,
            "regime": context.regime,
            "rsi": context.h4_rsi,
            "macd_histogram": context.h4_macd_histogram,
            "supertrend_direction": context.h4_supertrend_direction,
            "bollinger_percent_b": context.h4_bollinger_percent_b,
            "volume_profile_poc": context.h4_volume_profile_poc,
            "value_area_low": context.h4_volume_profile_value_area_low,
            "value_area_high": context.h4_volume_profile_value_area_high,
        },
        "15m": {
            "micro_reclaim": context.micro_reclaim,
            "micro_higher_low": context.micro_higher_low,
            "rsi": context.intraday_rsi,
            "macd_histogram": context.intraday_macd_histogram,
            "supertrend_direction": context.intraday_supertrend_direction,
            "bollinger_percent_b": context.intraday_bollinger_percent_b,
            "bollinger_bandwidth_pct": context.intraday_bollinger_bandwidth_pct,
        },
        "orderflow": {
            "volume_delta": context.volume_delta,
            "volume_delta_bias": context.volume_delta_bias,
            "dom_pressure": context.dom_pressure,
            "whale_heatmap_support": context.whale_heatmap_support,
            "whale_heatmap_resistance": context.whale_heatmap_resistance,
            "whale_buy_activity": context.whale_buy_activity,
            "whale_sell_activity": context.whale_sell_activity,
        },
    }

    payload = {
        "asset": context.asset,
        "timestamp": context.timestamp.isoformat(),
        "strategy_id": signal.strategy_id,
        "lane_id": signal.lane_id,
        "entry_price": signal.entry_price,
        "stop_loss": signal.stop_loss,
        "take_profit": signal.take_profit,
        "config_hash": config_hash,
    }
    setup_id = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    return Setup(
        setup_id=setup_id,
        schema_version=schema_version,
        config_hash=config_hash,
        asset=context.asset,
        direction=signal.direction,
        grade=signal.grade,
        score=signal.score,
        strategy_id=signal.strategy_id,
        lane_id=signal.lane_id,
        bundle_id=context.bundle_id,
        entry_price=signal.entry_price,
        entry_type=entry_type,
        entry_condition=str(
            signal.metadata.get(
                "entry_condition",
                f"{signal.setup_family} confirmation on {context.asset} at {signal.entry_price:.2f}",
            )
        ),
        stop_loss=signal.stop_loss,
        take_profit=signal.take_profit,
        take_profit_2=take_profit_2 if isinstance(take_profit_2, (int, float)) else None,
        risk_reward=risk_reward,
        timeframe_analysis=timeframe_analysis,
        signals=signals,
        invalidation=str(
            signal.metadata.get(
                "invalidation",
                f"Break below stop-loss at {signal.stop_loss:.2f} invalidates the setup.",
            )
        ),
        timestamp=context.timestamp,
        expires_at=expires_at,
    )


def _risk_reward(entry_price: float, stop_loss: float, take_profit: float) -> float:
    risk = abs(entry_price - stop_loss)
    if risk <= 0:
        return 0.0
    reward = abs(take_profit - entry_price)
    return round(reward / risk, 4)
