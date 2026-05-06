"""Live ↔ arena parity check.

Compares the set of signals an arena lane would have emitted against the
``signal_fired`` events captured in a paper-trading ledger over the same
window. Catches the failure modes that bit us before:

  * Arena candidate generator dedup-bug fires the same setup 5x in 7h
    while the live runner only saw one (or vice-versa).
  * A live signal that the arena does not reproduce — usually a
    detector / data drift between deployed code and arena pin.
  * Off-by-N timestamp issues (15m bar-open vs bar-close, 1H rolling
    buffer cutoffs).

Match key: (asset, direction, ts ± tolerance). For every ledger signal
we look for at least one arena candidate within the tolerance window;
otherwise it's recorded as ``ledger_only`` (arena missed it). Arena
candidates with no ledger pair are ``arena_only`` (arena hallucinated).

Verdict: PASS when ledger_only_pct <= --max-miss-pct and
arena_only_pct <= --max-extra-pct, else FAIL.

Usage
-----
    python -m arena.parity \\
        --ledger path/to/your_ledger.jsonl \\
        --lane example_sma_cross \\
        --window 2026-05-01:2026-05-03 \\
        --accounts example_50k

The CLI accepts a ledger path, a lane name (must already be implemented
in ``arena/lanes/``), an ISO date window, and one or more account YAML
stems for the live-equivalent risk router run. ``--ledger-account`` and
``--ledger-lane`` filter the ledger when one file contains multiple
accounts/lanes (the typical case in remote ledgers).

Output: prints JSON to stdout, also writes a markdown report under
``plans/sweeps/parity_<lane>_<window>_<sha>.md`` and full machine-readable
JSON under ``data/benchmarks/parity_<lane>_<window>_<sha>.json``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any, Sequence

from arena.framework.manifest import close_manifest, manifest_to_dict, open_manifest
from arena.framework.runner import ArenaRunReport, run_arena
from arena.lanes.base import CandidateRow, LaneAdapter
from arena.lanes.example_sma_cross import EXAMPLE_UNIVERSE, ExampleSmaCrossLane
from arena.pinned import PIN_DATE


REPO_ROOT = Path(__file__).resolve().parent.parent

LANE_TABLE: dict[str, type[LaneAdapter]] = {
    "example_sma_cross": ExampleSmaCrossLane,
}


# ── Data types ───────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class LedgerSignal:
    """One ``signal_fired`` event extracted from the ledger."""
    ts: datetime
    account_id: str
    asset: str
    direction: str
    grade: str | None = None
    score: int | None = None
    signal_id: str | None = None
    setups: tuple[str, ...] = ()


@dataclass(frozen=True)
class StartupRow:
    ts: datetime
    account_id: str
    lane: str | None
    firm: str | None
    initial_balance: float | None
    mode: str | None
    template_id: str | None


@dataclass(frozen=True)
class MatchedPair:
    """A ledger signal paired with its closest arena candidate."""
    ledger: LedgerSignal
    candidate: CandidateRow
    ts_delta_seconds: float
    direction_agrees: bool


@dataclass(frozen=True)
class ParityReport:
    lane: str
    window_start: datetime
    window_end: datetime
    ledger_path: str
    ledger_signal_count: int
    arena_candidate_count: int
    matched_count: int
    ledger_only_count: int  # ledger signals with no arena match (arena missed)
    arena_only_count: int   # arena candidates with no ledger match (arena hallucinated)
    direction_disagreements: int
    ledger_only_signals: tuple[LedgerSignal, ...]
    arena_only_candidates: tuple[CandidateRow, ...]
    matched_pairs: tuple[MatchedPair, ...]
    by_asset: dict[str, dict[str, int]]
    tolerance_seconds: float
    pass_max_miss_pct: float
    pass_max_extra_pct: float
    verdict: str  # "PASS" | "FAIL"
    fail_reasons: tuple[str, ...]


# ── Ledger parsing ───────────────────────────────────────────────────────────

def read_ledger_signals(
    ledger_path: Path,
    *,
    window_start: datetime,
    window_end: datetime,
    ledger_account: str | None = None,
    ledger_lane: str | None = None,
) -> tuple[list[LedgerSignal], list[StartupRow]]:
    """Stream a ledger JSONL, return (signal_fired rows, startup rows).

    Filters:
      * Only events with ``ts`` in [window_start, window_end].
      * Only ``signal_fired`` events for the signals list.
      * If ``ledger_account`` is set, only that account.
      * Lane filter is applied via the startup events: a signal is kept
        only if its account_id had a startup event whose payload.lane
        equals ``ledger_lane``.
    """
    if not ledger_path.exists():
        raise FileNotFoundError(f"ledger not found: {ledger_path}")

    signals: list[LedgerSignal] = []
    startups: list[StartupRow] = []
    with ledger_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            try:
                ts = datetime.fromisoformat(str(d["ts"]))
            except Exception:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            etype = d.get("type")
            account_id = str(d.get("account_id", ""))
            payload = d.get("payload") or {}

            if etype == "startup":
                startups.append(StartupRow(
                    ts=ts,
                    account_id=account_id,
                    lane=payload.get("lane"),
                    firm=payload.get("firm"),
                    initial_balance=(
                        float(payload["initial_balance"])
                        if "initial_balance" in payload else None
                    ),
                    mode=payload.get("mode"),
                    template_id=payload.get("template_id"),
                ))
                continue

            if etype != "signal_fired":
                continue
            if ts < window_start or ts > window_end:
                continue
            if ledger_account and account_id != ledger_account:
                continue
            asset = str(payload.get("asset", "")).upper()
            direction = str(payload.get("direction", "")).upper()
            if not asset or not direction:
                continue
            score = payload.get("score")
            try:
                score_int = int(score) if score is not None else None
            except (TypeError, ValueError):
                score_int = None
            setups = tuple(str(s) for s in (payload.get("signals") or []))
            signals.append(LedgerSignal(
                ts=ts,
                account_id=account_id,
                asset=asset,
                direction=direction,
                grade=str(payload["grade"]) if "grade" in payload else None,
                score=score_int,
                signal_id=str(payload["signal_id"]) if "signal_id" in payload else None,
                setups=setups,
            ))

    if ledger_lane:
        accounts_on_lane = {
            s.account_id for s in startups if s.lane == ledger_lane
        }
        signals = [s for s in signals if s.account_id in accounts_on_lane]

    signals.sort(key=lambda s: (s.ts, s.account_id, s.asset))
    return signals, startups


# ── Matching ─────────────────────────────────────────────────────────────────

def match_signals_to_candidates(
    ledger_signals: Sequence[LedgerSignal],
    candidates: Sequence[CandidateRow],
    *,
    tolerance: timedelta,
) -> tuple[list[MatchedPair], list[LedgerSignal], list[CandidateRow], int]:
    """Greedy match by (asset, direction, |ts_delta| <= tolerance).

    Each arena candidate can match at most one ledger signal.
    Direction-disagreeing pairs are still matched (same asset, ts close)
    but flagged via ``direction_agrees=False`` in the MatchedPair, and
    counted in the returned ``direction_disagreements`` int.
    """
    by_asset: dict[str, list[CandidateRow]] = defaultdict(list)
    for c in candidates:
        by_asset[c.asset.upper()].append(c)
    for k in by_asset:
        by_asset[k].sort(key=lambda c: c.entry_timestamp)

    consumed: set[int] = set()
    matched: list[MatchedPair] = []
    ledger_only: list[LedgerSignal] = []
    direction_disagreements = 0

    for sig in ledger_signals:
        bucket = by_asset.get(sig.asset.upper(), [])
        # Linear scan within tolerance window. Ledgers + candidates are small
        # enough per-window that an O(n*m) scan is fine; if this becomes a
        # hot path we'd binary-search by timestamp.
        best_idx: int | None = None
        best_delta: float | None = None
        for i, cand in enumerate(bucket):
            if id(cand) in consumed:
                continue
            cand_ts = cand.entry_timestamp
            if cand_ts.tzinfo is None:
                cand_ts = cand_ts.replace(tzinfo=UTC)
            delta = abs((cand_ts - sig.ts).total_seconds())
            if delta > tolerance.total_seconds():
                continue
            if best_delta is None or delta < best_delta:
                best_delta = delta
                best_idx = i
        if best_idx is None or best_delta is None:
            ledger_only.append(sig)
            continue
        cand = bucket[best_idx]
        consumed.add(id(cand))
        agrees = cand.direction.upper() == sig.direction.upper()
        if not agrees:
            direction_disagreements += 1
        matched.append(MatchedPair(
            ledger=sig,
            candidate=cand,
            ts_delta_seconds=best_delta,
            direction_agrees=agrees,
        ))

    arena_only = [c for c in candidates if id(c) not in consumed]
    return matched, ledger_only, arena_only, direction_disagreements


# ── Report assembly ──────────────────────────────────────────────────────────

def assemble_report(
    *,
    lane: str,
    window_start: datetime,
    window_end: datetime,
    ledger_path: Path,
    ledger_signals: Sequence[LedgerSignal],
    candidates: Sequence[CandidateRow],
    matched: Sequence[MatchedPair],
    ledger_only: Sequence[LedgerSignal],
    arena_only: Sequence[CandidateRow],
    direction_disagreements: int,
    tolerance: timedelta,
    pass_max_miss_pct: float,
    pass_max_extra_pct: float,
) -> ParityReport:
    by_asset: dict[str, dict[str, int]] = defaultdict(lambda: {
        "ledger": 0, "arena": 0, "matched": 0,
        "ledger_only": 0, "arena_only": 0,
    })
    for s in ledger_signals:
        by_asset[s.asset]["ledger"] += 1
    for c in candidates:
        by_asset[c.asset]["arena"] += 1
    for p in matched:
        by_asset[p.ledger.asset]["matched"] += 1
    for s in ledger_only:
        by_asset[s.asset]["ledger_only"] += 1
    for c in arena_only:
        by_asset[c.asset]["arena_only"] += 1

    miss_pct = (
        100.0 * len(ledger_only) / len(ledger_signals)
        if ledger_signals else 0.0
    )
    extra_pct = (
        100.0 * len(arena_only) / len(candidates)
        if candidates else 0.0
    )

    fail_reasons: list[str] = []
    if miss_pct > pass_max_miss_pct:
        fail_reasons.append(
            f"miss_pct={miss_pct:.1f}% > {pass_max_miss_pct}% (arena failed to "
            f"reproduce {len(ledger_only)} of {len(ledger_signals)} live signals)"
        )
    if extra_pct > pass_max_extra_pct:
        fail_reasons.append(
            f"extra_pct={extra_pct:.1f}% > {pass_max_extra_pct}% (arena emitted "
            f"{len(arena_only)} candidates with no live counterpart)"
        )
    verdict = "PASS" if not fail_reasons else "FAIL"

    return ParityReport(
        lane=lane,
        window_start=window_start,
        window_end=window_end,
        ledger_path=str(ledger_path),
        ledger_signal_count=len(ledger_signals),
        arena_candidate_count=len(candidates),
        matched_count=len(matched),
        ledger_only_count=len(ledger_only),
        arena_only_count=len(arena_only),
        direction_disagreements=direction_disagreements,
        ledger_only_signals=tuple(ledger_only),
        arena_only_candidates=tuple(arena_only),
        matched_pairs=tuple(matched),
        by_asset=dict(by_asset),
        tolerance_seconds=tolerance.total_seconds(),
        pass_max_miss_pct=pass_max_miss_pct,
        pass_max_extra_pct=pass_max_extra_pct,
        verdict=verdict,
        fail_reasons=tuple(fail_reasons),
    )


def render_markdown(report: ParityReport, arena_report: ArenaRunReport) -> str:
    lines: list[str] = []
    lines.append(f"# Parity · {report.lane} · {report.verdict}")
    lines.append("")
    lines.append(f"- **window:** {report.window_start.date()} → {report.window_end.date()}")
    lines.append(f"- **ledger:** `{report.ledger_path}`")
    lines.append(f"- **lane:** `{report.lane}`")
    lines.append(f"- **tolerance:** ±{int(report.tolerance_seconds // 60)} min")
    lines.append(f"- **pass thresholds:** miss <= {report.pass_max_miss_pct}% · extra <= {report.pass_max_extra_pct}%")
    lines.append(f"- **manifest:** git={arena_report.manifest.git_sha} clean={arena_report.manifest.git_clean} pin={arena_report.manifest.pin_date}")
    lines.append("")
    lines.append("## Counts")
    lines.append("")
    lines.append("| metric | count |")
    lines.append("|---|---:|")
    lines.append(f"| ledger signals | {report.ledger_signal_count} |")
    lines.append(f"| arena candidates | {report.arena_candidate_count} |")
    lines.append(f"| matched | {report.matched_count} |")
    lines.append(f"| ledger-only (arena missed) | {report.ledger_only_count} |")
    lines.append(f"| arena-only (arena extra) | {report.arena_only_count} |")
    lines.append(f"| direction disagreements (in matched) | {report.direction_disagreements} |")
    lines.append("")

    if report.fail_reasons:
        lines.append("## Fail reasons")
        lines.append("")
        for r in report.fail_reasons:
            lines.append(f"- {r}")
        lines.append("")

    lines.append("## By asset")
    lines.append("")
    lines.append("| asset | ledger | arena | matched | ledger-only | arena-only |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for asset in sorted(report.by_asset.keys()):
        row = report.by_asset[asset]
        lines.append(
            f"| {asset} | {row['ledger']} | {row['arena']} | {row['matched']} | "
            f"{row['ledger_only']} | {row['arena_only']} |"
        )
    lines.append("")

    if report.ledger_only_signals:
        lines.append(f"## Top ledger-only (arena missed) — first 20 of {len(report.ledger_only_signals)}")
        lines.append("")
        lines.append("| ts | asset | direction | grade | score | account |")
        lines.append("|---|---|---|---|---:|---|")
        for s in report.ledger_only_signals[:20]:
            lines.append(
                f"| {s.ts.isoformat()} | {s.asset} | {s.direction} | "
                f"{s.grade or '—'} | {s.score if s.score is not None else '—'} | "
                f"{s.account_id} |"
            )
        lines.append("")

    if report.arena_only_candidates:
        lines.append(f"## Top arena-only (arena extra) — first 20 of {len(report.arena_only_candidates)}")
        lines.append("")
        lines.append("| ts | asset | direction | r_multiple |")
        lines.append("|---|---|---|---:|")
        for c in report.arena_only_candidates[:20]:
            ts = c.entry_timestamp
            ts_iso = ts.isoformat() if hasattr(ts, "isoformat") else str(ts)
            lines.append(
                f"| {ts_iso} | {c.asset} | {c.direction} | {c.r_multiple:+.3f} |"
            )
        lines.append("")

    return "\n".join(lines) + "\n"


def report_to_json(report: ParityReport) -> dict[str, Any]:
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

    return {
        "lane": report.lane,
        "window_start": report.window_start.isoformat(),
        "window_end": report.window_end.isoformat(),
        "ledger_path": report.ledger_path,
        "ledger_signal_count": report.ledger_signal_count,
        "arena_candidate_count": report.arena_candidate_count,
        "matched_count": report.matched_count,
        "ledger_only_count": report.ledger_only_count,
        "arena_only_count": report.arena_only_count,
        "direction_disagreements": report.direction_disagreements,
        "tolerance_seconds": report.tolerance_seconds,
        "pass_max_miss_pct": report.pass_max_miss_pct,
        "pass_max_extra_pct": report.pass_max_extra_pct,
        "verdict": report.verdict,
        "fail_reasons": list(report.fail_reasons),
        "by_asset": report.by_asset,
        "ledger_only_signals": [_ser(s) for s in report.ledger_only_signals],
        "arena_only_candidates": [
            {
                "asset": c.asset,
                "direction": c.direction,
                "entry_timestamp": (
                    c.entry_timestamp.isoformat()
                    if hasattr(c.entry_timestamp, "isoformat")
                    else str(c.entry_timestamp)
                ),
                "r_multiple": c.r_multiple,
            }
            for c in report.arena_only_candidates
        ],
        "matched_pairs_count_by_asset": {
            asset: row["matched"] for asset, row in report.by_asset.items()
        },
    }


# ── CLI ──────────────────────────────────────────────────────────────────────

def _parse_window(s: str) -> tuple[datetime, datetime]:
    if ":" not in s:
        raise SystemExit(
            "--window must be ISO_START:ISO_END (e.g. 2026-04-13:2026-05-04)"
        )
    start_s, end_s = s.split(":", 1)
    start = datetime.combine(date.fromisoformat(start_s), dtime.min, tzinfo=UTC)
    end = datetime.combine(date.fromisoformat(end_s), dtime.max, tzinfo=UTC)
    return start, end


def _build_lane(name: str) -> LaneAdapter:
    if name not in LANE_TABLE:
        raise SystemExit(
            f"unknown lane: {name!r}. choices={sorted(LANE_TABLE.keys())}"
        )
    return LANE_TABLE[name]()


def _default_universe(lane: str) -> tuple[str, ...]:
    if lane == "example_sma_cross":
        return EXAMPLE_UNIVERSE
    return EXAMPLE_UNIVERSE


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--ledger", required=True, type=Path,
                   help="path to a paper-trading ledger JSONL")
    p.add_argument("--lane", required=True,
                   help=f"lane name; choices={sorted(LANE_TABLE.keys())}")
    p.add_argument("--window", required=True,
                   help="ISO_START:ISO_END (e.g. 2026-05-01:2026-05-03)")
    p.add_argument("--accounts", nargs="+", required=True,
                   help="account YAML stems under arena/configs/")
    p.add_argument("--ledger-account", default=None,
                   help="filter ledger to this account_id (optional)")
    p.add_argument("--ledger-lane", default=None,
                   help="filter ledger to signals from accounts on this lane "
                        "(optional; defaults to --lane)")
    p.add_argument("--universe", nargs="+", default=None,
                   help="asset symbols (default: per-lane)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--mode", choices=("exact", "fast"), default="exact")
    p.add_argument("--allow-dirty", action="store_true")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--data-root", type=Path, default=REPO_ROOT / "data" / "market")
    p.add_argument("--config-dir", type=Path, default=REPO_ROOT / "arena" / "configs")
    p.add_argument("--tolerance-min", type=int, default=15,
                   help="match tolerance in minutes (default: 15)")
    p.add_argument("--max-miss-pct", type=float, default=5.0,
                   help="PASS if ledger-only count <= this %% of ledger total "
                        "(default: 5.0)")
    p.add_argument("--max-extra-pct", type=float, default=5.0,
                   help="PASS if arena-only count <= this %% of arena total "
                        "(default: 5.0)")
    p.add_argument("--out-md", type=Path, default=None,
                   help="markdown report path (default: plans/sweeps/parity_<...>.md)")
    p.add_argument("--out-json", type=Path, default=None,
                   help="json report path (default: data/benchmarks/parity_<...>.json)")
    return p.parse_args(list(argv))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    window_start, window_end = _parse_window(args.window)
    lane = _build_lane(args.lane)
    universe = tuple(args.universe) if args.universe else _default_universe(args.lane)
    ledger_lane = args.ledger_lane or args.lane

    print(f"[parity] reading ledger: {args.ledger}", flush=True)
    ledger_signals, startups = read_ledger_signals(
        args.ledger,
        window_start=window_start,
        window_end=window_end,
        ledger_account=args.ledger_account,
        ledger_lane=ledger_lane,
    )
    print(
        f"[parity] {len(ledger_signals)} signal_fired events in window "
        f"({len(startups)} startups seen)",
        flush=True,
    )

    # Manifest tracks the pin date + git sha so the parity report is
    # reproducible.
    pin_dir = REPO_ROOT / "arena" / "pinned"
    runner_path = Path(__file__).resolve()
    run_config = {
        "tool": "arena.parity",
        "lane": args.lane,
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "universe": list(universe),
        "accounts": list(args.accounts),
        "workers": args.workers,
        "mode": args.mode,
        "ledger": str(args.ledger),
        "ledger_account": args.ledger_account,
        "ledger_lane": ledger_lane,
        "tolerance_min": args.tolerance_min,
        "max_miss_pct": args.max_miss_pct,
        "max_extra_pct": args.max_extra_pct,
        "seed": args.seed,
    }
    manifest = open_manifest(
        runner_path=runner_path,
        run_config=run_config,
        pin_dir=pin_dir,
        pin_date=PIN_DATE,
        seed=args.seed,
        allow_dirty=args.allow_dirty,
    )

    arena_report = run_arena(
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
    closed = close_manifest(arena_report.manifest)
    arena_report = dataclasses.replace(arena_report, manifest=closed)

    tolerance = timedelta(minutes=args.tolerance_min)
    matched, ledger_only, arena_only, dir_dis = match_signals_to_candidates(
        ledger_signals, arena_report.candidates, tolerance=tolerance,
    )
    parity = assemble_report(
        lane=args.lane,
        window_start=window_start,
        window_end=window_end,
        ledger_path=args.ledger,
        ledger_signals=ledger_signals,
        candidates=arena_report.candidates,
        matched=matched,
        ledger_only=ledger_only,
        arena_only=arena_only,
        direction_disagreements=dir_dis,
        tolerance=tolerance,
        pass_max_miss_pct=args.max_miss_pct,
        pass_max_extra_pct=args.max_extra_pct,
    )

    sha = closed.git_sha
    window_tag = (
        f"{window_start.date().isoformat().replace('-', '')}_"
        f"{window_end.date().isoformat().replace('-', '')}"
    )
    stem = f"parity_{args.lane}_{window_tag}_{sha}"
    out_md = args.out_md or (REPO_ROOT / "plans" / "sweeps" / f"{stem}.md")
    out_json = args.out_json or (REPO_ROOT / "data" / "benchmarks" / f"{stem}.json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(parity, arena_report), encoding="utf-8")
    out_json.write_text(
        json.dumps(
            {
                "parity": report_to_json(parity),
                "manifest": manifest_to_dict(arena_report.manifest),
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    summary = {
        "verdict": parity.verdict,
        "lane": parity.lane,
        "ledger_signal_count": parity.ledger_signal_count,
        "arena_candidate_count": parity.arena_candidate_count,
        "matched_count": parity.matched_count,
        "ledger_only_count": parity.ledger_only_count,
        "arena_only_count": parity.arena_only_count,
        "direction_disagreements": parity.direction_disagreements,
        "fail_reasons": list(parity.fail_reasons),
        "markdown": str(out_md),
        "json": str(out_json),
    }
    print(json.dumps(summary, indent=2, default=str))
    return 0 if parity.verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
