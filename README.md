# 🚌 Smart Bus Optimization

A small, self-contained transit-operations prototype: it tracks a simulated bus
fleet on a map, forecasts how many people will ride each route each hour, and
turns that forecast into a timetable whose headway breathes with demand.

Everything is synthetic and offline — no API keys, no external services, no
database. You can clone it, run two commands, and have a working system.

```
data (CSV)  →  clean  →  model  →  scheduler  →  API  →  dashboard
                                      ↑                      ↓
                                  simulator ─────────────────┘
```

---

## ⚡ Quick start

```bash
pip install -r requirements.txt
make data          # generate → clean → model → schedules
make api           # http://localhost:8000  (API + dashboard)
```

Or with Docker:

```bash
docker compose up --build
#   http://localhost:8000   API + static dashboard
#   http://localhost:8501   Streamlit dashboard
```

Then: `make smoke` to confirm every endpoint returns `200`.

---

## 🧠 What this project actually is

If you have forgotten what any of this was: you were building the smallest
useful version of a **bus network optimisation system**. Three questions, three
subsystems:

| Question | Subsystem | Where |
|---|---|---|
| Where are my buses right now? | GPS replay + live simulation | `src/simulator.py` |
| How many people will ride, and when? | Hourly demand model | `src/model.py` |
| So when should each bus leave? | Timetable optimiser | `src/scheduler.py` |

A dashboard on top shows the answers, and an API exposes them to whatever
client you like.

### The problem being solved

A transit operator writes a timetable once and runs it all day. That means
30-minute headways at 3pm (when 10 people are waiting) and 30-minute headways
at 9am (when 70 are). The buses are evenly spread while the passengers are not,
so you get crowding at peak and near-empty buses off-peak.

This project reads historical ticket sales, predicts demand per route per hour,
and re-spaces departures to match.

### The data

All of it lives in `data/`. It is **fabricated** by `src/generate_data.py` with
a fixed random seed, set in central Bengaluru (lat ≈ 12.96, lon ≈ 77.60).

| File | Rows | Shape | What it is |
|---|---|---|---|
| `gps_data.csv` | 216 | `BusID, RouteID, Timestamp, Latitude, Longitude, Speed` | Raw GPS pings. 6 buses (R1B1–R2B3), sampled every 5 minutes for 3 hours. |
| `gps_data_clean.csv` | 216 | same | After validation: impossible fixes dropped, gaps forward-filled. |
| `ticket_data.csv` | 20 | `RouteID, Timestamp, TicketsSold` | Raw ticket sales, 2 routes × 10 hours. |
| `ticket_data_clean.csv` | 20 | same | Negative/unparseable rows dropped. |
| `pred_lookup.csv` | 20 | `RouteID, Hour, Predicted` | **The model's output** — mean tickets per route per hour. |
| `original_schedule.csv` | 512 | `route_id, trip_id, stop_id, stop_name, scheduled_time, headway_min, predicted_demand` | Baseline timetable: flat 30-minute headway. |
| `optimized_schedule.csv` | 656 | same | The optimiser's output: headway varies 10–45 min with demand. |
| `live_log.csv` | grows | `RouteID, Timestamp, Latitude, Longitude, Speed` | Append-only history, written by `simulator.py --write`. |
| `current_state.json` | — | JSON | Last published fleet snapshot, for the CLI workflow. |

Because the generator is seeded, `make data` reproduces these files byte for
byte. The derived files are committed so a fresh clone works with zero setup.

### The pipeline

```
generate_data.py  ──▶ gps_data.csv ────▶ clean_data.py ──▶ gps_data_clean.csv ──┐
                  └─▶ ticket_data.csv ─▶               └─▶ ticket_data_clean.csv ─┤
                                                                                  │
                                            model.py ◀────────────────────────────┤
                                               │                                  │
                                               ▼                                  │
                                        pred_lookup.csv                           │
                                               │                                  │
                                               ▼                                  │
                                        scheduler.py ──▶ original_schedule.csv    │
                                                     └─▶ optimized_schedule.csv   │
                                                                                  │
                                        simulator.py ◀────────────────────────────┘
                                               │
                                               ▼
                                     api.py ──▶ web/ dashboard + Streamlit
```

Each arrow is one command you can run on its own.

---

## 📁 Project tour

### `src/` — the logic

| File | Role |
|---|---|
| `config.py` | **New.** Single source of truth for paths, tunables and the route/stop network. Everything else imports from here. |
| `data_access.py` | **New.** Cached, fault-tolerant CSV readers. Every loader returns a known schema and an empty frame (never an exception) if a file is missing. |
| `generate_data.py` | Fabricates the raw GPS and ticket CSVs. |
| `clean_data.py` | Validates and repairs them. |
| `model.py` | Builds the hourly demand lookup and answers `predict(route, hour)`. |
| `scheduler.py` | Builds the baseline and optimised timetables, and compares them. |
| `simulator.py` | Computes where every bus is, on demand. |
| `api.py` | **New.** FastAPI service — the thing Render runs. |
| `streamlit_app.py` | Local/Docker Streamlit dashboard. |

### `web/` — the deployable dashboard

Plain HTML/CSS/vanilla JS. No build step, no npm install, no framework. Leaflet
loads from a CDN; if it is blocked, the page falls back to an inline SVG map so
you still see the fleet.

### Root — deployment

| File | Purpose |
|---|---|
| `Dockerfile` | Production image for the API (also serves `web/`). |
| `Dockerfile.streamlit` | Image for the Streamlit UI. |
| `docker-compose.yml` | Runs both locally. |
| `render.yaml` | Render Blueprint — creates both services from the repo. |
| `vercel.json` | Vercel static deployment of `web/`. |
| `scripts/build-web-config.mjs` | Vercel build step that bakes the API URL into `web/config.js`. |
| `requirements.txt` | Everything (API + Streamlit). |
| `requirements-api.txt` | API only — what the production image installs. |
| `Makefile` | `make data`, `make api`, `make up`, `make smoke`, … |

---

## 🔮 The model

```python
predicted(route, hour) = mean tickets sold on that route at that hour
```

That is the whole model. It is a lookup table, and that is deliberate for a
first version:

* No training step, no serialised artifact to ship and keep in sync.
* Deterministic — the dashboard and the API never disagree.
* Every prediction traces back to the handful of rows it came from.
* Degrades gracefully: an unseen `(route, hour)` falls back to the route
  average, then the global average, then `0`. It never raises.

**Be aware of what it can and cannot do right now.** With a single day of
ticket data there is exactly one observation per `(route, hour)`, so the mean
*is* that observation — the model reproduces its own training data and the
"forecast vs actual" chart shows two overlapping lines with MAE 0.00. That is
expected, not a bug. Feed `data/ticket_data.csv` several days of sales and the
two lines separate; that gap is what makes the forecast meaningful.

To upgrade to scikit-learn, replace `build_lookup()` and `predict()` in
`src/model.py`. Nothing else in the codebase reads the model directly.

---

## 🗓️ The optimiser

The baseline timetable is flat: every route, every hour, one bus every
`BASE_HEADWAY_MIN` (30 min). The optimiser keeps the same routes and stops but
lets the headway breathe:

```
headway(route, hour) = clamp(BASE_HEADWAY × route_avg_demand / demand(route, hour),
                             MIN_HEADWAY_MIN, MAX_HEADWAY_MIN)
```

Busy hour → demand above the route's average → shorter headway → more buses.
Quiet hour → longer headway → the fleet covers more of the day instead of
idling. The clamps stop it producing a 30-second headway on a spike or a
6-hour gap at 3am.

**The honest trade-off.** Because headway scales as `1/demand`, halving the
peak headway buys more trips than doubling the off-peak headway saves
(Jensen's inequality). On the sample data the optimised timetable runs
**28% more trips** than the baseline: it buys shorter waits at the cost of more
bus-hours, and fleet utilisation *falls* from 20.2% to 15.8%.

|  | Original | Optimised | Change |
|---|---|---|---|
| Trips per day | 64 | 82 | ▲ 28.1% |
| Avg headway | 30.0 min | 23.4 min | ▼ 22.0% |
| **Avg passenger wait** | **15.0 min** | **11.7 min** | **▼ 22.0%** |
| Utilisation | 20.2% | 15.8% | ▼ 21.8% |

That is a real operating decision, not a defect, and the dashboard shows both
sides rather than hiding the cost. Tune it in `src/config.py`: raise
`MAX_HEADWAY_MIN` to claw trips back, lower `MIN_HEADWAY_MIN` to chase peaks
harder.

---

## 🛰️ The simulator

The cleaned GPS log gives each bus a polyline in time. The simulator maps
wall-clock seconds into that window, so the fleet drives its recorded route
over and over, moving in real time. Buses get evenly spread phase offsets so
they are not stacked on top of each other at sample 0.

It computes this **on request** rather than as a background writer. That is
what makes it work on Render (where the filesystem is wiped on every deploy)
and on serverless platforms (which have no background processes at all).
Nothing is stored between requests, so it is safe behind a load balancer and
across multiple workers.

`python src/simulator.py --write` still publishes `current_state.json` and
appends to `live_log.csv` if you want the on-disk artefacts.

---

## 🔌 API

| Endpoint | Returns |
|---|---|
| `GET /health` | Liveness + whether each data artifact exists |
| `GET /api/routes` | Routes with ordered stop lists |
| `GET /api/state` | Live bus positions — `?at=<ISO>` to scrub time, `?route_id=` to filter |
| `GET /api/demand` | Actual vs predicted tickets per route per hour |
| `GET /api/schedule` | Both timetables + KPI comparison — `?route_id=`, `?limit=` |
| `GET /api/kpis` | Headline numbers for the dashboard header |
| `GET /docs` | Interactive OpenAPI docs (Swagger) |

```bash
curl http://localhost:8000/api/state | jq '.buses[0]'
```

```json
{
  "BusID": "R1B1", "RouteID": 1, "RouteName": "R1 · Majestic ↔ Indiranagar",
  "Timestamp": "2025-09-13T09:01:53", "Latitude": 12.9688, "Longitude": 77.604802,
  "Speed": 21.1, "HeadingDeg": 155.8, "ProgressPct": 35.4,
  "OccupancyPct": 20.3, "Status": "Moving"
}
```

---

## 🚀 Deploying

You need **both** platforms for the split described below. If you only want
one, use Render — it serves the API *and* the dashboard from a single service.

### Architecture

```
┌──────────────┐   JSON    ┌────────────────────┐
│   Vercel     │ ────────▶ │      Render        │
│  web/ static │           │  FastAPI (Docker)  │
│  dashboard   │           │  + web/ at /       │
└──────────────┘           └────────────────────┘
                           ┌────────────────────┐
                           │ Streamlit (opt.)   │
                           └────────────────────┘
```

Streamlit cannot run on Vercel — it needs a long-running server, and Vercel is
serverless. So the API goes to Render, and Vercel serves the static dashboard
that calls it.

### Render (API)

**Option A — Blueprint (recommended).** Dashboard → **New** → **Blueprint**,
select this repo. `render.yaml` creates both services. Render will prompt for
`ALLOWED_ORIGINS`.

**Option B — manual.** New → **Web Service** → this repo → **Docker**. Render
detects `Dockerfile`. Set:

* `PORT` = `8000` (Render sets this automatically)
* `ALLOWED_ORIGINS` = `https://your-app.vercel.app`
* Health check path = `/health`

Free instances spin down after ~15 minutes idle and take ~50s to wake on the
first request. That is a Render behaviour, not a bug in this app.

### Vercel (dashboard)

1. Import the repo. Vercel reads `vercel.json` automatically:
   * build command `node scripts/build-web-config.mjs`
   * output directory `web`
2. Add an environment variable:
   * `API_BASE_URL` = `https://your-service.onrender.com`
3. Deploy.

`API_BASE_URL` is baked into `web/config.js` at build time (a static site has
no server runtime, so this is the only way to get an env var into the browser).
You can also override it at runtime with `?api=https://…` or the header field
in the dashboard, which persists in `localStorage`.

> **Note:** if `API_BASE_URL` is unset, `web/config.js` is written with an
> empty base URL (same-origin) — correct for Render and Docker, where the API
> serves `web/` itself.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8000` | API port (Render injects it) |
| `HOST` | `0.0.0.0` | Bind address |
| `DATA_DIR` | `<repo>/data` | Where the CSVs live; point at a Render disk to persist changes |
| `ALLOWED_ORIGINS` | `*` | Comma-separated CORS origins |
| `SIM_SPEED` | `1.0` | Wall-clock multiplier for the simulation |
| `API_BASE_URL` | — | Vercel build only: Render URL for the dashboard |

---

## 🩹 What changed to make this deployable

The logic and structure are yours; the fixes are plumbing. The original code
could only run on one Windows laptop, from one folder.

**Bugs that stopped it working at all**

| # | Problem | Fix |
|---|---|---|
| 1 | `simulator.py` had a bare `exit()` on line 18 | Removed — the publishing loop below it was dead code that never ran |
| 2 | `simulator.py` and `generate_data.py` used `C:\Users\HP\...` and `..\data\...` | All paths resolved from `src/config.py`; `DATA_DIR` overridable |
| 3 | `generate_data.py` wrote to `"..\\data\\gps_data.csv"` | On Linux this creates a file *literally named* `..\data\gps_data.csv`; now uses `config.GPS_RAW` |
| 4 | `data/original_schedule.csv` was an empty header row | The scheduler now generates a real baseline timetable |
| 5 | `scheduler.py` only ever printed `head()`/`dtypes` | Implements the optimiser and writes `optimized_schedule.csv` |
| 6 | `gps_data_clean.csv` was missing `BusID`, which `simulator.py` reads | Regenerated; the loader now guarantees the schema |
| 7 | `streamlit_app.py` ended with `time.sleep(15)` + `st.rerun()` | That sleeps the *server* thread — the app freezes for 15s and gets slower with every viewer. Replaced with `streamlit-autorefresh` |
| 8 | The forecast chart looked for a `Predicted` column that `model.py` never wrote (it wrote `TicketsSold`) | `model.py` emits `Predicted`; loaders accept either name |
| 9 | `streamlit_app.py` read `../data/...`, breaking under `streamlit run` from the repo root | Paths via `src/config.py` |

**Production-readiness changes**

* `src/config.py` and `src/data_access.py` — central config, cached loaders,
  known schemas, no exception on missing files.
* `src/api.py` — FastAPI service with CORS, `/health`, error handling, and
  auto-generation of any missing schedule.
* `web/` — static dashboard deployable to Vercel.
* Docker images, `docker-compose.yml`, `render.yaml`, `vercel.json`,
  `Makefile`, `.gitignore`, `.dockerignore`, `.env.example`.
* `requirements.txt` split into a full set and a slim API-only set (the
  original was a 46-package `pip freeze` including `GitPython` and `colorama`).

**Simulator redesign.** It used to be a background process writing
`current_state.json` to disk. That state dies whenever the process dies — on
every Render deploy — and cannot work on serverless at all. It now computes
positions on request from the wall clock. Nothing is stored between requests.
`--write` preserves the old on-disk behaviour if you want it.

---

## 🚧 Known limitations

Worth knowing before you build on this:

1. **One day of data.** The model reproduces its training data (MAE 0.00).
   Add more days to `ticket_data.csv` to make the forecast meaningful.
2. **Files as a database.** CSVs in `data/` are the source of truth. Fine at
   this size; move to SQLite/Postgres before the data grows, and set `DATA_DIR`
   to a Render disk.
3. **Render's filesystem is ephemeral.** Anything the app writes at runtime is
   lost on redeploy. The committed CSVs are what survive.
4. **The optimiser grows the fleet.** +28% trips on this data. See above.
5. **Synthetic data.** Coordinates are plausible central-Bengaluru streets, but
   the routes are straight lines with a random walk, not real roads. Replace
   `config.ROUTES` with your real GTFS stops when you have them.
6. **No tests.** There is `make smoke` (endpoint status codes) but no unit test
   suite yet.
7. **Leaflet from a CDN.** `web/` loads Leaflet from unpkg, with an inline-SVG
   fallback. Vendor it into `web/vendor/` if you need to run fully offline.

---

## 🧰 Troubleshooting

| Symptom | Cause |
|---|---|
| Dashboard shows "Could not reach the API" | `API_BASE_URL` not set on Vercel, or the Render service is asleep. Open the Render URL directly to wake it, then refresh. |
| `ModuleNotFoundError: No module named 'src'` | Run from the repo root, not from inside `src/`. |
| Map is blank | Leaflet CDN blocked. The inline-SVG fallback should appear; if not, check the browser console. |
| Buses are not moving | `SIM_SPEED=0`, or the GPS log has a single timestamp. |
| Optimised schedule "not available" | Should not happen — the API generates it on demand. Check `data/gps_data_clean.csv` exists. |

---

## 🗺️ Next steps, roughly in order of value

1. Add several days of ticket data → the forecast becomes real.
2. Add a held-out split so you can report honest forecast error.
3. Swap the lookup model for a gradient-boosted regressor behind the same
   `predict(route, hour)` signature.
4. Move `data/` to SQLite or Postgres; keep the CSVs as a seed script.
5. Add `pytest` coverage for `clean_data`, `model` and `scheduler`.
6. Constrain the optimiser to a fixed fleet size and optimise within it.
