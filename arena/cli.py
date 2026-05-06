"""Arena CLI.

Usage:
  python -m arena \\
    --lane example_sma_cross \\
    --window 2026-01-01:2026-03-31 \\
    --accounts example_50k \\
    --workers 4 \\
    [--mode exact | fast] \\
    [--allow-dirty] \\
    [--out-dir data/reports]
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from datetime import UTC, date, datetime, time as dtime
from pathlib import Path
from typing import Sequence

from arena.framework.html_report import render_html_report
from arena.framework.manifest import close_manifest, manifest_to_dict, open_manifest
from arena.framework.runner import ArenaRunReport, run_arena
from arena.lanes.base import LaneAdapter
from arena.lanes.example_sma_cross import EXAMPLE_UNIVERSE, ExampleSmaCrossLane
from arena.pinned import PIN_DATE


REPO_ROOT = Path(__file__).resolve().parent.parent

# Register your lanes here. Add a new entry for each LaneAdapter you ship.
LANE_TABLE: dict[str, type[LaneAdapter]] = {
    "example_sma_cross": ExampleSmaCrossLane,
}


def _build_lane(name: str) -> LaneAdapter:
    if name not in LANE_TABLE:
        raise SystemExit(
            f"unknown lane: {name!r}. choices={sorted(LANE_TABLE.keys())}"
        )
    return LANE_TABLE[name]()


def _parse_window(s: str) -> tuple[datetime, datetime]:
    if ":" not in s:
        raise SystemExit("--window must be ISO_START:ISO_END (e.g. 2026-01-01:2026-03-31)")
    start_s, end_s = s.split(":", 1)
    start = datetime.combine(date.fromisoformat(start_s), dtime.min, tzinfo=UTC)
    end = datetime.combine(date.fromisoformat(end_s), dtime.max, tzinfo=UTC)
    return start, end


def _default_universe(lane: str) -> tuple[str, ...]:
    if lane == "example_sma_cross":
        return EXAMPLE_UNIVERSE
    return EXAMPLE_UNIVERSE


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lane", required=True, help=f"lane name; choices={sorted(LANE_TABLE.keys())}")
    p.add_argument("--window", required=True, help="ISO_START:ISO_END (e.g. 2026-01-01:2026-03-31)")
    p.add_argument("--accounts", nargs="+", required=True, help="account YAML stems under arena/configs/")
    p.add_argument("--universe", nargs="+", default=None, help="asset symbols (default: per-lane)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--mode", choices=("exact", "fast"), default="exact")
    p.add_argument("--allow-dirty", action="store_true")
    p.add_argument("--out-dir", type=Path, default=None,
                   help="output dir (default: data/reports/ for HTML, data/benchmarks/ for JSON, plans/sweeps/ for MD)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--data-root", type=Path, default=REPO_ROOT / "data" / "market")
    p.add_argument("--config-dir", type=Path, default=REPO_ROOT / "arena" / "configs")
    return p.parse_args(list(argv))


def _candidates_csv(report: ArenaRunReport, path: Path) -> None:
    import csv
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow([
            "asset", "direction",
            "entry_timestamp", "exit_timestamp",
            "entry_price", "stop_loss", "take_profit",
            "r_multiple",
        ])
        for c in report.candidates:
            w.writerow([
                c.asset, c.direction,
                c.entry_timestamp.isoformat(), c.exit_timestamp.isoformat(),
                f"{c.entry_price:.6f}", f"{c.stop_loss:.6f}", f"{c.take_profit:.6f}",
                f"{c.r_multiple:.6f}",
            ])


def _report_to_json(report: ArenaRunReport) -> dict:
    def _ser(obj):
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            return {k: _ser(v) for k, v in dataclasses.asdict(obj).items()}
        if isinstance(obj, (list, tuple)):
            return [_ser(x) for x in obj]
        if isinstance(obj, dict):
            return {k: _ser(v) for k, v in obj.items()}
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, date):
            return obj.isoformat()
        return obj

    payload = {
        "lane": report.lane,
        "window_start": report.window_start.isoformat(),
        "window_end": report.window_end.isoformat(),
        "universe": list(report.universe),
        "mode": report.mode,
        "workers": report.workers,
        "elapsed_seconds": report.elapsed_seconds,
        "raw_stats": _ser(report.raw_stats),
        "accounts": [
            {
                "spec": _ser(a.spec),
                "summary": {
                    "account": a.summary.account,
                    "accepted": a.summary.accepted,
                    "rejected": a.summary.rejected,
                    "pnl_usd": a.summary.pnl_usd,
                    "cumulative_r": a.summary.cumulative_r,
                    "win_rate": a.summary.win_rate,
                    "profit_factor": (
                        None if a.summary.profit_factor == float("inf") else a.summary.profit_factor
                    ),
                    "avg_r": a.summary.avg_r,
                    "reasons": dict(a.summary.reasons),
                    "decisions_accepted": [
                        _ser(d) for d in a.summary.decisions if d.accepted
                    ],
                },
                "verdict": _ser(a.verdict),
                "per_asset": list(a.per_asset),
            }
            for a in report.accounts
        ],
        "manifest": manifest_to_dict(report.manifest),
    }
    return payload


def _markdown_verdict(report: ArenaRunReport) -> str:
    lines = [
        f"# Arena · {report.lane}",
        "",
        f"- **window:** {report.window_start.date()} → {report.window_end.date()}",
        f"- **universe:** {', '.join(report.universe)}",
        f"- **mode:** {report.mode} · workers={report.workers} · elapsed={report.elapsed_seconds:.1f}s",
        f"- **manifest:** git={report.manifest.git_sha} clean={report.manifest.git_clean} pin={report.manifest.pin_date}",
        "",
        "## Verdict",
        "",
        "| account | outcome | breach day | pass day | days | final $ | final % | max DD $ | max DD % |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for a in report.accounts:
        v = a.verdict
        lines.append(
            f"| {v.account} | **{v.outcome}** | {v.breach_day or '—'} | {v.pass_day or '—'} | "
            f"{v.days_active} | {v.final_pnl_usd:+,.0f} | {v.final_pnl_pct:+.2f}% | "
            f"{v.max_dd_usd:,.0f} | {v.max_dd_pct:.2f}% |"
        )

    raw = report.raw_stats
    lines.extend([
        "",
        "## Raw candidate stream",
        "",
        f"- candidates: **{raw.n_candidates:,}**  ·  WR: {raw.wr*100:.1f}%  ·  PF: {raw.pf:.2f}",
        f"- avg R: {raw.avg_r:+.3f}  ·  cum R: {raw.cum_r:+.1f}",
        f"- by direction: {raw.by_direction}",
        f"- by asset: {raw.by_asset}",
        "",
    ])

    for a in report.accounts:
        s = a.summary
        lines.extend([
            f"## {s.account} — router stats",
            "",
            f"- accepted: {s.accepted}  ·  rejected: {s.rejected}",
            f"- WR: {s.win_rate*100:.1f}%  ·  PF: {s.profit_factor:.2f}  ·  avgR: {s.avg_r:+.3f}",
            f"- top reject reasons: {dict(sorted(s.reasons.items(), key=lambda kv: -kv[1])[:5])}",
            "",
        ])

    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    window_start, window_end = _parse_window(args.window)
    lane = _build_lane(args.lane)
    universe = tuple(args.universe) if args.universe else _default_universe(args.lane)

    run_config = {
        "lane": args.lane,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "universe": list(universe),
        "accounts": list(args.accounts),
        "workers": args.workers,
        "mode": args.mode,
        "seed": args.seed,
    }

    pin_dir = REPO_ROOT / "arena" / "pinned"
    runner_path = Path(__file__).resolve()
    manifest = open_manifest(
        runner_path=runner_path,
        run_config=run_config,
        pin_dir=pin_dir,
        pin_date=PIN_DATE,
        seed=args.seed,
        allow_dirty=args.allow_dirty,
    )

    report = run_arena(
        lane=lane,
        universe=universe,
        window_start=window_start,
        window_end=window_end,
        data_root=args.data_root,
        config_dir=args.config_dir,
        accounts=args.accounts,
        workers=args.workers,
        mode=args.mode,
        manifest=manifest,
    )
    closed = close_manifest(report.manifest)
    report = ArenaRunReport(
        lane=report.lane,
        window_start=report.window_start,
        window_end=report.window_end,
        universe=report.universe,
        mode=report.mode,
        workers=report.workers,
        elapsed_seconds=report.elapsed_seconds,
        raw_stats=report.raw_stats,
        candidates=report.candidates,
        accounts=report.accounts,
        manifest=closed,
    )

    sha = closed.git_sha
    window_tag = f"{window_start.date().isoformat().replace('-', '')}_{window_end.date().isoformat().replace('-', '')}"
    stem = f"arena_{args.lane}_{window_tag}_{sha}"

    out_html = REPO_ROOT / "data" / "reports" / f"{stem}.html"
    out_json = REPO_ROOT / "data" / "benchmarks" / f"{stem}.json"
    out_csv = REPO_ROOT / "data" / "benchmarks" / f"{stem}_candidates.csv"
    out_md = REPO_ROOT / "data" / "reports" / f"{stem}.md"

    for d in (out_html.parent, out_json.parent, out_md.parent):
        d.mkdir(parents=True, exist_ok=True)

    out_html.write_text(render_html_report(report), encoding="utf-8")
    out_json.write_text(json.dumps(_report_to_json(report), indent=2, default=str), encoding="utf-8")
    _candidates_csv(report, out_csv)
    out_md.write_text(_markdown_verdict(report), encoding="utf-8")

    print(json.dumps({
        "lane": args.lane,
        "elapsed_sec": round(report.elapsed_seconds, 1),
        "html": str(out_html),
        "json": str(out_json),
        "candidates_csv": str(out_csv),
        "markdown": str(out_md),
        "verdicts": [
            {"account": a.verdict.account, "outcome": a.verdict.outcome,
             "breach_day": a.verdict.breach_day.isoformat() if a.verdict.breach_day else None,
             "final_pnl_usd": a.verdict.final_pnl_usd}
            for a in report.accounts
        ],
    }, indent=2, default=str))
    return 0
