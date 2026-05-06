"""Arena runner — top-level orchestrator.

Pipeline:

  1. Load CSVs for the lane's needed timeframes per asset.
  2. Lane.generate_candidates(asset_data, start, end, workers) -> list[CandidateRow]
  3. For each requested account:
       - Load AccountSpec from arena/configs/<account>.yaml
       - risk_router.route_like_live(candidates, account_spec) -> RouteSummary
       - metrics.daily_equity_curve(account_spec, accepted_trades) -> AccountVerdict
  4. Compose ArenaRunReport bundle.
  5. Writers (json, markdown, html) consume ArenaRunReport.

The runner is single-process; per-asset parallelism lives inside
LaneAdapter.generate_candidates (ProcessPoolExecutor).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Sequence

import yaml

from arena.framework.data_loader import CsvCandleLoader
from arena.framework.manifest import Manifest
from arena.framework.metrics import (
    AccountSpec,
    AccountVerdict,
    daily_equity_curve,
    per_asset_summary,
)
from arena.framework.risk_router import RouteSummary, route_like_live
from arena.lanes.base import CandidateRow, LaneAdapter


@dataclass(frozen=True)
class RawCandidateStats:
    n_candidates: int
    wr: float
    pf: float
    avg_r: float
    cum_r: float
    by_direction: dict[str, int]
    by_asset: dict[str, int]


@dataclass(frozen=True)
class AccountResult:
    spec: AccountSpec
    summary: RouteSummary
    verdict: AccountVerdict
    per_asset: tuple[dict, ...]


@dataclass(frozen=True)
class ArenaRunReport:
    lane: str
    window_start: datetime
    window_end: datetime
    universe: tuple[str, ...]
    mode: str
    workers: int
    elapsed_seconds: float
    raw_stats: RawCandidateStats
    candidates: tuple[CandidateRow, ...]
    accounts: tuple[AccountResult, ...]
    manifest: Manifest


def _load_universe(
    *,
    universe: Sequence[str],
    data_root: Path,
    timeframes: Sequence[str],
) -> tuple[dict[str, dict[str, list]], dict[str, Path]]:
    loader = CsvCandleLoader()
    out: dict[str, dict[str, list]] = {}
    files: dict[str, Path] = {}

    required = tuple(t for t in timeframes if t != "1H")  # treat 1H as optional
    optional = ("1H",) if "1H" in timeframes else ()

    for asset in universe:
        asset_root = data_root / asset
        if not asset_root.exists():
            print(f"  skip {asset}: directory missing", flush=True)
            continue
        try:
            frames = loader.load_asset_timeframes(
                data_root,
                asset=asset,
                timeframes=required,
                optional_timeframes=optional,
            )
        except FileNotFoundError as exc:
            print(f"  skip {asset}: {exc}", flush=True)
            continue
        out[asset] = frames
        for tf in timeframes:
            csv_path = asset_root / f"{tf}.csv"
            if csv_path.exists():
                files[f"{asset}/{tf}"] = csv_path
    return out, files


def load_account_spec(config_dir: Path, name: str) -> AccountSpec:
    path = config_dir / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"account config not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return AccountSpec(
        name=raw["account_name"],
        initial_balance_usd=float(raw["initial_balance_usd"]),
        dd_cap_pct=float(raw["dd_cap_pct"]),
        dd_mode=str(raw["dd_mode"]),
        dd_floor_at_initial=bool(raw["dd_floor_at_initial"]),
        profit_target_pct=(
            float(raw["profit_target_pct"])
            if raw.get("profit_target_pct") is not None
            else None
        ),
        daily_loss_limit_pct=(
            float(raw["daily_loss_limit_pct"])
            if raw.get("daily_loss_limit_pct") is not None
            else None
        ),
        daily_loss_basis=str(raw.get("daily_loss_basis", "initial_balance")),
        max_trade_risk_usd=float(raw["max_trade_risk_usd"]),
        max_open_risk_usd=float(raw["max_open_risk_usd"]),
        max_live_positions=int(raw["max_live_positions"]),
        max_positions_per_direction=int(raw["max_positions_per_direction"]),
        hedge_forbidden_per_asset=bool(raw["hedge_forbidden_per_asset"]),
        leverage_caps=dict(raw.get("leverage_caps") or {}),
    )


def _raw_candidate_stats(rows: Sequence[CandidateRow]) -> RawCandidateStats:
    n = len(rows)
    rs = [r.r_multiple for r in rows]
    wins = sum(1 for r in rs if r > 0)
    wr = wins / n if n else 0.0
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = -sum(r for r in rs if r < 0)
    pf = gross_win / gross_loss if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    avg_r = sum(rs) / n if n else 0.0
    cum_r = sum(rs)
    by_direction: dict[str, int] = {}
    by_asset: dict[str, int] = {}
    for r in rows:
        by_direction[r.direction] = by_direction.get(r.direction, 0) + 1
        by_asset[r.asset] = by_asset.get(r.asset, 0) + 1
    by_asset = dict(sorted(by_asset.items(), key=lambda kv: -kv[1]))
    return RawCandidateStats(
        n_candidates=n,
        wr=wr,
        pf=pf,
        avg_r=avg_r,
        cum_r=cum_r,
        by_direction=by_direction,
        by_asset=by_asset,
    )


def run_arena(
    *,
    lane: LaneAdapter,
    universe: Sequence[str],
    window_start: datetime,
    window_end: datetime,
    data_root: Path,
    config_dir: Path,
    accounts: Sequence[str],
    workers: int,
    mode: str,
    manifest: Manifest,
) -> ArenaRunReport:
    t0 = time.monotonic()

    print(f"Loading {len(universe)} assets from {data_root}", flush=True)
    asset_data, _files = _load_universe(
        universe=universe,
        data_root=data_root,
        timeframes=lane.needed_timeframes,
    )
    if not asset_data:
        raise RuntimeError(
            f"no usable assets loaded from {data_root}; check CSV availability"
        )

    print(
        f"Generating candidates lane={lane.name} mode={mode}: "
        f"{window_start.isoformat()} -> {window_end.isoformat()}",
        flush=True,
    )
    candidates = lane.generate_candidates(
        asset_data,
        start=window_start,
        end=window_end,
        workers=workers,
    )

    raw = _raw_candidate_stats(candidates)
    print(
        f"Raw candidates={raw.n_candidates} WR={raw.wr*100:.1f}% "
        f"PF={raw.pf:.2f} AvgR={raw.avg_r:+.3f} CumR={raw.cum_r:+.1f}",
        flush=True,
    )

    account_results: list[AccountResult] = []
    for acct_name in accounts:
        spec = load_account_spec(config_dir, acct_name)
        summary = route_like_live(candidates, spec)
        verdict = daily_equity_curve(account=spec, trades=summary.accepted_trades)
        per_asset = tuple(per_asset_summary(summary.accepted_trades))
        print(
            f"{spec.name}: accepted={summary.accepted} rejected={summary.rejected} "
            f"pnl=${summary.pnl_usd:,.0f} cumR={summary.cumulative_r:+.1f} "
            f"verdict={verdict.outcome} breach_day={verdict.breach_day}",
            flush=True,
        )
        account_results.append(
            AccountResult(
                spec=spec, summary=summary, verdict=verdict, per_asset=per_asset
            )
        )

    elapsed = time.monotonic() - t0
    return ArenaRunReport(
        lane=lane.name,
        window_start=window_start,
        window_end=window_end,
        universe=tuple(asset_data.keys()),
        mode=mode,
        workers=workers,
        elapsed_seconds=elapsed,
        raw_stats=raw,
        candidates=tuple(candidates),
        accounts=tuple(account_results),
        manifest=manifest,
    )
