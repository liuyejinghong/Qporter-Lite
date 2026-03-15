from __future__ import annotations

from pathlib import Path


def find_latest_artifact(directory: Path) -> Path | None:
    if not directory.exists():
        return None
    candidates = sorted(
        (path for path in directory.glob("*.json") if path.is_file()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def describe_latest_artifact(directory: Path) -> str:
    if not directory.exists():
        return "directory missing"
    latest = find_latest_artifact(directory)
    if latest is None:
        return "none yet"
    return f"latest={latest.name}"
