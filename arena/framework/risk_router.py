"""Live-equivalent risk router.

Mirrors `scripts/live_hob_parity_replay.py:route_like_live` but takes
its constraints from arena/configs/<account>.yaml (which themselves
mirror the env-var DX_MAX_* caps from the AWS systemd dropins).

Per-trade sizing:
  risk_pct        = max_trade_risk_usd / initial_balance
  risk_budget     = min(balance * risk_pct, max_trade_risk_usd)
  qty             = risk_budget / abs(entry - stop)
  qty             = apply_leverage_cap(qty, equity, entry, leverage_cap)

Per-account rejection order (fail-closed; matches live router):
  1. quantity_rejected               -- qty <= 0 or risk <= 0
  2. max_open_positions_existing_positions -- global slot cap reached
  3. hedge_forbidden_existing_position     -- already an open position on same asset
  4. max_open_risk_existing_positions      -- sum of active risk + this trade's risk > max_open_risk_usd
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from arena.framework.leverage import apply_leverage_cap
from arena.framework.metrics import AccountSpec, TradeTapeRow
from arena.lanes.base import CandidateRow


@dataclass(frozen=True)
class RouteDecision:
    account: str
    asset: str
    direction: str
    entry_timestamp: object  # datetime
    exit_timestamp: object   # datetime
    accepted: bool
    reason: str
    risk_amount: float
    quantity: float
    r_multiple: float
    pnl_usd: float


@dataclass(frozen=True)
class RouteSummary:
    account: str
    accepted: int
    rejected: int
    pnl_usd: float
    cumulative_r: float
    win_rate: float
    profit_factor: float
    avg_r: float
    reasons: dict[str, int]
    decisions: tuple[RouteDecision, ...]
    accepted_trades: tuple[TradeTapeRow, ...]


def _size_for_account(
    account: AccountSpec,
    candidate: CandidateRow,
    balance: float,
    equity: float,
) -> tuple[float, float]:
    stop_distance = abs(candidate.entry_price - candidate.stop_loss)
    if stop_distance <= 0.0:
        return 0.0, 0.0
    risk_pct = (
        account.max_trade_risk_usd / account.initial_balance_usd
        if account.initial_balance_usd > 0.0
        else 0.0
    )
    risk_budget = min(max(balance, 0.0) * risk_pct, account.max_trade_risk_usd)
    risk_qty = risk_budget / stop_distance
    leverage_cap = account.leverage_caps.get(
        candidate.asset, account.leverage_caps.get("default")
    )
    qty, _ = apply_leverage_cap(
        risk_qty=risk_qty,
        equity=max(equity, 0.0),
        entry_price=candidate.entry_price,
        asset=candidate.asset,
        leverage_cap=leverage_cap,
    )
    risk_amount = qty * stop_distance
    return risk_amount, qty


def route_like_live(
    candidates: Sequence[CandidateRow],
    account: AccountSpec,
) -> RouteSummary:
    balance = float(account.initial_balance_usd)
    active: list[tuple[CandidateRow, float, float]] = []  # (row, risk, qty)
    decisions: list[RouteDecision] = []
    accepted_trades: list[TradeTapeRow] = []

    for row in candidates:
        ts = row.entry_timestamp

        # Close any positions that have exited by `ts`.
        still_active: list[tuple[CandidateRow, float, float]] = []
        for active_row, risk_amount, qty in active:
            if active_row.exit_timestamp <= ts:
                balance += risk_amount * active_row.r_multiple
            else:
                still_active.append((active_row, risk_amount, qty))
        active = still_active

        risk_amount, qty = _size_for_account(account, row, balance, balance)
        existing_risk_usd = sum(r for _, r, _ in active)

        accepted = True
        reason = "placed"
        if risk_amount <= 0.0 or qty <= 0.0:
            accepted = False
            reason = "quantity_rejected"
        elif len(active) >= account.max_live_positions:
            accepted = False
            reason = "max_open_positions_existing_positions"
        elif account.hedge_forbidden_per_asset and any(
            ar.asset == row.asset for ar, _, _ in active
        ):
            accepted = False
            reason = "hedge_forbidden_existing_position"
        elif existing_risk_usd + risk_amount > account.max_open_risk_usd + 1e-9:
            accepted = False
            reason = "max_open_risk_existing_positions"

        pnl_usd = risk_amount * row.r_multiple if accepted else 0.0
        decisions.append(
            RouteDecision(
                account=account.name,
                asset=row.asset,
                direction=row.direction,
                entry_timestamp=row.entry_timestamp,
                exit_timestamp=row.exit_timestamp,
                accepted=accepted,
                reason=reason,
                risk_amount=risk_amount,
                quantity=qty,
                r_multiple=row.r_multiple,
                pnl_usd=pnl_usd,
            )
        )
        if accepted:
            active.append((row, risk_amount, qty))
            accepted_trades.append(
                TradeTapeRow(
                    asset=row.asset,
                    direction=row.direction,
                    entry_timestamp=row.entry_timestamp,
                    exit_timestamp=row.exit_timestamp,
                    pnl_usd=pnl_usd,
                    r_multiple=row.r_multiple,
                )
            )

    # Final close-out so the summary reflects fully-realized PnL.
    for active_row, risk_amount, _ in active:
        balance += risk_amount * active_row.r_multiple

    accepted_count = sum(1 for d in decisions if d.accepted)
    rejected_count = len(decisions) - accepted_count
    accepted_pnl = sum(d.pnl_usd for d in decisions if d.accepted)
    accepted_r = [d.r_multiple for d in decisions if d.accepted]
    cumulative_r = sum(accepted_r)
    wins = sum(1 for r in accepted_r if r > 0)
    win_rate = wins / len(accepted_r) if accepted_r else 0.0
    gross_win = sum(r for r in accepted_r if r > 0)
    gross_loss = -sum(r for r in accepted_r if r < 0)
    pf = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    avg_r = cumulative_r / len(accepted_r) if accepted_r else 0.0
    reasons = dict(Counter(d.reason for d in decisions if not d.accepted))

    return RouteSummary(
        account=account.name,
        accepted=accepted_count,
        rejected=rejected_count,
        pnl_usd=accepted_pnl,
        cumulative_r=cumulative_r,
        win_rate=win_rate,
        profit_factor=pf,
        avg_r=avg_r,
        reasons=reasons,
        decisions=tuple(decisions),
        accepted_trades=tuple(accepted_trades),
    )
