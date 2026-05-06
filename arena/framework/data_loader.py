"""Vendored CSV candle loader for arena simulations.

Pinned snapshot of ``src/backtest/data_loader.py``. Pin date: 2026-05-06.

Reads OHLCV candles from local CSVs under ``data/market/<ASSET>/<TF>.csv``.
The arena framework uses this to load the same files the production live
runner uses, ensuring data parity at the I/O boundary.

Repin step: copy ``CsvCandleLoader`` and ``parse_candle_timestamp`` from
the source file. Funding-rate helpers (``FundingRateSeries``, ``load_funding``)
are intentionally omitted — the arena does not currently surface funding-aware
features. Add them here if a lane needs funding data.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable

from arena.models import Candle


@dataclass(frozen=True)
class CsvCandleLoader:
    """Load OHLCV candles from local CSV files."""

    timestamp_column: str = "timestamp"
    open_column: str = "open"
    high_column: str = "high"
    low_column: str = "low"
    close_column: str = "close"
    volume_column: str = "volume"

    def load_file(self, path: str | Path) -> list[Candle]:
        file_path = Path(path)
        with file_path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            candles = [self._parse_row(row) for row in reader]
        candles.sort(key=lambda candle: candle.timestamp)
        return candles

    def load_asset_timeframes(
        self,
        root: str | Path,
        *,
        asset: str,
        timeframes: Iterable[str] = ("1D", "4H", "15m"),
        optional_timeframes: Iterable[str] = ("1H", "5m"),
    ) -> dict[str, list[Candle]]:
        """Load one candle list per requested timeframe.

        ``timeframes`` are required — a missing CSV raises ``FileNotFoundError``
        via :meth:`load_file`. ``optional_timeframes`` are auto-detected: if the
        CSV exists on disk it is loaded and keyed into the result, otherwise it
        is silently skipped.
        """
        asset_root = Path(root) / asset
        result: dict[str, list[Candle]] = {}
        for timeframe in timeframes:
            result[timeframe] = self.load_file(asset_root / f"{timeframe}.csv")
        for timeframe in optional_timeframes:
            if timeframe in result:
                continue
            candidate = asset_root / f"{timeframe}.csv"
            if candidate.exists():
                result[timeframe] = self.load_file(candidate)
        return result

    def _parse_row(self, row: dict[str, str]) -> Candle:
        return Candle(
            timestamp=parse_candle_timestamp(row[self.timestamp_column]),
            open=float(row[self.open_column]),
            high=float(row[self.high_column]),
            low=float(row[self.low_column]),
            close=float(row[self.close_column]),
            volume=float(row[self.volume_column]),
        )


def parse_candle_timestamp(raw: str) -> datetime:
    value = raw.strip()
    if value.isdigit():
        integer = int(value)
        if integer > 10_000_000_000:
            return datetime.fromtimestamp(integer / 1000, tz=UTC)
        return datetime.fromtimestamp(integer, tz=UTC)

    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
