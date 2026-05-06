"""Self-contained HTML report.

Single-file output. Inline CSS, inline SVG charts. No external CDN
deps so the report opens correctly offline.

Sections:
  1. Header (lane, window, mode, runtime, manifest)
  2. Verdict table per account
  3. Per-day equity curve per account (SVG)
  4. Reject-reason histogram (SVG horizontal bars)
  5. Per-asset trade breakdown (table)
  6. Run manifest (collapsible)
"""

from __future__ import annotations

import html
from dataclasses import asdict
from typing import Sequence

from arena.framework.metrics import AccountVerdict, DailyEquityRow
from arena.framework.runner import AccountResult, ArenaRunReport


# Colors picked for legibility, not branding. Pure CSS, no logo.
_BG = "#0f1115"
_FG = "#e7e9ee"
_FG_MUTED = "#9aa0aa"
_ACCENT = "#7cc4ff"
_GOOD = "#4caf50"
_BAD = "#ef5350"
_NEUTRAL = "#b08bd0"
_GRID = "#1f232b"
_DD_CAP_COLOR = "#ef5350"


def _esc(s: object) -> str:
    return html.escape(str(s), quote=True)


def _fmt_usd(x: float) -> str:
    sign = "+" if x >= 0 else "-"
    return f"{sign}${abs(x):,.0f}"


def _fmt_pct(x: float) -> str:
    sign = "+" if x >= 0 else ""
    return f"{sign}{x:.2f}%"


def _verdict_badge(outcome: str) -> str:
    color = {"BREACH": _BAD, "PASS": _GOOD, "TIMEOUT": _NEUTRAL}.get(outcome, _FG_MUTED)
    return (
        f'<span style="background:{color};color:white;padding:2px 8px;'
        f'border-radius:4px;font-weight:600;font-size:11px;">{_esc(outcome)}</span>'
    )


def _equity_svg(verdict: AccountVerdict, *, width: int = 760, height: int = 220) -> str:
    """Per-day equity curve. Two lines: balance (cyan) + peak (muted).
    Red dashed line = peak - dd_cap_usd. Shading below it to flag breach zone.
    Markers on breach_day / pass_day.
    """
    rows: Sequence[DailyEquityRow] = verdict.daily
    if not rows:
        return f'<div style="color:{_FG_MUTED};">no daily data</div>'

    pad_l, pad_r, pad_t, pad_b = 60, 20, 20, 36
    chart_w = width - pad_l - pad_r
    chart_h = height - pad_t - pad_b
    n = len(rows)

    balances = [r.balance_eod for r in rows]
    peaks = [r.peak_eod for r in rows]
    breach_lines = [r.peak_eod - verdict.dd_cap_usd for r in rows]

    y_min = min(min(balances), min(breach_lines)) - 50
    y_max = max(max(balances), max(peaks)) + 50
    if y_max <= y_min:
        y_max = y_min + 1

    def x(i: int) -> float:
        if n == 1:
            return pad_l + chart_w / 2
        return pad_l + (i / (n - 1)) * chart_w

    def y(v: float) -> float:
        return pad_t + (1.0 - (v - y_min) / (y_max - y_min)) * chart_h

    def poly(values: Sequence[float]) -> str:
        return " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values))

    parts: list[str] = []
    parts.append(
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'xmlns="http://www.w3.org/2000/svg" style="background:#13161c;border-radius:6px;">'
    )
    # Initial-balance baseline
    init_y = y(verdict.initial_balance)
    parts.append(
        f'<line x1="{pad_l}" y1="{init_y:.1f}" x2="{pad_l + chart_w}" y2="{init_y:.1f}" '
        f'stroke="{_GRID}" stroke-dasharray="3 3" />'
    )
    parts.append(
        f'<text x="{pad_l - 6}" y="{init_y + 4:.1f}" fill="{_FG_MUTED}" '
        f'font-size="10" text-anchor="end" font-family="monospace">init</text>'
    )

    # Breach-line (peak − dd_cap) red dashed
    parts.append(
        f'<polyline points="{poly(breach_lines)}" fill="none" '
        f'stroke="{_DD_CAP_COLOR}" stroke-width="1" stroke-dasharray="4 3" />'
    )

    # Peak (faded)
    parts.append(
        f'<polyline points="{poly(peaks)}" fill="none" '
        f'stroke="{_FG_MUTED}" stroke-width="1" />'
    )
    # Balance (accent, bold)
    parts.append(
        f'<polyline points="{poly(balances)}" fill="none" '
        f'stroke="{_ACCENT}" stroke-width="2" />'
    )

    # Markers
    for i, r in enumerate(rows):
        if verdict.breach_day is not None and r.day == verdict.breach_day:
            parts.append(
                f'<circle cx="{x(i):.1f}" cy="{y(r.balance_eod):.1f}" r="5" '
                f'fill="{_BAD}" stroke="white" stroke-width="1" />'
            )
        if verdict.pass_day is not None and r.day == verdict.pass_day:
            parts.append(
                f'<circle cx="{x(i):.1f}" cy="{y(r.balance_eod):.1f}" r="5" '
                f'fill="{_GOOD}" stroke="white" stroke-width="1" />'
            )

    # Y-axis labels (3 ticks)
    for frac, label_v in [(0.0, y_max), (0.5, (y_max + y_min) / 2), (1.0, y_min)]:
        ty = pad_t + frac * chart_h
        parts.append(
            f'<text x="{pad_l - 6}" y="{ty + 4:.1f}" fill="{_FG_MUTED}" '
            f'font-size="10" text-anchor="end" font-family="monospace">${label_v:,.0f}</text>'
        )

    # X-axis labels (first/last day)
    parts.append(
        f'<text x="{pad_l}" y="{height - 16}" fill="{_FG_MUTED}" '
        f'font-size="10" font-family="monospace">{rows[0].day.isoformat()}</text>'
    )
    parts.append(
        f'<text x="{width - pad_r}" y="{height - 16}" fill="{_FG_MUTED}" '
        f'font-size="10" font-family="monospace" text-anchor="end">'
        f'{rows[-1].day.isoformat()}</text>'
    )

    # Legend
    parts.append(
        f'<g transform="translate({pad_l + 8},{pad_t + 12})">'
        f'<rect width="9" height="9" fill="{_ACCENT}" /><text x="14" y="9" fill="{_FG_MUTED}" font-size="10" font-family="monospace">balance EOD</text>'
        f'<rect x="100" width="9" height="9" fill="{_FG_MUTED}" /><text x="114" y="9" fill="{_FG_MUTED}" font-size="10" font-family="monospace">peak EOD</text>'
        f'<rect x="180" width="9" height="9" fill="{_DD_CAP_COLOR}" /><text x="194" y="9" fill="{_FG_MUTED}" font-size="10" font-family="monospace">peak − DD cap</text>'
        f'</g>'
    )

    parts.append("</svg>")
    return "".join(parts)


def _reject_reasons_svg(reasons: dict[str, int], *, width: int = 600, row_h: int = 22) -> str:
    items = sorted(reasons.items(), key=lambda kv: -kv[1])
    if not items:
        return f'<div style="color:{_FG_MUTED};">no rejections</div>'
    height = len(items) * row_h + 12
    pad_l = 240
    bar_w = width - pad_l - 80
    max_v = max(v for _, v in items)
    parts = [
        f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        'xmlns="http://www.w3.org/2000/svg" style="background:#13161c;border-radius:6px;">'
    ]
    for i, (label, count) in enumerate(items):
        ty = 6 + i * row_h
        bar_len = (count / max_v) * bar_w
        parts.append(
            f'<text x="{pad_l - 6}" y="{ty + 14}" fill="{_FG_MUTED}" '
            f'font-size="11" text-anchor="end" font-family="monospace">{_esc(label)}</text>'
        )
        parts.append(
            f'<rect x="{pad_l}" y="{ty + 4}" width="{bar_len:.1f}" height="14" fill="{_ACCENT}" />'
        )
        parts.append(
            f'<text x="{pad_l + bar_len + 6:.1f}" y="{ty + 14}" fill="{_FG}" '
            f'font-size="11" font-family="monospace">{count}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _per_asset_table(per_asset_rows: Sequence[dict]) -> str:
    if not per_asset_rows:
        return f'<div style="color:{_FG_MUTED};">no accepted trades</div>'
    body_rows = []
    for r in per_asset_rows:
        body_rows.append(
            "<tr>"
            f'<td>{_esc(r["asset"])}</td>'
            f'<td style="text-align:right;">{r["trades"]}</td>'
            f'<td style="text-align:right;">{r["wins"]}/{r["losses"]}</td>'
            f'<td style="text-align:right;">{r["wr"]*100:.1f}%</td>'
            f'<td style="text-align:right;">{r["pf"]:.2f}</td>'
            f'<td style="text-align:right;">{r["avg_r"]:+.3f}</td>'
            f'<td style="text-align:right;">{r["cum_r"]:+.2f}</td>'
            f'<td style="text-align:right;">{_fmt_usd(r["pnl_usd"])}</td>'
            "</tr>"
        )
    return (
        '<table class="data">'
        "<thead><tr>"
        "<th>asset</th><th>trades</th><th>W/L</th><th>WR</th>"
        "<th>PF</th><th>avg R</th><th>cum R</th><th>PnL</th>"
        "</tr></thead>"
        f'<tbody>{"".join(body_rows)}</tbody>'
        "</table>"
    )


def _daily_table(rows: Sequence[DailyEquityRow], dd_cap_usd: float) -> str:
    body = []
    for r in rows:
        cls = "row-breach" if r.breach else ""
        body.append(
            f'<tr class="{cls}">'
            f'<td>{r.day.isoformat()}</td>'
            f'<td style="text-align:right;">{r.n_trades}</td>'
            f'<td style="text-align:right;">{_fmt_usd(r.pnl_usd)}</td>'
            f'<td style="text-align:right;">{r.r_total:+.2f}R</td>'
            f'<td style="text-align:right;">${r.balance_eod:,.0f}</td>'
            f'<td style="text-align:right;">${r.peak_eod:,.0f}</td>'
            f'<td style="text-align:right;">${r.dd_usd:,.0f}</td>'
            f'<td style="text-align:right;">{r.dd_pct:.2f}%</td>'
            f'<td>{"BREACH" if r.breach else ""}</td>'
            "</tr>"
        )
    return (
        '<table class="data">'
        "<thead><tr>"
        "<th>day</th><th>trades</th><th>pnl</th><th>R</th>"
        "<th>balance EOD</th><th>peak EOD</th><th>DD $</th><th>DD %</th>"
        "<th></th>"
        "</tr></thead>"
        f'<tbody>{"".join(body)}</tbody>'
        "</table>"
    )


def _account_section(result: AccountResult) -> str:
    v = result.verdict
    s = result.summary
    return f"""
    <section class="account">
      <h2>{_esc(v.account)} {_verdict_badge(v.outcome)}</h2>
      <div class="kv">
        <span><label>initial</label><span>${v.initial_balance:,.0f}</span></span>
        <span><label>DD cap</label><span>${v.dd_cap_usd:,.0f} ({v.dd_cap_usd/v.initial_balance*100:.1f}%)</span></span>
        <span><label>profit target</label><span>{f"${v.profit_target_usd:,.0f}" if v.profit_target_usd is not None else "—"}</span></span>
        <span><label>final PnL</label><span>{_fmt_usd(v.final_pnl_usd)} ({_fmt_pct(v.final_pnl_pct)})</span></span>
        <span><label>max DD</label><span>${v.max_dd_usd:,.0f} ({v.max_dd_pct:.2f}%)</span></span>
        <span><label>days active</label><span>{v.days_active}</span></span>
        <span><label>breach day</label><span>{v.breach_day or "—"}</span></span>
        <span><label>pass day</label><span>{v.pass_day or "—"}</span></span>
      </div>
      <div class="kv">
        <span><label>accepted</label><span>{s.accepted}</span></span>
        <span><label>rejected</label><span>{s.rejected}</span></span>
        <span><label>WR</label><span>{s.win_rate*100:.1f}%</span></span>
        <span><label>PF</label><span>{s.profit_factor:.2f}</span></span>
        <span><label>avg R</label><span>{s.avg_r:+.3f}</span></span>
        <span><label>cum R</label><span>{s.cumulative_r:+.2f}</span></span>
      </div>

      <h3>Equity curve</h3>
      {_equity_svg(v)}

      <h3>Per-day equity</h3>
      {_daily_table(v.daily, v.dd_cap_usd)}

      <h3>Reject reasons</h3>
      {_reject_reasons_svg(s.reasons)}

      <h3>Per-asset breakdown (accepted only)</h3>
      {_per_asset_table(result.per_asset)}
    </section>
    """


def render_html_report(report: ArenaRunReport) -> str:
    raw = report.raw_stats
    universe = ", ".join(report.universe)

    accounts_html = "\n".join(_account_section(a) for a in report.accounts)
    manifest_dict = asdict(report.manifest)
    manifest_lines = []
    for k, v in manifest_dict.items():
        if isinstance(v, dict):
            inner = "\n".join(f"  {kk}: {vv}" for kk, vv in v.items())
            manifest_lines.append(f"{k}:\n{inner}")
        else:
            manifest_lines.append(f"{k}: {v}")
    manifest_text = "\n".join(manifest_lines)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Arena {_esc(report.lane)} {report.window_start.date()}-{report.window_end.date()}</title>
<style>
  :root {{
    --bg: {_BG};
    --fg: {_FG};
    --muted: {_FG_MUTED};
    --accent: {_ACCENT};
    --grid: {_GRID};
    --good: {_GOOD};
    --bad: {_BAD};
  }}
  body {{ background: var(--bg); color: var(--fg); font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; margin: 0; padding: 32px 48px; }}
  h1 {{ margin: 0 0 4px 0; font-size: 22px; }}
  h2 {{ margin: 32px 0 12px 0; font-size: 18px; border-bottom: 1px solid var(--grid); padding-bottom: 6px; }}
  h3 {{ margin: 20px 0 8px 0; font-size: 14px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }}
  .meta {{ color: var(--muted); font-family: monospace; font-size: 12px; line-height: 1.6; margin-bottom: 24px; }}
  .meta b {{ color: var(--fg); }}
  .kv {{ display: flex; flex-wrap: wrap; gap: 8px 24px; margin: 12px 0; font-family: monospace; font-size: 12px; }}
  .kv > span {{ display: flex; flex-direction: column; }}
  .kv label {{ color: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: 0.05em; }}
  .kv > span > span {{ color: var(--fg); }}
  .data {{ border-collapse: collapse; font-family: monospace; font-size: 12px; margin: 8px 0; }}
  .data th {{ text-align: left; padding: 6px 12px; border-bottom: 1px solid var(--grid); color: var(--muted); font-weight: 500; text-transform: uppercase; font-size: 10px; letter-spacing: 0.05em; }}
  .data td {{ padding: 4px 12px; border-bottom: 1px solid #181b21; }}
  .data tr.row-breach td {{ background: rgba(239, 83, 80, 0.08); }}
  details {{ margin-top: 32px; }}
  details summary {{ cursor: pointer; color: var(--muted); font-family: monospace; font-size: 12px; }}
  details pre {{ background: #13161c; padding: 16px; border-radius: 6px; color: var(--muted); font-size: 11px; overflow-x: auto; }}
  .verdict-summary {{ background: #13161c; padding: 16px; border-radius: 6px; margin: 16px 0; }}
  .verdict-summary table {{ width: 100%; }}
</style>
</head>
<body>
  <h1>Arena · {_esc(report.lane)}</h1>
  <div class="meta">
    <b>window</b> {report.window_start.isoformat()} → {report.window_end.isoformat()}
    &nbsp;&nbsp; <b>universe</b> {_esc(universe)}
    &nbsp;&nbsp; <b>mode</b> {_esc(report.mode)}
    &nbsp;&nbsp; <b>workers</b> {report.workers}
    &nbsp;&nbsp; <b>elapsed</b> {report.elapsed_seconds:.1f}s
    <br/>
    <b>git</b> {_esc(report.manifest.git_sha)} ({"clean" if report.manifest.git_clean else "DIRTY"})
    &nbsp;&nbsp; <b>pin</b> {_esc(report.manifest.pin_date)}
    &nbsp;&nbsp; <b>config hash</b> {_esc(report.manifest.run_config_hash[:18])}…
  </div>

  <section class="verdict-summary">
    <h3>Verdict</h3>
    <table class="data" style="width:100%;">
      <thead><tr>
        <th>account</th><th>outcome</th><th>breach day</th><th>pass day</th>
        <th>days</th><th>final $</th><th>final %</th><th>max DD $</th><th>max DD %</th>
      </tr></thead>
      <tbody>
        {''.join(
          f'<tr><td>{_esc(a.verdict.account)}</td>'
          f'<td>{_verdict_badge(a.verdict.outcome)}</td>'
          f'<td>{a.verdict.breach_day or "—"}</td>'
          f'<td>{a.verdict.pass_day or "—"}</td>'
          f'<td style="text-align:right;">{a.verdict.days_active}</td>'
          f'<td style="text-align:right;">{_fmt_usd(a.verdict.final_pnl_usd)}</td>'
          f'<td style="text-align:right;">{_fmt_pct(a.verdict.final_pnl_pct)}</td>'
          f'<td style="text-align:right;">${a.verdict.max_dd_usd:,.0f}</td>'
          f'<td style="text-align:right;">{a.verdict.max_dd_pct:.2f}%</td></tr>'
          for a in report.accounts
        )}
      </tbody>
    </table>
  </section>

  <section>
    <h2>Raw candidate stream</h2>
    <div class="kv">
      <span><label>candidates</label><span>{raw.n_candidates:,}</span></span>
      <span><label>WR</label><span>{raw.wr*100:.1f}%</span></span>
      <span><label>PF</label><span>{raw.pf:.2f}</span></span>
      <span><label>avg R</label><span>{raw.avg_r:+.3f}</span></span>
      <span><label>cum R</label><span>{raw.cum_r:+.1f}</span></span>
    </div>
    <div class="kv">
      <span><label>by direction</label><span>{_esc(raw.by_direction)}</span></span>
    </div>
    <div class="kv">
      <span><label>by asset</label><span>{_esc(raw.by_asset)}</span></span>
    </div>
  </section>

  {accounts_html}

  <details>
    <summary>Run manifest</summary>
    <pre>{_esc(manifest_text)}</pre>
  </details>
</body>
</html>
"""
