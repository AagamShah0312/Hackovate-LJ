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
make api           # http://localhost:8000
```

Then open:

* **http://localhost:8000** — the dashboard (live map, KPIs, forecast, timetables)
* **http://localhost:8000/admin.html** — the admin console
* **http://localhost:8000/docs** — interactive API docs

`make api` sets `ADMIN_TOKEN=local-dev-token` so the admin console works out of
the box. It is deliberately weak, and the server prints a loud warning about it
on boot — change it before exposing anything.

The admin console is behind a **password**, default **`Admin123`**. Change it on
first login under **Admin → Security** (or set `ADMIN_PASSWORD` before the first
boot). Until you do, the server prints a warning on startup, `/api/admin/status`
reports `using_default_password: true`, and the console shows a banner.

Or with Docker:

```bash
docker compose up --build
#   http://localhost:8000   API + dashboard + admin console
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
                                     api.py ──▶ web/ dashboard + admin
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
| `store.py` | Reads/writes the mutable JSON state (routes, buses, settings) with atomic, cached file I/O. |
| `admin.py` | All write operations: add/remove buses, edit routes and stop paths, change timings, rebuild. Validates everything. |
| `security.py` | Admin auth: bearer token for scripts, password login for the console, PBKDF2 hashing, signed session tokens, brute-force throttling, startup config warnings. |

### `web/` — the deployable front end

Plain HTML/CSS/vanilla JS. No build step, no npm install, no framework.

| File | Purpose |
|---|---|
| `index.html` / `app.js` | The public dashboard: live map, KPIs, demand chart, timetable comparison |
| `admin.html` / `admin.js` / `admin.css` | The admin console: buses, routes, stop paths, timings, rebuild |
| `config.js` | The API base URL, rewritten at build time on Vercel |

Leaflet loads from a CDN; if it is blocked, the dashboard falls back to an
inline SVG map so you still see the fleet.

The admin console lives at **`/admin.html`**. It asks for the admin password,
exchanges it for a short-lived signed session token, and keeps that token in
`sessionStorage` for the tab. Nothing secret is baked into the static files, so
`web/` is safe to deploy publicly.

### Root — deployment

| File | Purpose |
|---|---|
| `Dockerfile` | Production image for the API (also serves `web/`). Non-root, healthcheck, layer-cached. |
| `docker-compose.yml` | Runs the stack locally, with a named volume for `data/`. |
| `.dockerignore` | Keeps `data/admin.json` (the password hash) out of the image. |
| `render.yaml` | Render Blueprint — creates the API service from the repo. |
| `vercel.json` | Vercel static deployment of `web/`. |
| `scripts/build-web-config.mjs` | Vercel build step that bakes the API URL into `web/config.js`. |
| `requirements.txt` | Runtime dependencies (the API has no separate "slim" set now). |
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

### Admin API

Everything under `/api/admin/*` can change the network. Every call needs
`Authorization: Bearer <token>`, where the token is either

* the static `ADMIN_TOKEN` (for scripts and `curl`), or
* a session token from `POST /api/admin/login` (what the console uses).

Admin is enabled if **either** is configured. The console password is on by
default (`Admin123`), so switching the admin API off entirely means setting
`ADMIN_PASSWORD=` (empty) *and* leaving `ADMIN_TOKEN` unset.

| Endpoint | Purpose |
|---|---|
| `POST /api/admin/login` | Exchange the console password for a session token — `{"password": "..."}` |
| `POST /api/admin/change-password` | Set a new console password — `{"current_password": "...", "new_password": "..."}` |
| `GET /api/admin/status` | Is admin on, current network size, security warnings |
| `GET /api/admin/network` | Full routes + stops + bus roster |
| `POST /api/admin/buses` | Add a bus — body `{"bus_id": "R3B1", "route_id": 3}` |
| `PATCH /api/admin/buses/{id}` | Move a bus to another route — `{"route_id": 2}` |
| `DELETE /api/admin/buses/{id}` | Remove a bus and its GPS history |
| `POST /api/admin/routes` | Create a route — `{"name": "...", "color": "#16a34a"}` |
| `PATCH /api/admin/routes/{id}` | Rename / recolour |
| `DELETE /api/admin/routes/{id}` | Remove a route, its buses and its ticket history |
| `POST /api/admin/routes/{id}/stops` | Append a stop |
| `PUT /api/admin/routes/{id}/stops` | Replace the whole path — `{"stops": [...]}` |
| `PATCH /api/admin/routes/{id}/stops/{stop_id}` | Edit one stop's name, coordinates or order |
| `DELETE /api/admin/routes/{id}/stops/{stop_id}` | Remove a stop |
| `POST /api/admin/routes/{id}/regenerate-tracks` | Re-synthesise bus tracks along the current path |
| `GET`/`PATCH /api/admin/settings` | Read or change the timings |
| `POST /api/admin/rebuild` | Recompute the model and both timetables |

```bash
export ADMIN_TOKEN=$(python -c "import secrets; print(secrets.token_urlsafe(32))")

# Console login: password -> session token (valid 12h)
TOKEN=$(curl -s -X POST http://localhost:8000/api/admin/login \
  -H "Content-Type: application/json" -d '{"password":"Admin123"}' \
  | python -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -X POST http://localhost:8000/api/admin/buses \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"bus_id": "R3B1", "route_id": 1}'

curl -X POST http://localhost:8000/api/admin/rebuild \
  -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{}'
```

Editing routes, stops or timings changes the inputs, not the derived files —
press **Rebuild** (or call `/api/admin/rebuild`) to regenerate the timetables.

---

## 🔐 Security notes

The admin API accepts writes from the internet, so it is built to fail closed:

* **Off by default.** No `ADMIN_TOKEN` **and** `ADMIN_PASSWORD=` (empty) →
  every admin route returns `503`. You cannot accidentally ship an open write
  API.
* **Constant-time token comparison** (`secrets.compare_digest`), and identical
  error text for "missing" and "wrong" tokens so the response confirms nothing.
* **The password is checked on the server.** The console is a static page that
  anyone can read, so a client-side check would be decoration, not security.
  `POST /api/admin/login` compares the submitted password against a salted
  PBKDF2-HMAC-SHA256 hash (200 000 iterations, 16-byte salt) stored in
  `data/admin.json` at mode `0600`. The plaintext is never written to disk and
  never echoed back in a response.
* **Sessions are stateless signed tokens.** A successful login returns
  `<expiry>.<HMAC-SHA256>`, signed with a per-install secret and valid 12
  hours. Any uvicorn worker can verify it without shared state; tampering with
  either half, or an expired timestamp, is rejected. Changing the password
  deliberately keeps the signing secret, so your other signed-in tabs stay
  logged in.
* **The default password announces itself.** Until you replace `Admin123`,
  `/api/admin/status` returns `using_default_password: true`, the console shows
  a banner, and the server prints a warning on boot.
* **Brute-force throttling:** 10 failed attempts from one client within 5
  minutes earns a `429` for the rest of the window.
* **Strict input validation.** Ids match `^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$`,
  names reject `< > & " ' \ ` and control characters, colours must be `#rrggbb`,
  and every numeric setting is range-checked with cross-field rules
  (`end > start`, `min ≤ max`). Bad input is `400`, never `500`.
* **Caps on growth:** 50 routes, 100 stops per route, 300 buses.
* **Startup warnings** if the token is a known placeholder, is under 12
  characters, or if `ALLOWED_ORIGINS` is `*` while admin is enabled.
* **The token is never in the page source.** The admin console asks for it at
  runtime and keeps it in `sessionStorage` for that tab only.
* **No signed cookies, no sessions**, so `allow_credentials` stays `false`.
* **Everything the dashboard renders is escaped.** The front end builds its
  tables with `innerHTML`, so every value interpolated into them goes through a
  shared `esc()` helper that replaces `& < > " '` — including inside HTML
  attributes. A route name like `<img onerror=…>` renders as text, not markup.
* **Known-vulnerability scan is clean.** `pip-audit -r requirements.txt --strict`
  reports no advisories against the four pinned direct dependencies.

Two deliberate trade-offs:

1. `ALLOWED_ORIGINS` defaults to `*` because the public endpoints are read-only
   demo data. Once you enable the admin API, **set it to your real origins**.
2. The throttle is per-process. Behind a load balancer each worker counts
   separately, so it is a speed bump rather than a hard wall. Use a real rate
   limiter at the edge if this ever matters.

`/health` intentionally no longer reports the absolute `DATA_DIR` path — it is
public, and that was a small filesystem-layout leak.

#### What the deployment itself locks down

The audit pass over the deployment files found three real problems; all three
are fixed in the current `Dockerfile`, `docker-compose.yml` and `.dockerignore`.

| Was | Now |
|---|---|
| `.dockerignore` let `data/admin.json` into the image, so `COPY data/ ./data/` baked your password hash **and** session signing secret into every image you pushed | The three runtime-state files (`admin.json`, `routes.json`, `settings.json`) are ignored — an image never carries your credentials |
| `docker-compose.yml` bind-mounted `./data:/app/data`, which the container user (uid 10001) cannot write to — and `src/store.py` creates `DATA_DIR` at *import* time, so the container died on startup with `PermissionError` | A **named volume** `api-data:/app/data`, seeded from the already-chowned image directory |
| `Dockerfile` set no `DATA_DIR`, so every service had to be told where its data lived | `DATA_DIR=/app/data` is set in the image |

The image itself runs as a non-root user (uid 10001), and `vercel.json` sends
`X-Content-Type-Options: nosniff`, `Referrer-Policy` and `X-Frame-Options:
SAMEORIGIN` on every static response.

⚠️ **The one thing this project cannot fix for you:** on Render's free plan the
filesystem is ephemeral, so `data/admin.json` is recreated from scratch on every
deploy. If you set the admin password only from the console, it silently reverts
to `Admin123`. Set `ADMIN_PASSWORD` in the Render environment (the app re-seeds
from it on boot) or attach a Render Disk and point `DATA_DIR` at it.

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
```

Vercel is serverless and cannot run a Python web server, so the API goes to
Render and Vercel serves the static dashboard that calls it. (An earlier version
of this project used Streamlit; it has been removed for exactly this reason.)

### Before you start

Both platforms deploy from a **Git remote**, not from your laptop, so push
first:

```bash
git add -A && git commit -m "Deploy" && git push origin <your-branch>
```

You need a [Render](https://render.com) account and a [Vercel](https://vercel.com)
account. Sign in with GitHub on both so each can see the repo. Free tiers are
enough for this project.

Each platform needs the other's URL, so do them **in this order**: Render first
(it runs fine on its own), then Vercel (which needs Render's URL), then paste
Vercel's URL back into Render.

### Step 1 — Deploy the API on Render

**Option A — Blueprint (recommended).** Render Dashboard → **New** →
**Blueprint**, pick this repo. `render.yaml` describes the service for you, and
Render prompts for the three values marked `sync: false` — `ALLOWED_ORIGINS`,
`ADMIN_TOKEN` and `ADMIN_PASSWORD`. (Leave `ADMIN_TOKEN` blank unless you want
`curl` access.)

**Option B — manual.** **New** → **Web Service** → this repo → Runtime
**Docker**. Render detects the `Dockerfile` automatically. Fill in:

| Setting | Value |
|---|---|
| Health check path | `/health` |
| `PORT` | `8000` (Render injects this) |
| `DATA_DIR` | `/app/data` |
| `ALLOWED_ORIGINS` | `https://<your-project>.vercel.app` — use `*` for now if you don't know it yet |
| `ADMIN_PASSWORD` | **set this now** — a long random string |
| `ADMIN_TOKEN` | leave blank unless you want `curl` access |

Free instances spin down after ~15 minutes idle and take ~50s to wake on the
first request. That is a Render behaviour, not a bug in this app — the
dashboard will show "Could not reach the API" until it wakes.

When it is live, open `https://<your-service>.onrender.com/health`. You want to
see `{"status":"ok", ...}`.

### Step 2 — Deploy the dashboard on Vercel

1. **Add New** → **Project**, and import the same repo.
2. Vercel reads `vercel.json` automatically — do **not** override these:
   * Framework preset: **Other** (there is no framework)
   * Build command: `node scripts/build-web-config.mjs`
   * Output directory: `web`
3. Before you hit deploy, add one environment variable:
   * `API_BASE_URL` = `https://<your-service>.onrender.com` (no trailing slash)
4. **Deploy.**

`API_BASE_URL` is baked into `web/config.js` at build time — a static site has
no server runtime, so writing it into a file is the only way to get an
environment variable into the browser. You can also override it per-browser at
runtime with `?api=https://…` or the API field in the dashboard header, which
persists in `localStorage`.

> **Note:** if `API_BASE_URL` is unset, `web/config.js` is written with an
> empty base URL (same-origin) — correct for Render and Docker, where the API
> serves `web/` itself.

### Step 3 — Let the two talk to each other

The Vercel dashboard is a different *origin* from the Render API, so the
browser will block its calls unless Render permits it. Back on Render, set:

```
ALLOWED_ORIGINS = https://<your-project>.vercel.app
```

Save (Render redeploys) and reload the Vercel site. If you see a CORS error in
the browser console, this value does not match the Vercel URL exactly — no
trailing slash, and `https://` not `http://`.

This is the one step people miss, and it is why the dashboard loads but shows
no data.

### Step 4 — Change the admin password

Do this before you show the console to anyone. Until you do, the password is
`Admin123`, which is written in this README and therefore in every copy of this
repo on the internet.

1. Open `https://<your-service>.onrender.com/admin.html`
   (or `https://<your-project>.vercel.app/admin.html` — both work)
2. Sign in with `Admin123`.
3. **Security** → enter the current password and a new one (8+ characters).

⚠️ **On Render's free plan the filesystem is ephemeral.** `data/admin.json` is
written inside the container and is **wiped on the next deploy**, silently
reverting you to `Admin123`. Either set `ADMIN_PASSWORD` in the Render
dashboard (the app then re-seeds from it on every boot), or attach a Render
Disk and point `DATA_DIR` at it. The same applies to every other admin edit.

### Step 5 — Verify

| Check | Expected |
|---|---|
| `https://<service>.onrender.com/health` | `{"status":"ok", …}` |
| Vercel dashboard | KPI cards populate, buses move |
| Click **Admin** | password prompt appears |
| Wrong password | error shown, no access |
| `Admin123` | console opens, with a "default password" banner |
| After changing it | banner gone; `/api/admin/status` reports `using_default_password: false` |

### One platform instead of two

If you would rather not run Vercel at all: Render alone serves the API *and*
`web/` from the same origin, so there is no CORS setup and no `API_BASE_URL`.
Deploy the Render service above, leave `API_BASE_URL` unset, and use
`https://<your-service>.onrender.com` for everything. That is also exactly what
`docker compose up` gives you locally.

### Deploying the image anywhere else

```bash
docker build -t smart-bus-api .

docker run --rm -p 8000:8000 \
  -e ADMIN_PASSWORD='something-long-and-random' \
  -e ALLOWED_ORIGINS='https://your-domain' \
  smart-bus-api
```

The image runs as a non-root user (uid 10001) and self-checks `/health` every
30s. Give it a writable volume at `/app/data` if you want admin edits to
survive a restart:

```bash
docker run -p 8000:8000 -v smart-bus-data:/app/data smart-bus-api
```

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8000` | API port (Render injects it) |
| `HOST` | `0.0.0.0` | Bind address |
| `DATA_DIR` | `<repo>/data` locally, `/app/data` in Docker | Where the CSVs and `admin.json` live. **Must be writable** — `src/store.py` creates it at import time and an unwritable path is a startup crash, not a deferred error. Point it at a Render disk to persist admin edits |
| `ALLOWED_ORIGINS` | `*` | Comma-separated browser origins allowed to call the API. Set this to your real Vercel URL once the admin API is on |
| `SIM_SPEED` | `1.0` | Wall-clock multiplier for the simulation |
| `ADMIN_TOKEN` | — | Static bearer token for `/api/admin/*` (scripts, `curl`) |
| `ADMIN_PASSWORD` | `Admin123` | Console password. Set it yourself before the first boot to avoid the default; set it **empty** (with `ADMIN_TOKEN` unset) to disable the admin API |
| `API_BASE_URL` | — | Vercel build only: Render URL baked into `web/config.js` |
| `WEB_CONCURRENCY` | `1` | uvicorn workers; Render sets this from the instance size |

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
| 7 | `streamlit_app.py` ended with `time.sleep(15)` + `st.rerun()` | That sleeps the *server* thread — the app freezes for 15s and gets slower with every viewer. Streamlit has since been **removed** entirely; the dashboard is now a static page with a client-side timer, which cannot block anything |
| 8 | The forecast chart looked for a `Predicted` column that `model.py` never wrote (it wrote `TicketsSold`) | `model.py` emits `Predicted`; loaders accept either name |
| 9 | `/health` returned the absolute server-side `DATA_DIR` path | Removed — it is a public endpoint and leaked filesystem layout |

**Production-readiness changes**

* `src/config.py` and `src/data_access.py` — central config, cached loaders,
  known schemas, no exception on missing files.
* `src/api.py` — FastAPI service with CORS, `/health`, error handling, and
  auto-generation of any missing schedule.
* `web/` — static dashboard plus admin console, deployable to Vercel.
* Docker images, `docker-compose.yml`, `render.yaml`, `vercel.json`,
  `Makefile`, `.gitignore`, `.dockerignore`, `.env.example`.
* `requirements.txt` trimmed to the 4 direct dependencies (the original was a
  46-package `pip freeze` including `GitPython` and `colorama`). The separate
  API-only file is gone now that Streamlit is not there to bloat it.

**Streamlit removed.** It could not run on Vercel (serverless) and its
`time.sleep()` refresh model blocks the server thread. The static dashboard
covers the same ground with a client-side timer.

**Small bugs found in the second pass** (beyond the original nine):

| Problem | Fix |
|---|---|
| `scheduler._summarise` returned *different keys* for an empty schedule (`peak_headway_min`, `demand_served`) than for a populated one | A shared `_empty_summary()`; the mismatch would have raised `KeyError` on a fresh install |
| `ALLOWED_ORIGINS=""` produced an empty list, which means "allow nothing" | Falls back to `*` |
| `at=` parsing did `at.replace("Z","+00:00").replace("+00:00","")`, mangling any offset | Real ISO-8601 parsing with a 64-character length cap |
| CSV cache keyed on mtime alone — a rewrite inside the same tick served stale data | Keyed on `(mtime, size)` |
| Non-atomic CSV writes truncated the file before writing | `store.write_csv` writes a temp file and `os.replace`s it |
| `next(p for p in ...)` inside the demand payload could raise `StopIteration` | `next(..., None)` with a skip |
| `simulator._interpolate` relied on numpy's negative-index wraparound for a bus with one ping | Explicit `len(times) < 2` guard |
| Timetables were rebuilt from module constants, so nothing was tunable | All knobs now read from live settings |

**Simulator redesign.** It used to be a background process writing
`current_state.json` to disk. That state dies whenever the process dies — on
every Render deploy — and cannot work on serverless at all. It now computes
positions on request from the wall clock. Nothing is stored between requests.
`--write` preserves the old on-disk behaviour if you want it.

**New: the admin system.** Buses, routes, stop paths and timings are all
editable at runtime now. Two new JSON files under `data/` hold that state
(`routes.json`, `settings.json`), seeded from the `DEFAULT_*` values in
`src/config.py` and written atomically. Changing a route's path does not
silently leave the buses driving the old road — *Regenerate tracks* re-synthesises
them along the new one. Buses sourced from real GPS (`synthetic: false`) are
never overwritten.

---

## 🚧 Known limitations

Worth knowing before you build on this:

1. **One day of data.** The model reproduces its training data (MAE 0.00).
   Add more days to `ticket_data.csv` to make the forecast meaningful.
2. **Files as a database.** CSVs in `data/` are the source of truth. Fine at
   this size; move to SQLite/Postgres before the data grows, and set `DATA_DIR`
   to a Render disk.
3. **Render's filesystem is ephemeral.** Anything the app writes at runtime —
   including every admin edit — is lost on redeploy unless you attach a Render
   Disk and point `DATA_DIR` at it. This is the single biggest caveat for the
   admin feature.
4. **The optimiser grows the fleet.** +28% trips on this data. See above.
5. **Synthetic data.** Coordinates are plausible central-Bengaluru streets, but
   the routes are straight lines with a random walk, not real roads. Replace
   `DEFAULT_ROUTES` in `src/config.py` with your real GTFS stops.
6. **Admin writes are not transactional.** Each operation writes one or two
   files. A crash between them can leave the GPS log and the roster slightly
   out of sync; *Rebuild* will bring the derived files back in line.
7. **No automated test suite.** There is `make smoke` (endpoint status codes)
   but no `pytest` suite yet — the highest-value next step given there are now
   write endpoints.
8. **Leaflet from a CDN.** `web/` loads Leaflet from unpkg, with an inline-SVG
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

1. **Add a `pytest` suite.** There are now write endpoints with validation
   rules — they deserve automated tests more than anything else here. Start
   with `admin` (validation rejects bad input) and `scheduler` (settings
   changes actually reach the timetable).
2. Add several days of ticket data → the forecast becomes real.
3. Add a held-out split so you can report honest forecast error.
4. Swap the lookup model for a gradient-boosted regressor behind the same
   `predict(route, hour)` signature.
5. Move `data/` to SQLite or Postgres — especially if the admin feature is
   going to be used on Render, where the filesystem is ephemeral.
6. Constrain the optimiser to a fixed fleet size and optimise within it.
7. Add an admin audit log (who changed what, when) once more than one person
   has the token.
