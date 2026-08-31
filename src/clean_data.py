"""Clean and validate the raw generated data.

Reads ``data/gps_data.csv`` + ``data/ticket_data.csv`` and writes
``data/gps_data_clean.csv`` + ``data/ticket_data_clean.csv``.

What it does, and why:

* **Geographic filter** -- drops any ping outside a bounding box roughly
  covering India (8-37N, 68-97E). A GPS unit that reports lat 0, lon 0 is
  reporting a lost fix, not a bus in the Atlantic.
* **Impossible speed** -- pings above ``MAX_SPEED_KMPH`` are treated as bad
  fixes and blanked before being filled from the bus's previous reading.
* **Forward fill** -- a dropped ping leaves a gap; we carry the previous
  position forward *per bus*, never across buses (that would teleport a bus to
  another bus's location).
* **Leading gaps** -- if a bus has no valid fix yet, forward fill cannot help,
  so those rows are dropped.
* **De-duplication** -- the same bus at the same timestamp keeps the last
  reading.
* **Negative tickets** -- a refund or a data-entry error; dropped.

The original script read from ``"../data/..."``, so it only worked when run
from inside ``src/``. Paths now come from ``src.config``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from src import config  # noqa: E402

FILL_COLUMNS = ["Latitude", "Longitude", "Speed"]


def clean_gps(gps: pd.DataFrame) -> pd.DataFrame:
    """Apply the GPS rules described in the module docstring."""
    df = gps.copy()
    df.columns = [c.strip() for c in df.columns]
    for col in ("BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"):
        if col not in df.columns:
            raise ValueError(f"gps_data.csv is missing required column {col!r}")

    before = len(df)

    # Types first, so comparisons behave.
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    for col in ("Latitude", "Longitude", "Speed"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Drop rows we cannot place in time at all.
    df = df.dropna(subset=["Timestamp"])

    # Bad fixes -> missing, so they can be forward filled from the last good one.
    outside = ~(
        df["Latitude"].between(config.LAT_MIN, config.LAT_MAX)
        & df["Longitude"].between(config.LON_MIN, config.LON_MAX)
    )
    too_fast = df["Speed"] > config.MAX_SPEED_KMPH
    bad = outside | too_fast
    df.loc[bad, FILL_COLUMNS] = pd.NA

    # Sort, then fill strictly within each bus's own history.
    df = df.sort_values(["BusID", "Timestamp"])
    df[FILL_COLUMNS] = df.groupby("BusID")[FILL_COLUMNS].ffill()

    # Leading gaps (no prior fix for that bus) are unusable.
    df = df.dropna(subset=["Latitude", "Longitude"])

    # Same bus, same instant: keep the latest report.
    df = df.drop_duplicates(subset=["BusID", "Timestamp"], keep="last")

    # Tidy types for downstream consumers.
    df["RouteID"] = pd.to_numeric(df["RouteID"], errors="coerce").fillna(0).astype(int)
    df["Speed"] = pd.to_numeric(df["Speed"], errors="coerce").fillna(0.0).astype(float)
    df = df[["BusID", "RouteID", "Timestamp", "Latitude", "Longitude", "Speed"]]
    df = df.sort_values(["BusID", "Timestamp"]).reset_index(drop=True)

    print(f"GPS:     {before} rows in, {len(df)} rows out ({before - len(df)} removed)")
    return df


def clean_tickets(tickets: pd.DataFrame) -> pd.DataFrame:
    """Drop negative and unparseable ticket rows."""
    df = tickets.copy()
    df.columns = [c.strip() for c in df.columns]
    for col in ("RouteID", "Timestamp", "TicketsSold"):
        if col not in df.columns:
            raise ValueError(f"ticket_data.csv is missing required column {col!r}")

    before = len(df)
    df["Timestamp"] = pd.to_datetime(df["Timestamp"], errors="coerce")
    df["TicketsSold"] = pd.to_numeric(df["TicketsSold"], errors="coerce")
    df = df.dropna(subset=["Timestamp", "TicketsSold"])

    df = df[df["TicketsSold"] >= 0]

    df["RouteID"] = pd.to_numeric(df["RouteID"], errors="coerce").fillna(0).astype(int)
    df["TicketsSold"] = df["TicketsSold"].astype(float)
    df = df[["RouteID", "Timestamp", "TicketsSold"]]
    df = df.sort_values(["RouteID", "Timestamp"]).reset_index(drop=True)

    print(f"Tickets: {before} rows in, {len(df)} rows out ({before - len(df)} removed)")
    return df


def main() -> None:
    gps = pd.read_csv(config.GPS_RAW)
    tickets = pd.read_csv(config.TICKETS_RAW)

    gps_clean = clean_gps(gps)
    tickets_clean = clean_tickets(tickets)

    gps_clean.to_csv(config.GPS_CLEAN, index=False)
    tickets_clean.to_csv(config.TICKETS_CLEAN, index=False)
    print(f"Saved {config.GPS_CLEAN}")
    print(f"Saved {config.TICKETS_CLEAN}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Clean the raw bus datasets.")
    parser.parse_args()
    main()
