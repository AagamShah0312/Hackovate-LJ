"""Timetable builder and optimiser.

There are two schedules in this project:

**Original (baseline)** -- the naive timetable an operator writes without
looking at any data: the same headway, all day, on every route. It is generated
into ``data/original_schedule.csv`` (the file shipped in the repo was an empty
header row, which is why the dashboard always said "not available").

**Optimised** -- the same routes and stops, but the headway breathes with
demand. For each route and each hour of service we take the predicted demand
from :mod:`src.model` and scale the baseline headway by how busy that hour is
relative to the route's own average::

    headway(hour) = clamp(base_headway * route_avg_demand / demand(hour),
                          min_headway, max_headway)

Busy hour -> demand above average -> shorter headway -> more buses, less
crowding. Quiet hour -> demand below average -> longer headway -> the same
fleet covers the day instead of idling. The clamps stop the optimiser from
producing an absurd 30-second headway at a spike or a 6-hour gap at 3am.

**Be aware of one honest trade-off.** Because headway is inversely proportional
to demand, cutting the peak headway in half buys more trips than lengthening
the off-peak headway saves (Jensen's inequality). The optimised timetable on
the sample data therefore runs ~28% *more* trips than the flat one: it buys
shorter waits at the cost of more bus-hours, and utilisation *falls*. That is a
real operating decision, not a bug. Raise ``max_headway_min`` if you want the
optimiser to claw those trips back; lower ``min_headway_min`` to let it chase
peaks harder.

All the knobs come from :func:`src.config.settings`, not from module constants,
so an admin can retune the timetable at runtime.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from src import config, data_access, model  # noqa: E402


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def reference_date() -> date:
    """The service day timetables are written against.

    Uses the day the ticket data starts on so generated files are stable;
    falls back to today when there is no ticket data yet.
    """
    tickets = data_access.load_tickets()
    if not tickets.empty:
        return tickets["Timestamp"].min().date()
    return datetime.now().date()


def _clamp_headway(minutes: float, s: dict) -> int:
    """Clamp a headway into the operator's configured bounds."""
    return int(max(s["min_headway_min"], min(s["max_headway_min"], round(minutes))))


def _build_trips(route_id: int, hour_headways: dict[int, int], day: date, s: dict) -> list[dict]:
    """Expand per-hour headways into individual trips and stop times."""
    stops = config.stops_for(route_id)
    if not stops:
        return []

    start_hour = int(s["service_start_hour"])
    end_hour = int(s["service_end_hour"])
    stop_travel = int(s["stop_travel_min"])

    rows: list[dict] = []
    trip_no = 0
    for hour in range(start_hour, end_hour):
        headway = _clamp_headway(hour_headways.get(hour, s["base_headway_min"]), s)
        demand = model.predict(route_id, hour)
        for minute in range(0, 60, headway):
            trip_no += 1
            depart = datetime(day.year, day.month, day.day, hour, minute)
            for order, stop in enumerate(stops):
                rows.append(
                    {
                        "route_id": route_id,
                        "trip_id": f"R{route_id}T{trip_no:03d}",
                        "stop_id": stop["stop_id"],
                        "stop_name": stop["stop_name"],
                        "scheduled_time": depart + timedelta(minutes=order * stop_travel),
                        "headway_min": headway,
                        "predicted_demand": round(demand, 2),
                    }
                )
    return rows


def _as_frame(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return data_access._empty(data_access.SCHEDULE_COLUMNS)
    return pd.DataFrame(rows, columns=data_access.SCHEDULE_COLUMNS)


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------
def build_baseline_schedule(day: date | None = None) -> pd.DataFrame:
    """Flat ``base_headway_min`` headway on every route, all day."""
    s = config.settings()
    day = day or reference_date()

    base = s["base_headway_min"]
    hours = range(int(s["service_start_hour"]), int(s["service_end_hour"]))

    rows: list[dict] = []
    for route_id in config.route_ids():
        rows.extend(_build_trips(route_id, {h: base for h in hours}, day, s))
    return _as_frame(rows)


def build_optimized_schedule(day: date | None = None, lookup: pd.DataFrame | None = None) -> pd.DataFrame:
    """Demand-aware headways derived from the model's hourly predictions."""
    s = config.settings()
    day = day or reference_date()
    if lookup is None:
        lookup = data_access.load_pred_lookup()

    service_hours = range(int(s["service_start_hour"]), int(s["service_end_hour"]))

    rows: list[dict] = []
    for route_id in config.route_ids():
        demands = {h: model.predict(route_id, h, lookup) for h in service_hours}
        avg_demand = sum(demands.values()) / len(demands) if demands else 0.0

        headways: dict[int, int] = {}
        for hour, demand in demands.items():
            if avg_demand <= 0 or demand <= 0:
                # No signal for this hour: run the service, but never less
                # often than the cap.
                headways[hour] = int(s["max_headway_min"])
                continue
            headways[hour] = _clamp_headway(s["base_headway_min"] * avg_demand / demand, s)

        rows.extend(_build_trips(route_id, headways, day, s))

    return _as_frame(rows)


# --------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------
def _empty_summary(label: str) -> dict:
    """Must expose exactly the same keys as the populated summary.

    Returning a different shape for the empty case is how consumers end up
    with KeyErrors that only appear on a fresh install.
    """
    return {
        "label": label,
        "routes": 0,
        "trips": 0,
        "stop_times": 0,
        "avg_headway_min": 0.0,
        "min_headway_min": 0.0,
        "max_headway_min": 0.0,
        "avg_wait_min": 0.0,
        "demand_total": 0.0,
        "capacity_supplied": 0,
        "utilisation_pct": 0.0,
    }


def _summarise(schedule: pd.DataFrame, label: str) -> dict:
    """Fleet-level KPIs for one schedule."""
    if schedule.empty:
        return _empty_summary(label)

    s = config.settings()
    hours = int(s["service_end_hour"]) - int(s["service_start_hour"])

    trips = int(schedule["trip_id"].nunique())
    num_routes = int(schedule["route_id"].nunique()) or 1
    trips_per_route = trips / num_routes
    avg_headway = (hours * 60) / trips_per_route if trips_per_route else 0.0

    # Collapse to one row per (route, hour): a trip is identified by its first
    # stop, and that row already carries the hour's predicted demand. Counting
    # demand once per hour -- not once per trip -- is what makes the
    # utilisation figure meaningful.
    departures = (
        schedule.sort_values(["route_id", "trip_id", "scheduled_time"])
        .groupby(["route_id", "trip_id"], as_index=False)
        .first()
    )
    departures["hour"] = departures["scheduled_time"].dt.hour
    per_hour = departures.groupby(["route_id", "hour"], as_index=False).agg(
        trips=("trip_id", "nunique"),
        demand=("predicted_demand", "first"),
    )

    demand_total = float(per_hour["demand"].sum())
    capacity_supplied = int(per_hour["trips"].sum() * s["bus_capacity"])

    return {
        "label": label,
        "routes": num_routes,
        "trips": trips,
        "stop_times": int(len(schedule)),
        "avg_headway_min": round(avg_headway, 1),
        "min_headway_min": float(schedule["headway_min"].min()),
        "max_headway_min": float(schedule["headway_min"].max()),
        "avg_wait_min": round(avg_headway / 2, 1),
        "demand_total": round(demand_total, 1),
        "capacity_supplied": capacity_supplied,
        "utilisation_pct": round(100.0 * demand_total / capacity_supplied, 1) if capacity_supplied else 0.0,
    }


def compare_schedules(original: pd.DataFrame, optimized: pd.DataFrame) -> dict:
    """Side-by-side KPIs plus percentage deltas (optimised vs original)."""
    base = _summarise(original, "original")
    opt = _summarise(optimized, "optimized")

    def delta(new: float, old: float) -> float:
        return round(100.0 * (new - old) / old, 1) if old else 0.0

    return {
        "original": base,
        "optimized": opt,
        # `demand_total` is deliberately absent: it comes from the model and is
        # identical for both timetables, so a delta on it would always be 0.
        "deltas": {
            "trips_pct": delta(opt["trips"], base["trips"]),
            "avg_wait_pct": delta(opt["avg_wait_min"], base["avg_wait_min"]),
            "utilisation_pct": delta(opt["utilisation_pct"], base["utilisation_pct"]),
            "capacity_pct": delta(opt["capacity_supplied"], base["capacity_supplied"]),
        },
    }


def trips_per_hour(schedule: pd.DataFrame | None = None) -> dict[tuple[int, int], int]:
    """``{(route_id, hour): departures}`` for a schedule.

    Used by the simulator to turn hourly demand into a per-bus load.
    """
    if schedule is None:
        schedule = data_access.load_optimized_schedule()
    if schedule.empty:
        return {}

    departures = (
        schedule.sort_values(["route_id", "trip_id", "scheduled_time"])
        .groupby(["route_id", "trip_id"], as_index=False)
        .first()
    )
    departures["hour"] = departures["scheduled_time"].dt.hour
    counts = departures.groupby(["route_id", "hour"])["trip_id"].nunique()
    return {(int(route), int(hour)): int(n) for (route, hour), n in counts.items()}


def load_or_build_original(force: bool = False) -> pd.DataFrame:
    """Return the baseline schedule, generating it if the file is missing/empty.

    ``force=True`` regenerates it even when a file exists -- used after the
    admin edits the network, when the old baseline no longer matches the stops.
    """
    if not force:
        existing = data_access.load_original_schedule()
        if not existing.empty:
            return existing

    built = build_baseline_schedule()
    if not built.empty:
        save_schedule(built, config.ORIGINAL_SCHEDULE)
        print(f"Generated baseline schedule -> {config.ORIGINAL_SCHEDULE}")
    return built


def save_schedule(frame: pd.DataFrame, path: Path) -> None:
    """Write a timetable atomically and drop the read cache."""
    import os
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".csv")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            frame.to_csv(fh, index=False)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    data_access.invalidate_cache()


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main() -> None:
    original = load_or_build_original()
    optimized = build_optimized_schedule()
    save_schedule(optimized, config.OPTIMIZED_SCHEDULE)

    print(f"Saved optimized schedule -> {config.OPTIMIZED_SCHEDULE}")

    comparison = compare_schedules(original, optimized)
    for key in ("original", "optimized"):
        s = comparison[key]
        print(
            f"{s['label']:>10}: {s['trips']:>4} trips | "
            f"avg headway {s['avg_headway_min']:>5.1f} min | "
            f"avg wait {s['avg_wait_min']:>5.1f} min | "
            f"utilisation {s['utilisation_pct']:>5.1f}%"
        )
    d = comparison["deltas"]
    print(f"    deltas: trips {d['trips_pct']:+.1f}% | wait {d['avg_wait_pct']:+.1f}% | "
          f"utilisation {d['utilisation_pct']:+.1f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build the baseline and optimised timetables.")
    parser.parse_args()
    main()
