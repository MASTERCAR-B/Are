"""Run manifest — git SHA, dataset hashes, run-config hash, seed.

Embedded in every JSON / HTML / Markdown output so a future reader can
reproduce the run byte-for-byte (provided the pinned strategy code,
input CSVs, and config hash all match).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class DirtyTreeError(RuntimeError):
    """Raised when the working tree has uncommitted changes and `--allow-dirty` is not set."""


@dataclass(frozen=True)
class Manifest:
    git_sha: str
    git_clean: bool
    runner_path: str
    run_config_hash: str
    started_at: str
    ended_at: str | None
    seed: int
    pin_date: str
    pin_files: dict[str, str]  # filename -> sha256
    dataset_versions: dict[str, str] = field(default_factory=dict)  # "BTC/15m" -> sha256
    schema_version: str = "arena-manifest-v1"


def _git_short_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "no-git"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "no-git"


def _git_is_clean() -> bool:
    try:
        out = subprocess.check_output(
            ["git", "status", "--porcelain"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip() == ""
    except (subprocess.CalledProcessError, FileNotFoundError):
        return True  # no git => treat as clean for the purposes of the gate


def _hash_file(path: Path, *, chunk: int = 65536) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _hash_run_config(config: dict[str, Any]) -> str:
    canonical = json.dumps(config, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def open_manifest(
    *,
    runner_path: Path,
    run_config: dict[str, Any],
    pin_dir: Path,
    pin_date: str,
    seed: int,
    allow_dirty: bool,
    dataset_files: dict[str, Path] | None = None,
) -> Manifest:
    """Open a manifest at run-start. Raises if dirty + not allowed."""

    git_clean = _git_is_clean()
    if not git_clean and not allow_dirty:
        raise DirtyTreeError(
            "working tree is dirty; pass --allow-dirty to proceed"
        )

    pin_files: dict[str, str] = {}
    if pin_dir.exists():
        for path in sorted(pin_dir.glob("*.py")):
            if path.name == "__init__.py":
                continue
            pin_files[path.name] = "sha256:" + _hash_file(path)

    dataset_versions: dict[str, str] = {}
    for key, path in (dataset_files or {}).items():
        dataset_versions[key] = "sha256:" + _hash_file(path)

    return Manifest(
        git_sha=_git_short_sha(),
        git_clean=git_clean,
        runner_path=str(runner_path),
        run_config_hash=_hash_run_config(run_config),
        started_at=datetime.now(UTC).isoformat(),
        ended_at=None,
        seed=seed,
        pin_date=pin_date,
        pin_files=pin_files,
        dataset_versions=dataset_versions,
    )


def close_manifest(manifest: Manifest) -> Manifest:
    """Stamp the ended_at timestamp on a copy of the manifest."""

    return Manifest(
        git_sha=manifest.git_sha,
        git_clean=manifest.git_clean,
        runner_path=manifest.runner_path,
        run_config_hash=manifest.run_config_hash,
        started_at=manifest.started_at,
        ended_at=datetime.now(UTC).isoformat(),
        seed=manifest.seed,
        pin_date=manifest.pin_date,
        pin_files=manifest.pin_files,
        dataset_versions=manifest.dataset_versions,
    )


def manifest_to_dict(manifest: Manifest) -> dict[str, Any]:
    return asdict(manifest)
