"""Vendored leverage caps for arena simulations.

Pinned snapshot of ``src/risk/leverage.py``. Pin date: 2026-05-06.

The caps are HARD (not configurable per-account / per-run). They reflect
the leverage tiers we are comfortable carrying through any prop-firm
evaluation and are intentionally not exposed as keyword arguments.

Semantics
---------
* ``qty_from_risk = risk_amount / stop_distance``
* ``max_qty_from_leverage = (equity * leverage_cap) / entry_price``
* Effective qty = ``min(qty_from_risk, max_qty_from_leverage)``
* If the leverage cap CLAMPS qty down, the trade still goes through —
  only the size is reduced. Callers log the clamp.

Repin step: copy ``LEVERAGE_CAPS``, ``MIN_LEVERAGE``, and the public
functions below from the source file when the production caps change.
"""

from __future__ import annotations


LEVERAGE_CAPS: dict[str, int] = {
    "BTC": 5,
    "ETH": 2,
    "SOL": 2,
    "BNB": 2,
    "XRP": 2,
    "HYPE": 2,
    "XMR": 2,
    "TON": 2,
    "ZEC": 2,
    "PUMP": 2,
    "PEPE": 2,
    "FARTCOIN": 2,
    # Future alts -- keep at 2x unless explicitly promoted.
    "ADA": 2,
    "AVAX": 2,
    "DOGE": 2,
    "LINK": 2,
    "LTC": 2,
    "SUI": 2,
    # 17-asset universe additions (2026-04-23) — keep at 2x per standing policy.
    "NEAR": 2,
    "ATOM": 2,
    "BCH": 2,
    "DOT": 2,
    "TRX": 2,
    "UNI": 2,
}

MIN_LEVERAGE: int = 1


def _normalize_asset(asset: str) -> str:
    """Strip common exchange-style suffixes (e.g. ``BTCUSDT`` -> ``BTC``)."""
    token = (asset or "").upper()
    if "/" in token:
        token = token.split("/", 1)[0]
    for suffix in ("USDT", "USDC", "USD", "PERP"):
        if token.endswith(suffix) and len(token) > len(suffix):
            token = token[: -len(suffix)]
    return token


def leverage_cap_for(asset: str) -> int:
    """Return the hard leverage cap for *asset*.

    Unknown assets fall back to :data:`MIN_LEVERAGE` (1x) so the system
    fails closed rather than open.
    """
    return LEVERAGE_CAPS.get(_normalize_asset(asset), MIN_LEVERAGE)


def apply_leverage_cap(
    *,
    risk_qty: float,
    equity: float,
    entry_price: float,
    asset: str,
    leverage_cap: float | None = None,
) -> tuple[float, bool]:
    """Clamp *risk_qty* against the per-asset leverage ceiling.

    Returns
    -------
    (capped_qty, was_clamped)
        ``capped_qty`` is ``min(risk_qty, max_qty_from_leverage)`` and is
        always finite and non-negative. ``was_clamped`` is True when the
        cap bound below ``risk_qty``.
    """
    if entry_price <= 0.0 or equity <= 0.0 or risk_qty <= 0.0:
        return max(0.0, float(risk_qty)), False
    cap = leverage_cap if leverage_cap is not None else leverage_cap_for(asset)
    if cap <= 0.0:
        cap = MIN_LEVERAGE
    max_qty = (equity * cap) / entry_price
    if risk_qty > max_qty:
        return max_qty, True
    return risk_qty, False


def margin_required(
    *,
    qty: float,
    entry_price: float,
    asset: str,
) -> float:
    """Notional / leverage -- used for the free-equity check."""
    cap = leverage_cap_for(asset)
    if cap <= 0:
        cap = MIN_LEVERAGE
    return (qty * entry_price) / cap
