# `arena/pinned/` — frozen strategy snapshots

## What this is for

When a lane consumes detector / filter / config code that you also
edit in your live trading repo, the arena can silently drift if the
live code is refactored. To prevent that, the arena hashes every
``*.py`` under ``arena/pinned/`` at run-start and embeds the SHA-256
in the manifest of every report.

## When to use it

You probably DON'T need to pin anything for a simple lane (like
``example_sma_cross.py``) because that lane is self-contained — its
logic lives entirely in ``arena/lanes/``.

You probably DO want to pin when:

- your live strategy uses a "feature detector" (e.g. swing detection,
  zone identification, regime classifier) that you're actively
  iterating on AND your lane consumes the same detector;
- you want a manifest entry that proves "this report was produced by
  detector code dated YYYY-MM-DD, sha256:abc...".

## How to pin

1. Copy the live strategy module(s) into ``arena/pinned/`` with a
   dated filename, e.g. ``my_zone_detector_20260601.py``.
2. Update ``PIN_DATE`` in ``__init__.py`` to today's date.
3. Update your lane's import to point at the pinned copy:

```python
from arena.pinned.my_zone_detector_20260601 import detect_zones
```

4. Run a parity check to confirm numbers match (within data drift):

```
python -m arena.parity --ledger your_ledger.jsonl --lane your_lane ...
```

## How to repin

When the live code changes meaningfully:

1. Drop a new dated copy alongside the old (e.g.
   ``my_zone_detector_20260715.py``).
2. Update ``PIN_DATE`` and the lane import.
3. The old file stays for reproducibility of historical reports.
