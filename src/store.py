"""Persistent, mutable state: the route network, the bus roster, and settings.

``config.py`` holds *defaults*. This module holds the *current* values, stored
as JSON under ``DATA_DIR``, so an admin can change them at runtime and have the
change survive a restart. On first use the values come from ``config.py``.

Why JSON files rather than more CSVs: these are small, nested, hand-editable
documents that change far less often than the GPS log. They are still plain
files, so the project keeps its "no database required" property.

Concurrency
    Reads are cached on ``(mtime, size)``. Writes go to a temp file in the same
    directory and are then ``os.replace``d, which is atomic on POSIX -- a reader
    sees either the old file or the new one, never a half-written one. This
    matters because the API may run multiple uvicorn workers.

Durability
    On a platform with an ephemeral filesystem (Render's free plan) these files
    are lost on redeploy. Mount a disk and point ``DATA_DIR`` at it.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from typing import Any  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DATA_DIR", BASE_DIR / "data")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

ROUTES_FILE = DATA_DIR / "routes.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
ADMIN_FILE = DATA_DIR / "admin.json"

_LOCK = threading.Lock()
_CACHE: dict[str, tuple[tuple[float, int], Any]] = {}


def _defaults() -> tuple[list[dict], list[dict], dict[str, Any]]:
    """Seed values from config.py.

    Imported lazily: config imports this module, so importing config at module
    scope here would be circular.
    """
    from src import config

    return config.DEFAULT_ROUTES, config.DEFAULT_BUSES, config.DEFAULT_SETTINGS


# --------------------------------------------------------------------------
# Low-level helpers
# --------------------------------------------------------------------------
def _stat_key(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime, st.st_size)


def _read_json(path: Path) -> Any:
    """Read and cache a JSON file; return ``None`` if absent or corrupt."""
    key = _stat_key(path)
    if key is None:
        _CACHE.pop(str(path), None)
        return None

    hit = _CACHE.get(str(path))
    if hit is not None and hit[0] == key:
        return hit[1]

    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None

    _CACHE[str(path)] = (key, data)
    return data


def write_json(path: Path, data: Any) -> None:
    """Atomically write ``data`` as pretty-printed JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        # Temp file in the same directory: os.replace cannot cross filesystems.
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        _CACHE[str(path)] = (_stat_key(path), data)


def invalidate_cache() -> None:
    _CACHE.clear()


def write_csv(frame, path: Path) -> None:
    """Atomically write a DataFrame to CSV.

    Direct ``to_csv`` truncates the file before writing, so a reader that
    touches it mid-write sees an empty or partial file. Writing to a temp file
    and renaming avoids that.
    """
    import pandas as pd  # local import: keeps store importable without pandas

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".csv")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                (frame if frame is not None else pd.DataFrame()).to_csv(fh, index=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


# --------------------------------------------------------------------------
# Routes + bus roster
# --------------------------------------------------------------------------
def load_network() -> dict[str, Any]:
    """``{"version": 1, "routes": [...], "buses": [...]}``.

    Falls back to the config defaults when no file exists yet.
    """
    data = _read_json(ROUTES_FILE)
    if not isinstance(data, dict) or "routes" not in data:
        default_routes, default_buses, _ = _defaults()
        return {"version": 1, "routes": list(default_routes), "buses": list(default_buses)}

    data.setdefault("version", 1)
    data.setdefault("routes", [])
    data.setdefault("buses", [])
    return data


def save_network(network: dict[str, Any]) -> None:
    network.setdefault("version", 1)
    write_json(ROUTES_FILE, network)


def load_routes() -> list[dict[str, Any]]:
    return list(load_network().get("routes", []))


def save_routes(routes: list[dict[str, Any]]) -> None:
    network = load_network()
    network["routes"] = routes
    save_network(network)


def load_buses() -> list[dict[str, Any]]:
    return list(load_network().get("buses", []))


def save_buses(buses: list[dict[str, Any]]) -> None:
    network = load_network()
    network["buses"] = buses
    save_network(network)


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
def load_settings() -> dict[str, Any]:
    """Current settings, with config defaults merged underneath.

    Defaults are merged on every read so a setting newly added in code appears
    even in a settings.json written by an older version.
    """
    _, _, defaults = _defaults()
    merged = dict(defaults)
    stored = _read_json(SETTINGS_FILE)
    if isinstance(stored, dict):
        # Ignore unknown keys: they cannot override what the code expects.
        merged.update({k: v for k, v in stored.items() if k in defaults})
    return merged


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    _, _, defaults = _defaults()
    current = load_settings()
    current.update({k: v for k, v in patch.items() if k in defaults})
    write_json(SETTINGS_FILE, current)
    return current


# --------------------------------------------------------------------------
# Admin credentials
# --------------------------------------------------------------------------
def load_admin() -> dict[str, Any]:
    """Admin credential state, or ``{}`` if it has never been initialised.

    Deliberately does *not* seed itself: that job belongs to
    :mod:`src.security`, which owns the hashing policy. Keeping the policy in
    one place avoids a circular import (security imports store).
    """
    data = _read_json(ADMIN_FILE)
    return data if isinstance(data, dict) else {}


def save_admin(state: dict[str, Any]) -> None:
    write_json(ADMIN_FILE, state)
    # The file holds a password hash: keep other local users out of it.
    try:
        os.chmod(ADMIN_FILE, 0o600)
    except OSError:
        pass  # non-POSIX filesystem, or not the owner -- not worth failing over


def reset_to_defaults() -> None:
    """Delete the JSON files so config defaults take over again."""
    for path in (ROUTES_FILE, SETTINGS_FILE):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    invalidate_cache()
