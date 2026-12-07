"""Carry the token and the data over when a new build is extracted into a new folder.

Seen 7 Dec 2026: each new zip was extracted into a new folder (QuantumEdge-AI-latest-<date>-<name>),
the old folder deleted, and .env copied in by hand a few minutes after the app had started. Until then
the app said "no DhanHQ token", and the morning's recording was lost with the old folder.

Now, for an app folder named QuantumEdge-AI-*:
- no .env: the newest sibling QuantumEdge-AI-* folder's .env is copied in (same PC, same user);
- data lives in one folder beside the builds, <parent>/QuantumEdge-data, kept across versions.
  The first time, the newest sibling's data folder is moved there (a rename on the same drive, so
  instant); if the recorder still has files open the move fails and nothing changes.
Never deletes anything.
"""
from __future__ import annotations

import shutil
from pathlib import Path

PREFIX = "QuantumEdge-AI"
SHARED = "QuantumEdge-data"


def is_build_folder(app_root: Path) -> bool:
    return Path(app_root).name.startswith(PREFIX)


def shared_data(app_root: Path) -> Path:
    return Path(app_root).parent / SHARED


def _siblings(app_root: Path) -> list[Path]:
    app_root = Path(app_root)
    try:
        xs = [d for d in app_root.parent.iterdir()
              if d.is_dir() and d.resolve() != app_root.resolve() and d.name.startswith(PREFIX) and (d / "BUILD_INFO.json").exists()]
    except OSError:
        return []
    return sorted(xs, key=lambda d: d.stat().st_mtime, reverse=True)


def carry_over(app_root: Path) -> list[str]:
    """Returns what it did, in plain words (empty when nothing was needed)."""
    app_root = Path(app_root)
    done: list[str] = []
    if not is_build_folder(app_root):
        return done
    sibs = _siblings(app_root)
    env = app_root / ".env"
    if not env.exists():
        for s in sibs:
            if (s / ".env").is_file():
                try:
                    shutil.copy2(s / ".env", env)
                    done.append(f"Copied .env from {s.name}")
                except OSError as e:
                    done.append(f"Could not copy .env from {s.name} ({type(e).__name__})")
                break
    shared = shared_data(app_root)
    if not shared.exists() and not (app_root / "data" / "sessions").is_dir():
        for s in sibs:
            d = s / "data"
            if (d / "sessions").is_dir():
                try:
                    d.rename(shared)
                    done.append(f"Moved the data folder from {s.name} to {SHARED}")
                except OSError as e:
                    done.append(f"Could not move the data folder from {s.name} ({type(e).__name__}); "
                                "close the old app and recorder, then start this one again")
                break
    return done


def previous_data(app_root: Path) -> Path | None:
    """The newest earlier build's data folder that holds sessions (used when the move above could not
    happen, e.g. its recorder is still writing: the new app then follows that recorder instead of
    starting a second one)."""
    for s in _siblings(Path(app_root)):
        if (s / "data" / "sessions").is_dir():
            return s / "data"
    return None
