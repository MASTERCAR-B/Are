"""Per-account equity tracking, drawdown, and verdict computation.

Pure functions on already-routed trade tapes. The runner assembles the
trade tape from raw candidates + risk_router decisions; this module
turns that tape into a verdict (BREACH / PASS / TIMEOUT) plus the
per-day metrics consumed by the HTML and markdown reports.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Iterable, Sequence


@dataclass(frozen=True)
class TradeTapeRow:
    """One executed trade after the risk router has approved it.

    `pnl_usd` is realized after position sizing (see risk_router).
    `r_multiple` is the strategy's realized R, before fees if the
    simulator already netted them; we just carry it through.
    """

    asset: str
    direction: str
    entry_timestamp: datetime
    exit_timestamp: datetime
    pnl_usd: float
    r_multiple: float


@dataclass(frozen=True)
class AccountSpec:
    """Live-equivalent guardrails for one prop-firm account.

    `dd_cap_pct` is the trailing EOD drawdown cap as a fraction of
    initial balance. Tradeify Ape-X uses 4% trailing EOD with the floor
    capped at the initial balance until the account is profitable
    (matches `STACKED_CONFIGS_HIDDEN_LIQ_HOB["tradeify_ape_x"]`).
    """

    name: str
    initial_balance_usd: float
    dd_cap_pct: float
    dd_mode: str  # "trailing_eod" | "static"
    dd_floor_at_initial: bool
    profit_target_pct: float | None
    daily_loss_limit_pct: float | None
    daily_loss_basis: str  # "initial_balance"
    max_trade_risk_usd: float
    max_open_risk_usd: float
    max_live_positions: int
    max_positions_per_direction: int
    hedge_forbidden_per_asset: bool
    leverage_caps: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class DailyEquityRow:
    day: date
    n_trades: int
    pnl_usd: float
    r_total: float
    balance_eod: float
    peak_eod: float
    dd_usd: float
    dd_pct: float
    breach: bool


@dataclass(frozen=True)
class AccountVerdict:
    account: str
    initial_balance: float
    dd_cap_usd: float
    profit_target_usd: float | None
    outcome: str  # "BREACH" | "PASS" | "TIMEOUT"
    breach_day: date | None
    pass_day: date | None
    days_active: int
    final_pnl_usd: float
    final_pnl_pct: float
    max_dd_usd: float
    max_dd_pct: float
    daily: tuple[DailyEquityRow, ...]


def daily_equity_curve(
    *,
    account: AccountSpec,
    trades: Sequence[TradeTapeRow],
) -> AccountVerdict:
    """Walk the trade tape day by day, compute drawdown and verdict.

    Drawdown is end-of-day for `trailing_eod`. We sum trade PnL into the
    day the trade EXITED (matches Tradeify's daily-loss reset semantics:
    realized losses count when the position closes, not when it opened).

    The peak is the running EOD balance. With `dd_floor_at_initial=True`
    the drawdown floor is `max(initial_balance, peak)` until the peak
    moves above initial — i.e. you cannot trail down off opening losses.
    """

    # Attribution choice: bucket each trade by its ENTRY day, not exit day.
    # Why: matches the per-day verdict format produced by
    # `scripts/live_hob_parity_replay.py` (the existing AWS reference
    # harness) and our prior verdict report on the same window. Both
    # attribution methods are approximations of Tradeify's actual
    # intraday-MTM rule; entry-day keeps results comparable across
    # arenas. Documented limitation.
    by_day: dict[date, dict[str, float | int]] = defaultdict(
        lambda: {"n": 0, "pnl": 0.0, "r": 0.0}
    )
    for trade in trades:
        day = trade.entry_timestamp.astimezone(timezone.utc).date()
        bucket = by_day[day]
        bucket["n"] = int(bucket["n"]) + 1
        bucket["pnl"] = float(bucket["pnl"]) + trade.pnl_usd
        bucket["r"] = float(bucket["r"]) + trade.r_multiple

    init = account.initial_balance_usd
    dd_cap_usd = init * account.dd_cap_pct / 100.0
    profit_target_usd = (
        init * account.profit_target_pct / 100.0
        if account.profit_target_pct is not None
        else None
    )

    bal = init
    floor = init if account.dd_floor_at_initial else float("-inf")
    peak = init
    max_dd_usd = 0.0
    breach_day: date | None = None
    pass_day: date | None = None
    daily: list[DailyEquityRow] = []

    for day in sorted(by_day.keys()):
        b = by_day[day]
        bal += float(b["pnl"])
        if account.dd_mode == "trailing_eod":
            if bal > peak:
                peak = bal
            anchor = max(floor, peak)
        else:  # static
            anchor = peak  # peak stays at init if static, since we never overwrite floor logic above
        dd_usd = anchor - bal
        if dd_usd > max_dd_usd:
            max_dd_usd = dd_usd
        breach = dd_usd > dd_cap_usd
        if breach and breach_day is None:
            breach_day = day
        if (
            pass_day is None
            and profit_target_usd is not None
            and (bal - init) >= profit_target_usd
        ):
            pass_day = day
        daily.append(
            DailyEquityRow(
                day=day,
                n_trades=int(b["n"]),
                pnl_usd=float(b["pnl"]),
                r_total=float(b["r"]),
                balance_eod=bal,
                peak_eod=peak,
                dd_usd=dd_usd,
                dd_pct=dd_usd / init * 100.0,
                breach=breach,
            )
        )

    final_pnl = bal - init
    if breach_day is not None:
        outcome = "BREACH"
    elif pass_day is not None:
        outcome = "PASS"
    else:
        outcome = "TIMEOUT"

    return AccountVerdict(
        account=account.name,
        initial_balance=init,
        dd_cap_usd=dd_cap_usd,
        profit_target_usd=profit_target_usd,
        outcome=outcome,
        breach_day=breach_day,
        pass_day=pass_day,
        days_active=len(daily),
        final_pnl_usd=final_pnl,
        final_pnl_pct=final_pnl / init * 100.0,
        max_dd_usd=max_dd_usd,
        max_dd_pct=max_dd_usd / init * 100.0,
        daily=tuple(daily),
    )


def per_asset_summary(trades: Sequence[TradeTapeRow]) -> list[dict[str, object]]:
    """Per-asset accepted-trade summary table for the report."""

    by_asset: dict[str, list[TradeTapeRow]] = defaultdict(list)
    for trade in trades:
        by_asset[trade.asset].append(trade)

    rows: list[dict[str, object]] = []
    for asset, ats in sorted(by_asset.items()):
        wins = sum(1 for t in ats if t.r_multiple > 0)
        losses = sum(1 for t in ats if t.r_multiple <= 0)
        wr = wins / len(ats) if ats else 0.0
        cum_r = sum(t.r_multiple for t in ats)
        avg_r = cum_r / len(ats) if ats else 0.0
        gross_win = sum(t.pnl_usd for t in ats if t.pnl_usd > 0)
        gross_loss = -sum(t.pnl_usd for t in ats if t.pnl_usd < 0)
        pf = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
        pnl_usd = sum(t.pnl_usd for t in ats)
        rows.append(
            {
                "asset": asset,
                "trades": len(ats),
                "wins": wins,
                "losses": losses,
                "wr": wr,
                "pf": pf,
                "avg_r": avg_r,
                "cum_r": cum_r,
                "pnl_usd": pnl_usd,
            }
        )
    return rows


def reject_reason_histogram(
    rejections: Iterable[tuple[str, int]],
) -> list[tuple[str, int]]:
    """Convert a `{reason: count}` dict-of-tuples into a sorted list."""

    return sorted(list(rejections), key=lambda kv: -kv[1])
