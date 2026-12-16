<div align="center">

# Fuel Route Optimizer

**The cheapest fuel stops between any two places in the United States: exact, measured, explained.**

[![CI](https://img.shields.io/badge/CI-lint%20%C2%B7%20types%20%C2%B7%20tests%20%C2%B7%20docker-2ea44f?logo=githubactions&logoColor=white)](../../actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-393%20offline%20%2B%2014%20live-2ea44f?logo=pytest&logoColor=white)](#testing)
[![Coverage](https://img.shields.io/badge/coverage-99%25-2ea44f)](#testing)
[![mypy](https://img.shields.io/badge/mypy-strict-2a6db2)](https://mypy.readthedocs.io/)
[![Ruff](https://img.shields.io/badge/lint-ruff-d7ff64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![OpenAPI](https://img.shields.io/badge/OpenAPI-3.0%20%C2%B7%20validated-6ba539?logo=openapiinitiative&logoColor=white)](#api-documentation-swagger)
<br>
[![Python](https://img.shields.io/badge/python-3.13-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![Django](https://img.shields.io/badge/django-6.1-0c4b33?logo=django&logoColor=white)](https://www.djangoproject.com/)
[![DRF](https://img.shields.io/badge/DRF-3.18-a30000)](https://www.django-rest-framework.org/)
[![uv](https://img.shields.io/badge/packaged%20with-uv-de5fe9?logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![Docker](https://img.shields.io/badge/docker-ready-2496ed?logo=docker&logoColor=white)](#run-with-docker)
[![Routing](https://img.shields.io/badge/routing-openrouteservice-e2001a)](https://openrouteservice.org/)

**Live:** [API docs](https://fuel-route-optimizer-9euc.onrender.com/api/docs) ·
[LA → NYC as a map](https://fuel-route-optimizer-9euc.onrender.com/api/v1/route?start=Los%20Angeles,%20CA&finish=New%20York,%20NY&format=html) ·
[the same as JSON](https://fuel-route-optimizer-9euc.onrender.com/api/v1/route?start=Los%20Angeles,%20CA&finish=New%20York,%20NY)
<br><sub>Free hosting: the first request after 15 idle minutes wakes the server (about a minute).</sub>

[Quick start](#quick-start) ·
[API docs](#api-documentation-swagger) ·
[Architecture](#architecture) ·
[Design decisions](#design-decisions) ·
[API reference](#api-reference) ·
[Accuracy & limits](#accuracy-and-known-limits)

</div>

---

```http
GET /api/v1/route?start=Los Angeles, CA&finish=New York, NY
```

The API takes a start and a finish anywhere in the US and returns the driving route, the
cheapest set of fuel stops along it and what the trip costs in fuel. The vehicle has a
500-mile range at 10 mpg (both configurable), and it can be routed as a **tractor-trailer**
(the default) or as a **car**. Add `&format=html` and the same plan comes back as a map.

<p align="center">
  <img src="docs/images/map.png" alt="Map page: Los Angeles to New York with 13 fuel stops marked on the route and the plan listed beside it" width="100%">
  <br><sub>The map page (<code>format=html</code>): Los Angeles → New York as a truck, 2,837 mi, 13 stops, $864.85. Real output.</sub>
</p>

### At a glance

| | |
|---|---|
| **Optimiser** | Exact: the Khuller–Malekian–Mestre dynamic program, which charges for each detour off the route. Checked against brute force with property-based tests. |
| **Provider calls** | **1** typical, **3** at most (the assignment: "one is ideal, two or three acceptable"). Repeats: **0**. |
| **Speed** | LA → NYC: 2.6 s (car) or 5.8 s (truck) cold, with detours measured on real roads; **134 ms** cached. |
| **Stations** | 6,738 priced stations, each placed by an offline build. 44% are pinned to the exact forecourt (p95 error 0.14 mi). Every method's error is measured. |
| **Vehicles** | `truck`: a US tractor-trailer at the federal limits, kept off parkways and low bridges. `car`: the car profile. |
| **Honesty** | Every result says how it was made: which detours were measured and which estimated, how sure each station's position is, which borders and ferries the route crosses. Each answer also reports what it cost in provider calls. |
| **Quality** | 393 offline tests (99% coverage) plus 14 live ones; mypy strict; ruff; validated OpenAPI; Docker image with a smoke test in CI. |

---

## Contents

1. [Quick start](#quick-start)
2. [API documentation (Swagger)](#api-documentation-swagger)
3. [Examples](#examples)
4. [Architecture](#architecture)
5. [Design decisions](#design-decisions)
6. [Vehicles: truck and car](#vehicles-truck-and-car)
7. [API reference](#api-reference)
8. [Accuracy and known limits](#accuracy-and-known-limits)
9. [Performance](#performance)
10. [Testing](#testing)
11. [Configuration](#configuration)
12. [Operations](#operations)
13. [Project layout](#project-layout)
14. [Rebuilding the data](#rebuilding-the-data)
15. [Data and attribution](#data-and-attribution)

---

## Quick start

You need Python 3.13+, [uv](https://docs.astral.sh/uv/) and a free
[openrouteservice](https://openrouteservice.org/dev/#/signup) API key (HeiGIT).

```bash
git clone https://github.com/NithishaVenkatesh/fuel-route-optimizer.git
cd fuel-route-optimizer
uv sync
export ORS_API_KEY=your-key
uv run python manage.py runserver
```

| Open | What |
|---|---|
| <http://127.0.0.1:8000/api/docs> | Swagger UI, where you can try every parameter |
| <http://127.0.0.1:8000/api/v1/route?start=Chicago,%20IL&finish=Denver,%20CO> | A plan as JSON |
| <http://127.0.0.1:8000/api/v1/route?start=Chicago,%20IL&finish=Denver,%20CO&format=html> | The same plan as a map |
| <http://127.0.0.1:8000/api/schema> | The OpenAPI 3 document |
| <http://127.0.0.1:8000/healthz> · <http://127.0.0.1:8000/readyz> | Liveness and readiness |

Nothing needs to be created first. There is no database and no migration, and all the data
the service needs is committed in [`data/`](data).

### Run with Docker

```bash
export ORS_API_KEY=your-key
docker compose up --build        # API on :8000 + Redis for the shared cache
```

The image runs gunicorn (2 workers × 8 threads) as a non-root user and loads the station
data before it forks. It has a `HEALTHCHECK`. CI builds the image and checks that it
starts and reports healthy.

### Deploy to Render

The live instance runs on Render's free tier from the same Dockerfile, redeploying on
every push to `main`.

| Setting | Value |
|---|---|
| Runtime | Docker (`./Dockerfile`), plan `free`, health check `/healthz` |
| `ORS_API_KEY` | your key (secret) |
| `DJANGO_SECRET_KEY` | a random string (secret) |
| `DJANGO_ALLOWED_HOSTS` | `.onrender.com` |
| `WEB_CONCURRENCY` | `1`: each worker holds ~220 MB of data, and the free tier has 512 MB |
| `PORT` | `8000` |

#### How it runs

```mermaid
flowchart LR
    client(["clients"])

    subgraph render["Render free tier (the live instance)"]
        rproxy["Render edge<br/>HTTPS"]
        subgraph rapi["container · non-root · health check /healthz"]
            rmaster["gunicorn --preload<br/>data loaded once"]
            rw["1 worker · 8 threads<br/>in-memory cache"]
            rmaster --> rw
        end
        rproxy --> rmaster
    end

    subgraph compose["docker compose (self-hosted)"]
        subgraph capi["api container · non-root · HEALTHCHECK"]
            cmaster["gunicorn --preload"]
            cw1["worker 1 · 8 threads"]
            cw2["worker 2 · 8 threads"]
            cmaster --> cw1 & cw2
        end
        redis[("redis:7 · LRU 256 MB<br/>shared cache · locks · budgets")]
        cw1 & cw2 <--> redis
    end

    client --> rproxy
    client --> cmaster
    rw & cw1 & cw2 --> ors["openrouteservice"]
```

Workers share the station arrays copy-on-write. With Redis (`REDIS_URL`), the route
cache, the single-flight locks and the daily call budgets are shared across workers.
Without it, as on the free instance, each process keeps its own in-memory cache, which
empties when the instance sleeps.

Any host that runs a container works the same way: the image takes its worker count
and port from `WEB_CONCURRENCY` and `PORT`.

---

## API documentation (Swagger)

Interactive docs are served at **`/api/docs`**, and the machine-readable OpenAPI 3
document is at **`/api/schema`**. Each parameter has a description, its default and its
limits. Each response has a typed schema and real examples: a recorded LA → NYC plan,
and an example for every error code.

<p align="center">
  <img src="docs/images/swagger.png" alt="Swagger UI for GET /api/v1/route, listing every parameter with its description and default" width="85%">
</p>

The documentation is held to the code in three ways:

- **Shape tests.** The documented response schema is written by hand
  ([`routing/serializers.py`](routing/serializers.py)), so tests check that a real
  response has exactly those fields, at every level
  (`test_the_documented_response_is_the_real_response`).
- **Example test.** The example in the docs is checked against the same schema.
- **Schema validation in CI.** CI runs
  `manage.py spectacular --validate --fail-on-warn`, so an invalid or ambiguous schema
  fails the build.

| Endpoint | Method | Purpose |
|---|---|---|
| `/api/v1/route` | `GET`, `POST` | Plan a trip. GET takes query parameters; POST takes the same fields as a JSON body. |
| `/api/docs` | `GET` | Swagger UI |
| `/api/schema` | `GET` | OpenAPI 3 (YAML, or JSON with `Accept: application/json`) |
| `/healthz` | `GET` | Liveness: the process is serving |
| `/readyz` | `GET` | Readiness: data loaded and API key set. Also returns the provider's remaining daily quota. |

---

## Examples

Each figure below comes from a real request to the live provider (December 2026 prices
sheet).

<details open>
<summary><b>Coast to coast, as a truck (the default) and as a car</b></summary>

```bash
curl "localhost:8000/api/v1/route?start=Los%20Angeles,%20CA&finish=New%20York,%20NY"
curl "localhost:8000/api/v1/route?start=Los%20Angeles,%20CA&finish=New%20York,%20NY&vehicle=car"
```

| | `vehicle=truck` | `vehicle=car` |
|---|---|---|
| Distance · drive time | 2,837.0 mi · 54.4 h | 2,794.4 mi · 44.7 h |
| Cheapest plan | 13 stops, **$864.85** | 11 stops, **$851.35** |
| Fewer-stops alternative | 6 stops, +$7.28 | 6 stops, +$5.53 |
| Provider calls (cold → cached) | 3 → 0 | 3 → 0 |
| Response time (cold → cached) | 5.8 s → 134 ms | 2.6 s → 134 ms |

</details>

<details>
<summary><b>Response, abridged</b></summary>

```jsonc
{
  "start":  {"label": "Los Angeles, CA", "lat": 34.05223, "lon": -118.24368},
  "finish": {"label": "New York, NY",    "lat": 40.66271, "lon": -73.93868},
  "distance_mi": 2837.0,
  "duration_h": 54.37,
  "ferry_mi": 0.0,
  "ferries": [],
  "fuel_stops": [
    {
      "sequence": 1, "opis_id": 72044,
      "name": "Maverik Country Store #709", "address": "I-40 Exit 163",
      "city": "Williams", "state": "AZ", "country": "US",
      "lat": 35.260934, "lon": -112.192876,
      "mile_marker": 431.5, "offroute_mi": 0.14,
      "detour_mi": 0.43, "detour_source": "road",
      "price_per_gallon": 3.219, "price_range": [3.219, 3.219],
      "gallons": "6.111", "cost": "19.67",
      "location_method": "chain_store", "location_uncertainty_mi": 0.2
    }
    // ... 12 more
  ],
  "fuel": {
    "purchased_gallons": "234.277", "purchased_cost": "694.90",
    "starting_fuel_used_gallons": "50.000", "starting_fuel_value": "169.95",
    "starting_fuel_reference_price": "3.399",
    "total_gallons": "284.277", "total_cost": "864.85",
    "arrival_fuel_gallons": "0.000"
  },
  "fewer_stops_alternative": {
    "stop_penalty_usd": 5.0, "extra_cost": "7.28",
    "fuel_stops": [ /* 6 stops */ ], "fuel": { /* same fields */ }
  },
  "route": {"polyline": "czynEhmupUVa@qH{GaA{@iEwDm@g@QSN[p@kAp@e..."},
  "meta": {
    "external_calls": 3, "geocode_calls": 0, "directions_calls": 1, "matrix_calls": 2,
    "cache_hits": [], "detour_mode": "road", "vehicle": "truck",
    "candidates_considered": 341,
    "timings_ms": {"resolve": 592.5, "route": 2341.5, "match": 60.1,
                   "optimise": 91.1, "detours": 2436.4, "total": 5557.8},
    "warnings": ["fuel stops are chosen by price and are not checked for truck access; some may not fit a tractor-trailer"]
  }
}
```

</details>

<details>
<summary><b>Truck vs car where it matters: Washington, DC → the Empire State Building</b></summary>

```bash
curl "localhost:8000/api/v1/route?start=Washington,%20DC&finish=40.7484,-73.9857"              # truck
curl "localhost:8000/api/v1/route?start=Washington,%20DC&finish=40.7484,-73.9857&vehicle=car"
```

| | truck | car |
|---|---|---|
| Distance | **307.1 mi** | **229.7 mi** |
| Fuel cost | $100.09 | $74.87 |

The car takes the Holland and Lincoln tunnels. A 13.5 ft, 80,000 lb truck is not allowed
on the parkways or under the low bridges, so it crosses the Hudson up at the Tappan Zee.

</details>

<details>
<summary><b>A ferry on the route: Cape May, NJ → Lewes, DE</b></summary>

```bash
curl "localhost:8000/api/v1/route?start=Cape%20May,%20NJ&finish=Lewes,%20DE"
curl "localhost:8000/api/v1/route?start=Cape%20May,%20NJ&finish=Lewes,%20DE&avoid_ferries=true"
```

| | default | `avoid_ferries=true` |
|---|---|---|
| Distance | 23.9 mi, **16.2 of them by ferry** | 165.9 mi by road |
| Fuel cost | $2.61 (ferry miles burn no fuel) | $56.41 |
| Warning | `the route crosses 16 mi by ferry (mile 6-23); ferry miles use no fuel and fares are not included; add avoid_ferries=true for a road-only route` | |

</details>

<details>
<summary><b>A route through Canada: Detroit, MI → Buffalo, NY</b></summary>

```bash
curl "localhost:8000/api/v1/route?start=Detroit,%20MI&finish=Buffalo,%20NY"
curl "localhost:8000/api/v1/route?start=Detroit,%20MI&finish=Buffalo,%20NY&stay_in_us=true"
```

| | default | `stay_in_us=true` |
|---|---|---|
| Distance | 272.8 mi, through Ontario | 359.3 mi, through Ohio and Pennsylvania |
| Warning | `the route passes through Canada for 185 mi (mile 64-249); add stay_in_us=true for a route that does not` | |

A stop that falls in Canada has `"country": "CA"` and gets its own warning. Prices for
Canadian stations are in USD per gallon, like the rest of the sheet. That was checked:
their median, $4.45, matches Canadian diesel converted to US units.

</details>

<details>
<summary><b>Other inputs and constraints</b></summary>

```bash
# Every input form, offline: coordinates, ZIP, "City, ST" and its variants
curl "localhost:8000/api/v1/route?start=41.8781,-87.6298&finish=46204"
curl "localhost:8000/api/v1/route?start=Chicago%20IL&finish=Indianapolis,%20Indiana"

# Free text: geocoded (1 call each, cached 30 days; two are sent concurrently)
curl "localhost:8000/api/v1/route?start=1600%20Pennsylvania%20Ave%20NW,%20Washington&finish=Times%20Square"

# Start a quarter full, stop at most 8 times (Seattle → Miami needs at least 7)
curl "localhost:8000/api/v1/route?start=Seattle,%20WA&finish=Miami,%20FL&start_fuel=0.25&max_stops=8"

# The same, in gallons, with each stop weighed at $10
curl "localhost:8000/api/v1/route?start=Seattle,%20WA&finish=Miami,%20FL&start_fuel_gal=12.5&stop_penalty_usd=10"

# Never measure detours (one provider call); GeoJSON instead of a polyline
curl "localhost:8000/api/v1/route?start=Boise,%20ID&finish=Omaha,%20NE&detour_mode=estimate&geometry=geojson"

# POST, JSON body
curl -X POST localhost:8000/api/v1/route -H 'Content-Type: application/json' \
     -d '{"start": "Austin, TX", "finish": "Nashville, TN", "vehicle": "car"}'
```

| Request | Result |
|---|---|
| `start=Honolulu, HI&finish=Hilo, HI` | `422 no_drivable_route` |
| `start=Toronto, ON&finish=Chicago, IL` | `422 outside_usa`, decided offline with no provider call |
| Seattle → Miami with `start_fuel=0.25&max_stops=4` | `422 max_stops_too_low`: "this trip needs at least 7", with `"min_stops_needed": 7` |
| `start_fuel=0.5&start_fuel_gal=10` | `400 invalid_request`: give one or the other |

</details>

---

## Architecture

### System context

```mermaid
flowchart LR
    user(["Client<br/>curl · app · browser"])

    subgraph svc["Fuel Route Optimizer (Django + DRF, gunicorn)"]
        api["HTTP API<br/>/api/v1/route · /api/docs"]
        core["Planner<br/>exact optimiser"]
        mem[("In-memory data<br/>6,738 stations · places · ZIPs · US boundary")]
    end

    cache[("Cache<br/>Redis, or in-process")]
    ors["openrouteservice (HeiGIT)<br/>directions · matrix · Pelias geocoder"]
    tiles["OpenStreetMap tiles"]

    user -- "GET / POST" --> api
    api --> core
    core --> mem
    core <-- "routes 7 d · geocodes 30 d<br/>detours · locks · budgets" --> cache
    core -- "1 call typical, 3 at most" --> ors
    user -. "map page only" .-> tiles
```

### Components

Each layer only calls the one below it. The optimiser and the geometry code have no
Django imports, so they can be tested in isolation and reused.

```mermaid
flowchart TB
    subgraph http["HTTP layer · routing/"]
        views["views.py<br/>RouteView · healthz · readyz"]
        ser["serializers.py<br/>RouteQuery in · TripOut docs"]
        pres["presenters.py<br/>Trip → JSON"]
        tpl["templates/map.html<br/>Leaflet map"]
        oapi["openapi.py<br/>responses · examples"]
        mw["middleware.py<br/>request IDs · access log"]
    end

    subgraph services["Services · routing/services/"]
        planner["planner.py<br/>Planner · TripRequest · Trip"]
        routes["routes.py<br/>RouteService: cache · single-flight<br/>budgets · split · snap · road_detours"]
        odo["odometer.py<br/>route miles ↔ driven miles"]
        snap["snap.py<br/>nearest on-road point"]
    end

    subgraph opt["Optimiser · routing/optimizer/"]
        dp["dp.py<br/>exact DP with detours"]
        types["types.py<br/>Candidate · Plan · Infeasible"]
    end

    subgraph geo["Geometry · routing/geo/"]
        corridor["corridor.py<br/>STRtree corridor match"]
        detour["detour.py<br/>calibrated detour curve"]
        endpoints["endpoints.py<br/>parse start / finish"]
        places["places.py<br/>offline places · ZIPs"]
    end

    subgraph up["Provider · routing/upstream/"]
        ors["ors.py<br/>OrsClient: directions · matrix · geocode<br/>retries · typed errors · truck profile"]
        poly["polyline.py<br/>decode / encode"]
    end

    subgraph data["Data · routing/data/ + data/"]
        stations["stations.py<br/>StationStore (numpy)"]
        files[("stations.csv · places.csv.gz<br/>zcta.csv.gz · us_boundary.wkb")]
    end

    wiring["wiring.py<br/>process singletons"]

    views --> ser & pres & oapi
    views --> wiring --> planner
    pres --> tpl
    planner --> routes & odo & dp & corridor & detour & stations
    routes --> ors & snap & endpoints
    endpoints --> places
    ors --> poly
    dp --> types
    stations & places --> files
```

### One request, end to end

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant V as RouteView
    participant P as Planner
    participant R as RouteService
    participant K as Cache
    participant O as openrouteservice

    C->>V: GET /api/v1/route?start=…&finish=…
    V->>V: validate (RouteQuery)
    V->>P: plan(TripRequest)
    P->>R: resolve_pair(start, finish)
    Note over R: coords · ZIP · "City, ST" resolve offline (0 calls)
    opt free-text address
        R->>K: geocode cached?
        R->>O: Pelias search (both ends concurrently)
    end
    P->>R: route(a, b, vehicle, stay_in_us, avoid_ferries)
    R->>K: route cached? (~100 m grid)
    alt miss
        R->>K: add lock (single-flight)
        R->>O: directions (+ waytype, countryinfo extras)
        O-->>R: geometry · distance · ferries · countries
        R->>K: store 7 days, release lock
    end
    P->>P: odometer → match stations → optimise (estimated detours)
    loop at most 2 rounds, within 3 calls per request
        P->>R: road_detours(chosen stops + closest rivals)
        R->>K: per-station detours cached?
        R->>O: one matrix call (≤ 29 stations)
        P->>P: re-optimise with measured detours
    end
    P->>P: account costs · fewer-stops alternative · warnings
    P-->>V: Trip
    V-->>C: JSON, or the HTML map
```

### Inside the planner

```mermaid
flowchart TD
    A["TripRequest"] --> B["Resolve endpoints<br/>offline, else geocode"]
    B --> C["Fetch route<br/>truck or car profile; optional<br/>avoid borders / ferries"]
    C --> D["Odometer<br/>route miles → driven miles<br/>(ferry miles burn no fuel)"]
    D --> E["Corridor match<br/>stations within corridor_mi + their uncertainty<br/>one candidate per pass of the route"]
    E --> F["Drop stations passed while on a ferry"]
    F --> G["Estimate each detour<br/>calibrated curve"]
    G --> H["Exact DP<br/>min cost, optional max_stops, stop penalty"]
    H --> I{"detour_mode<br/>= road?"}
    I -- no --> M
    I -- yes --> J{"chosen stops all<br/>measured?"}
    J -- yes --> M
    J -- no --> K{"calls left<br/>(≤ 3 per request)?"}
    K -- no --> W["warn: some detours estimated"] --> M
    K -- yes --> L["One matrix call: chosen stops<br/>and their cheapest rivals"] --> H2["Re-optimise with<br/>measured detours"] --> J
    M["Account<br/>gallons · cost · starting fuel value · arrival fuel"]
    M --> N["Fewer-stops alternative<br/>same candidates, $5 per stop, no extra call"]
    N --> O["Warnings<br/>borders · ferries · estimated detours · truck access"]
    O --> P["Trip"]
```

---

## Design decisions

Each decision lists the problem, the choice made, the alternatives considered and the
evidence for the choice. Numbers come from measurements in this repository, not
assumptions.

### 1. An exact optimiser, not a heuristic

**Problem.** This is the fixed-path gas station problem: given a route, stations along it
with prices, a tank capacity *U* and the start fuel, choose where to stop and how much to
buy so as to minimise cost.

**Choice.** The dynamic program of Khuller, Malekian & Mestre, *To Fill or Not to Fill*
(ACM TALG 2011, §2.1), in [`routing/optimizer/dp.py`](routing/optimizer/dp.py).

- **Why a DP.** Real stations sit off the road, so stopping costs a detour out and back.
  The distance from stop *i* to stop *j* becomes `pos_j − pos_i + d_i + d_j`, which is
  no longer a line, so the paper's O(n log n) greedy is no longer exact.
- **Why it stays small.** Lemma 2.1: for a fixed sequence of stops, you fill up if the
  next stop is pricier, otherwise you buy just enough to reach it. So you arrive at a
  stop either empty, or with *U − dist(w, u)* after filling at some cheaper *w*. That
  makes the state space finite: (stop, where you last filled).
- **Speed.** The "go to a cheaper station next" choice becomes a suffix minimum over
  successors sorted by distance. That gives O(n · W log W), and 300 stations plan in
  about 12 ms.
- **Extras, also exact.** A stop cap (`max_stops`, the paper's Δ) and a per-stop penalty
  (`stop_penalty_usd`) are both handled inside the DP, not as filters on its output.
- **Starting fuel** is a free virtual station placed *U − start* miles before the origin.
  "Empty" means on reserve: just enough to reach the nearest pump at the edge of the
  corridor, so a stop off the road at the origin is always reachable.

**Alternatives.**

- Greedy "cheapest in range": not optimal.
- The paper's greedy: exact only when every station is on the route.
- MILP: exact, but needs a solver and is slower.
- Price-sorted heuristics: not optimal.

**Evidence.**

- Property-based tests (hypothesis) check the DP against a brute-force oracle over fuel
  levels, covering detours, stop caps and penalties.
- They also check it against an independent implementation of the paper's greedy
  ([`tests/reference_greedy.py`](tests/reference_greedy.py)) on instances where every
  station is on the route.
- Ties break the same way in every solver, so the *plans* match, not just the costs.

**The default is the true optimum** (`stop_penalty_usd=0`). With prices falling along the
route, the cheapest plan can include several small top-ups that each save a few cents.
So every response also carries a **fewer-stops alternative**: the same trip with each
stop weighed at $5, with its extra cost. It reuses the same candidates and makes no extra
call. On LA → NYC: 13 stops for $864.85, or 6 stops for $7.28 more.

### 2. Detours: measured on real roads, with a calibrated fallback

**Problem.** Leaving the route to fuel costs fuel. The straight-line distance to a station
does not tell you how far you'll actually drive to get there.

**Choice.** Two layers:

1. **A calibrated estimate** ([`routing/geo/detour.py`](routing/geo/detour.py)). It is a
   monotone piecewise-linear curve fitted to 1,747 real detours, measured with the
   provider's matrix service at OSM stations along 31 US routes. Each detour is
   `road(A→S) + road(S→B) − road(A→B)`, with A and B on the route either side of S.
2. **Measurement** (`detour_mode=road`, the default):
   - plan with the estimate;
   - measure the chosen stops and their cheapest nearby rivals in one matrix call
     (up to 29 stations);
   - re-plan;
   - measure a second time only if the new plan picked an unmeasured station.

   Measurements are cached per station and stretch of road.

**Evidence: the curve against the obvious alternatives** (five-fold cross-validation,
holding out whole routes).

| model | MAE, d ≤ 3 mi | MAE, all | P90 error |
|---|---|---|---|
| flat 2d × 1.3 | 1.14 mi | 2.86 mi | 8.8 mi |
| banded factors 1.1 / 1.25 / 1.4 | 1.12 | 3.24 | 10.4 |
| **this curve** | **1.05** | **1.93** | **5.0** |

Short detours are the *most* roundabout: a pump right beside the interstate still costs
an off-ramp, a turn and an on-ramp, about 1.8× the straight line. Long ones fall below
2× because you rarely come back the way you went. That matches the literature (Giacomin &
Levinson 2015; Boscoe et al. 2012).

Even so, two stations the same distance off the route can differ by 4×, which is why
measuring matters. One LA → NYC stop estimated at 0.08 mi turned out to be 6.17 mi by road.

### 3. A provider-call budget: one call typical, three at most

**Problem.** The assignment: "one call to the map/route API is ideal, two or three is
acceptable". The free tier allows 2,000 routes, 500 matrices and 3,000 geocodes a day.

**Choice.**

| Request | Calls |
|---|---|
| Repeated (cached) | **0** |
| Coordinates, ZIP or "City, ST", no stop needed | **1** directions |
| Typical long trip, detours measured | 1 directions + 1–2 matrix (**≤ 3**) |
| Two free-text addresses | 2 geocodes + 1 directions; detours estimated (**3**) |
| Trip over the provider's 6,000 km limit (e.g. Key West → Anchorage) | +1 directions |
| Endpoint more than 350 m from any road | +1 directions, and the response says how far it moved |

- **Geocoding is mostly offline.** Coordinates, ZIPs and city + state in every common
  form resolve locally against Census 2024 places, ZCTAs and GeoNames. "Toronto, ON" is
  refused offline rather than silently geocoded to Toronto, Ohio.
- **Detour measuring only spends what's left** of the 3-call cap. If the cap is
  reached, the estimate is used and the response says so.
- **The 6,000 km limit** applies to the *sum of straight-line distances between
  waypoints*, not to road distance (`RoutingService.calculateTotalDistance` in the ORS
  source). The longest straight line inside the lower 48 is about 4,600 km, so every
  lower-48 trip is one call. Only Alaska trips of that length are split, at an on-road
  midpoint.
- **Retries count as calls.** Upstream 429 and 5xx responses are retried once, and the
  retry is charged to the daily budget, as the provider would charge it.
- **Daily budgets** (1,900 / 450 / 2,900 by default) stop requests before the provider
  would start refusing them.

#### Provider calls per request

```mermaid
flowchart LR
    S(["request"]) --> Q1{"start / finish<br/>free text?"}
    Q1 -- "coords · ZIP · City, ST" --> R0["0 geocodes"]
    Q1 -- "address" --> R1["1 geocode each<br/>(cached 30 days)"]
    R0 & R1 --> Q2{"route<br/>cached?"}
    Q2 -- yes --> D0["0"]
    Q2 -- no --> Q3{"straight-line legs<br/>> 6,000 km?"}
    Q3 -- "no (all of the lower 48)" --> D1["1 directions"]
    Q3 -- "yes (e.g. Key West → Anchorage)" --> D2["2 directions,<br/>split at an on-road point"]
    D0 & D1 & D2 --> Q4{"endpoint > 350 m<br/>from a road?"}
    Q4 -- yes --> D3["+1 directions after snapping"]
    Q4 -- no --> M{"detour_mode=road and<br/>calls used < 3?"}
    D3 --> M
    M -- yes --> X["1-2 matrix calls,<br/>only up to 3 in total"]
    M -- no --> Y["calibrated estimate,<br/>no call"]
```

### 4. Cache and single-flight

- **Routes** are cached for 7 days on a ~100 m grid, keyed by vehicle and by the border
  and ferry options.
- **Geocodes** are cached for 30 days. **Detours** are cached per station and stretch of
  road.
- **Single-flight.** An atomic `cache.add` lock means a burst of identical requests makes
  one upstream call. The others wait for the result, and take over if the first request
  fails.
- **Backends.** Redis when `REDIS_URL` is set, so the cache, locks and budgets are shared
  across workers; in-process memory otherwise.

### 5. Station locations: built offline, and every method measured

**Problem.** The sheet gives names and addresses such as `I-44, EXIT 283` or
`US-79/SR-6 & FM-485`, but no coordinates. Geocoding 6,738 rows through a free API on
each request is not possible, and street geocoders do poorly on "exit 283" anyway.

**Choice.** An offline build (`manage.py build_stations`) places each station by the most
reliable method that works (see the cascade below) and
records how it was placed. The result is committed as `data/stations.csv`, so the
service never needs OSM or a geocoder at run time.

#### Offline data build

The price sheet has names and addresses but no coordinates. Every station is placed once,
offline, so a request never geocodes a station.

```mermaid
flowchart LR
    sheet[/"fuel_prices.csv<br/>8,151 rows · OPIS"/] --> prices["prices.py<br/>dedupe → 6,738 stations<br/>median price + range"]
    osm_exits[/"OSM motorway junctions<br/>per state"/] --> exits["exits.py<br/>(state, road, exit) index"]
    osm_fuel[/"OSM amenity=fuel"/] --> pois["pois.py<br/>forecourt index"]
    atp[/"AllThePlaces<br/>chain store locators"/] --> chains["pois.py<br/>store-number index"]
    osm_roads[/"OSM roads near each town"/] --> roads["road_place.py<br/>crossings · on-road forecourts"]
    census[/"Census places · ZCTAs · boundary<br/>GeoNames"/] --> placesb["build_places.py<br/>build_boundary.py"]
    overrides[/"station_overrides.csv<br/>8 hand-pinned, sourced"/]

    prices & exits & pois & chains & roads & placesb & overrides --> locate["locate.py<br/>placement cascade"]
    locate --> out[("data/stations.csv<br/>lat · lon · method · uncertainty")]
    placesb --> pl[("places.csv.gz · zcta.csv.gz<br/>us_boundary.wkb")]
    out & atp --> measure["measure_placement.py<br/>p95 error per method"]
    measure -. "sets the uncertainty table" .-> locate
```

#### Station placement cascade

Methods are tried from most to least precise, and the first one that succeeds wins. The
uncertainty attached to each method is its **measured** 95th-percentile error (table
below).

```mermaid
flowchart TD
    s(["station from the sheet"]) --> o{"hand-pinned<br/>override?"} -- yes --> O["override · ±0.1 mi"]
    o -- no --> e{"exit in address and<br/>same-brand forecourt ≤ 1 mi?"} -- yes --> EP["exit_poi · ±0.2 mi"]
    e -- no --> c{"brand + store # in the<br/>chain's own locator?"} -- yes --> CS["chain_store · ±0.2 mi"]
    c -- no --> p{"brand + store # on an<br/>OSM forecourt?"} -- yes --> PS["poi_store · ±0.1 mi"]
    p -- no --> u{"only store of the brand<br/>≤ 5 mi (locator)?"} -- yes --> CU["chain_unique · ±0.8 mi"]
    u -- no --> x{"exit or mile marker<br/>found?"} -- yes --> EX["exit · ±3.2 mi<br/>mile_marker · ±1.5 mi"]
    x -- no --> r{"address roads<br/>found in OSM?"}
    r -- "forecourt at crossing" --> CP["crossing_poi · ±2.5 mi"]
    r -- "one forecourt on road" --> RP["road_poi · ±9.0 mi"]
    r -- "no forecourt" --> n{"only same-name<br/>station ≤ 5 mi?"}
    n -- yes --> PN["poi_name · ±5.2 mi"]
    n -- "no, roads cross" --> CR["crossing · ±3.8 mi"]
    n -- "no" --> T["town · ±7.8 mi"]
```

**Every method's error is measured, and no method grades itself**
([`scripts/measure_placement.py`](scripts/measure_placement.py)):

- Every method is checked against stations matched by store number in the chain's own
  store locator (AllThePlaces).
- The locator rules themselves are checked against stations pinned to an OSM forecourt.
- The two sources are independent, and they agree within 0.14 mi for 95% of 970
  stations.

| method | share | how | median | p95 | > 1 mi off |
|---|---|---|---|---|---|
| `exit_poi` | 24.1% | same-brand OSM forecourt at the matched motorway exit | 0.03 | **0.14** | 1.7% |
| `chain_store` | 17.4% | same brand and store number in the chain's own locator | 0.03 | **0.14** | 1.6% |
| `poi_store` | 2.0% | same brand and store number on an OSM forecourt | 0.02 | **0.05** | 0.0% |
| `chain_unique` | 7.4% | the only store of the brand within 5 mi of the town (locator) | 0.03 | 0.78 | 5.0% |
| `exit` | 18.4% | OSM `motorway_junction` with that road and exit number | 0.27 | 3.12 | 18.2% |
| `mile_marker` | 0.2% | nearest exit to the marker | | not measurable (1 sample) | |
| `crossing_poi` | 3.1% | same-brand forecourt where the address's roads cross | 0.03 | 2.42 | 15.5% |
| `road_poi` | 2.7% | the only same-brand forecourt on the address's road in town | 0.03 | 8.92 | 19.6% |
| `poi_name` | 2.5% | the only OSM station of that name near the town | 0.03 | 5.18 | 16.2% |
| `crossing` | 5.2% | where the address's roads cross | 0.50 | 3.76 | 34.5% |
| `town` | 16.9% | the town centre | 1.97 | 7.73 | 75.3% |
| `override` | 0.1% | hand-pinned from a cited source (8 rows) | | per row | |

How the measured error is used:

- **It widens that station's corridor.** A station placed only by its town can still
  match a route through that town.
- **It is shown.** Each stop carries `location_uncertainty_mi`, and the map draws a
  dashed circle of that size around stations placed only roughly.
- **It fixed mistakes.** Some methods are usually exact but sometimes badly wrong
  (`road_poi`: median 0.03 mi, p95 8.9 mi), which is why the p95 is used, not the
  median. Measuring also caught three hand-pinned rows that were 6–14 mi off.
- **It ruled one method out.** "The point on the station's road nearest the town centre"
  tested worse than the town centre itself, so it is not used.

**Prices.**

- Some stations appear several times in the sheet with different quotes. Each station
  gets the median quote, and the response shows the `price_range`.
- Repeats of the same quote under a variant name are not counted twice.
- Quotes outside $1–$10 are rejected as typos.

### 6. Matching stations to the route

- **Search.** An STRtree over the route's *segments* (not vertices), in an equal-area
  projection (EPSG:5070). A station halfway along a 100-mile straight segment is found
  just like one beside a vertex.
- **Exact distances.** The projection only shortlists candidates. Every distance is then
  measured on the sphere (haversine), so there is no projection error, Alaska included.
- **Positions along the route** are measured on the full route line, not the simplified
  search line. They therefore agree with ferry spans and detour gates to within
  0.002 mi typically. Before this fix, simplification put them up to 1.6 mi apart.
- **Each pass counts.** A route that passes the same station twice (an out-and-back)
  gets two candidates at two positions.

### 7. Ferries burn no fuel

**Problem.** Some fastest routes include a ferry (Cape May → Lewes), and Alaska without
Canada is reached by the Alaska Marine Highway. A plan that counts ferry miles as
driving buys fuel the vehicle never burns. It can also call a trip infeasible when it
isn't.

**Choice.**

- **Same call.** The directions call asks for `extra_info: waytype`, so ferry stretches
  arrive with the route at no extra cost.
- **The optimiser plans on driven miles.** An `Odometer`
  ([`routing/services/odometer.py`](routing/services/odometer.py)) maps route miles to
  driven miles, and stations reached only while on the ferry are dropped.
- **Positions shown stay in route miles.** A "no fuel in range" gap is reported back in
  route miles too.
- **Ferries are allowed by default,** because they are part of the fastest route and the
  assignment does not exclude them. `avoid_ferries=true` gives a road-only route. The
  response lists each crossing (`ferries`, `ferry_mi`) and warns that fares are not
  included.

### 8. Borders: reported, avoidable

**Problem.** The fastest route between two US points can cross Canada (Detroit → Buffalo
through Ontario), and Alaska can only be driven to through Canada.

**Choice.**

- **Same call.** The route call also asks for `extra_info: countryinfo`, so the stretches
  abroad are known with no extra call.
- **Reported.** The response warns how many miles are abroad and where, and each stop
  carries its `country`.
- **Avoidable.** `stay_in_us=true` asks the router never to cross a border.
- **Endpoints must be in the US.** They are checked offline against the Census
  boundary.

### 9. What the total cost means

- **Fuel bought** is charged at each station's price, per stop, rounded to the cent.
- **Starting fuel that gets burned** is charged too, at the cheapest price within 25 mi
  of the start. That is what a driver filling up before leaving would plausibly have
  paid.
- **Fuel left on arrival** is reported (`arrival_fuel_gallons`) but not charged.
- **Detours** are charged as the fuel they burn.

So `total_cost` is the price of the fuel this trip uses, whatever the starting tank. All
money and gallon values are decimal strings, so no floating-point rounding reaches the
client.

### 10. Small responses, one geometry

The route comes back once, as a Google encoded polyline (precision 5) by default. LA →
NYC is 80 KB, against 413 KB as GeoJSON. `geometry=geojson` returns a LineString
instead. The map page decodes the polyline in the browser. Responses are gzipped when
the client accepts it.

### 11. No database

Station data is a file loaded once per process into numpy arrays (well under a megabyte
for 6.7k rows). Caching goes to Redis or memory. With no persistent state there is
nothing to migrate, back up or keep consistent, and `--preload` lets gunicorn workers
share the arrays.

### 12. Errors are typed, and every failure says why

- The provider client maps every failure to a typed error: `NoRoute`, `PointNotRoutable`,
  `RouteTooLong` or `Unavailable`.
- The view turns each into a stable error code with useful fields: where the fuel gap
  is, how many stops the trip needs, which input field is wrong.
- Nothing is reported as a bare 500. A property test feeds arbitrary input and checks
  that the API never returns one.
- The API key travels in a header and is never logged.

---

## Vehicles: truck and car

Both vehicles share the 500 mi range and 10 mpg (configurable) and the same exact
optimiser. They differ in how the route is drawn:

| | `vehicle=truck` (default) | `vehicle=car` |
|---|---|---|
| Routing profile | `driving-hgv` with `vehicle_type=hgv` | `driving-car` |
| Dimensions sent to the router | height 4.11 m (13.5 ft) · width 2.59 m (8.5 ft) · length 21.95 m (72 ft) · weight 36.29 t (80,000 lb) · axle load 9.07 t (20,000 lb): the US federal limits | none |
| Avoids | truck-banned parkways, low bridges, weight-limited roads | nothing beyond the car profile |
| Detour measurement | matrix on the hgv profile (the matrix API accepts no dimensions) | matrix on the car profile |
| Extra warning | stops are chosen by price and are not checked for truck access | none |

**Why truck is the default.** 10 mpg and a 500-mile range describe a truck, not a car.
The truck profile is also the conservative choice: a truck route is legal for a car, but
a car route may not be legal for a truck.

**Measured differences.**

| Trip | car | truck, no dimensions | truck, height only | truck, all limits |
|---|---|---|---|---|
| Los Angeles → New York | 2,789 mi | 2,775 mi | | 2,836 mi |
| New York → Boston | 214 mi | 221 mi | | 218 mi |
| Washington, DC → Empire State | 229.9 mi | 235.7 mi | 243.2 mi | **307.2 mi** |

**Detours are the same for both.** Across 82 stations on 3 truck routes, car and hgv
matrix detours differed by a median of 0.00 mi, and 90% were within 0.1 mi. The
estimator's error was the same for both (p50 0.31 vs 0.32 mi), so one calibration serves
both vehicles.

**Truck access at stations is not checked**, and the response says so. The sheet does
not say whether a tractor-trailer can pull in, so this was checked against OSM:

- 36% of the sheet's stations are truck-stop chains (Love's, Pilot, Flying J, TA, Petro,
  Quarles, ...). 89% of those have a truck-tagged pump in OSM within 0.25 mi.
- Of the other stations, only 28% are tagged for trucks, 1% say "no trucks", and **71%
  are not tagged either way**.

Filtering on unknown data would mostly remove stations for lack of a tag, not because
trucks can't use them. So every truck plan carries a warning instead.

---

## API reference

### Parameters

`GET` takes them as query parameters and `POST` as a JSON body; the same rules apply to
both.

| Name | Type | Default | Rules | Meaning |
|---|---|---|---|---|
| `start` | string | **required** | ≤ 200 chars | `"lat,lon"`, ZIP (`60601`, `60601-1234`), `"City, ST"`, `"City ST"`, `"City, State"`, `"City, ST 60601"`, `"…, USA"`, all offline; otherwise free text, geocoded |
| `finish` | string | **required** | ≤ 200 chars | same forms as `start` |
| `vehicle` | enum | `truck` | `truck`, `car` | routing profile; see [Vehicles](#vehicles-truck-and-car) |
| `start_fuel` | number | `1` | 0–1 | fraction of a tank at the start |
| `start_fuel_gal` | number | | 0–tank (50) | the same in gallons; not with `start_fuel` |
| `max_stops` | integer | none | 0–30 | the most stops allowed; the cheapest plan within it |
| `stop_penalty_usd` | number | `0` | 0–100 | weigh each stop at this many dollars inside the optimisation |
| `detour_mode` | enum | `road` | `road`, `estimate` | measure the chosen detours on real roads, or use the calibrated curve (no extra call) |
| `corridor_mi` | number | `3` | 0.25–15 | how far off the route a station may be, plus its placement uncertainty |
| `stay_in_us` | boolean | `false` | | route without crossing a national border |
| `avoid_ferries` | boolean | `false` | | route by road only |
| `geometry` | enum | `polyline` | `polyline`, `geojson` | the form of `route` |
| `format` | enum | `json` | `json`, `html` | the API response, or the interactive map |

### Response

| Field | Type | Meaning |
|---|---|---|
| `start`, `finish` | object | `label` (how the input was understood), `lat`, `lon` |
| `distance_mi` | number | route length, ferries included |
| `duration_h` | number | the router's driving time |
| `ferry_mi` | number | miles carried by ferry (no fuel burned) |
| `ferries` | `[[from, to], …]` | route miles of each crossing |
| `fuel_stops[]` | array | the cheapest plan, in driving order (below) |
| `fuel` | object | totals for that plan (below) |
| `fewer_stops_alternative` | object \| null | `stop_penalty_usd`, `extra_cost`, `fuel_stops`, `fuel`; present when weighing each stop at $5 gives fewer stops |
| `route` | object | `polyline` or `geojson` |
| `meta` | object | how the answer was made (below) |

**`fuel_stops[]`**

| Field | Meaning |
|---|---|
| `sequence` | 1-based, in driving order |
| `opis_id`, `name`, `address`, `city`, `state` | as in the price sheet |
| `country` | `US` or `CA` |
| `lat`, `lon` | where the station was placed |
| `mile_marker` | route miles from the start |
| `offroute_mi` | straight-line distance from the route |
| `detour_mi` | extra miles driven, out and back |
| `detour_source` | `road` (measured) or `estimate` |
| `price_per_gallon` | USD, the median of the sheet's quotes |
| `price_range` | `[min, max]` of those quotes |
| `gallons`, `cost` | what to buy there, and what it costs (decimal strings) |
| `location_method` | how the station was placed (see [decision 5](#5-station-locations-built-offline-and-every-method-measured)) |
| `location_uncertainty_mi` | the measured p95 error of that method |

**`fuel`**

| Field | Meaning |
|---|---|
| `purchased_gallons`, `purchased_cost` | fuel bought at the stops |
| `starting_fuel_used_gallons`, `starting_fuel_value` | starting fuel burned, and its value |
| `starting_fuel_reference_price` | the price used to value it: cheapest within 25 mi of the start |
| `total_gallons` | fuel burned, detours included |
| `total_cost` | `purchased_cost + starting_fuel_value` |
| `arrival_fuel_gallons` | left in the tank at the finish; not charged |

**`meta`**

| Field | Meaning |
|---|---|
| `external_calls` | provider calls this request made: `geocode_calls + directions_calls + matrix_calls` |
| `cache_hits` | what came from the cache (`geocode`, `route`, `detours`) |
| `detour_mode`, `vehicle` | as requested |
| `candidates_considered` | stations in the corridor that the optimiser weighed |
| `timings_ms` | `resolve`, `route`, `match`, `optimise`, `detours`, `total` |
| `warnings` | anything the plan's reader should know (below) |

### Warnings

| Warning | When |
|---|---|
| `the route crosses N mi by ferry (mile a-b); ferry miles use no fuel and fares are not included; …` | the route includes a ferry |
| `the route passes through Canada for N mi (mile a-b); add stay_in_us=true …` | the route leaves the US |
| `stop n (NAME, City, PROV) is in Canada` | a chosen stop is in Canada |
| `N of M stop detours estimated, not measured: <why>` | road mode could not measure every chosen stop: out of calls, unreachable station, or replanned after 2 rounds |
| `road detours unavailable (…); used the calibrated estimate` | the matrix service failed; the plan still succeeds |
| `fuel stops are chosen by price and are not checked for truck access; …` | truck plans with at least one stop |
| `no road within 350 m of the start; routed from the nearest on-road point X mi away` | an endpoint had to be snapped |
| *(router's own warnings)* | passed through, e.g. "There may be restrictions on some roads" |

### Errors

Every error has the shape `{"error": {"code": "...", "message": "...", ...}}`.

| Status | Code | When | Extra fields |
|---|---|---|---|
| 400 | `invalid_request` | a parameter is missing, mistyped or out of range | `fields` |
| 400 | `invalid_location` | a ZIP or place that can't be found | |
| 422 | `outside_usa` | an endpoint outside the US (`Toronto, ON` is caught offline) | |
| 422 | `no_drivable_route` | no road between the points (Honolulu), or none that respects `stay_in_us` / `avoid_ferries` | |
| 422 | `no_fuel_in_range` | a stretch longer than the range with no station | `gap_start_mi`, `gap_end_mi` |
| 422 | `max_stops_too_low` | drivable, but not within the cap | `min_stops_needed` |
| 422 | `route_too_long` | over the provider's distance limit even after splitting | |
| 429 | | the per-client throttle (`THROTTLE_RATE`, default 60/min) | |
| 503 | `upstream_unavailable` | the provider is down or rate-limiting, or today's call budget is spent | |

---

## Accuracy and known limits

These limits are documented on purpose, and each one shows up in the response where it
applies.

| Limit | Effect | How it is surfaced |
|---|---|---|
| **Prices are a snapshot** | the sheet as given; no live prices | `price_range` shows a station's spread |
| **16.9% of stations sit at their town centre** | mostly cardlock networks (Quarles, Petro-Card), 112 Canadian stations, and chains whose locator was empty (RaceTrac, Cefco, Kum & Go); no public source has them | `location_method: town`, a ±7.8 mi uncertainty and a dashed circle on the map; their corridor is widened so they still match |
| **Truck access is not checked** | 71% of non-truck-stop stations carry no OSM truck tag either way | a warning on every truck plan |
| **Measured detours ignore truck dimensions** | the matrix API takes the hgv profile but not dimensions | measured: car and hgv detours differ by a median of 0.00 mi |
| **Ferry fares are not included** | only fuel is costed | the ferry warning says so |
| **The router's speeds and restrictions are OSM's** | | `duration_h` is the router's figure |
| **Placement p95 is per method** | an individual station can be worse | `location_uncertainty_mi` per stop |

---

## Performance

Measured locally against the live provider, LA → NYC (2.8k mi, ~340 candidate stations):

| | truck, cold | car, cold | either, cached |
|---|---|---|---|
| total | 5.8 s | 2.6 s | **134 ms** |
| resolve endpoints | 0.6 s | 0.05 ms | 0.06 ms |
| directions call | 2.3 s | 0.5 s | cache |
| match stations | 60 ms | 41 ms | 25 ms |
| optimise | 91 ms | 28 ms | 23 ms |
| measure detours (2 matrix calls) | 2.4 s | 2.0 s | cache, 48 ms re-plan |

On the free Render instance (shared CPU), the same trip takes 8.5 s cold and 2.4 s
cached; a short trip such as DC → New York about 0.9 s.

The time is almost all the provider's, and the hgv profile is the slower one. Without the
provider, the work is matching (~25 ms) and optimising (~25 ms). Performance tests in CI
keep a 300-station coast-to-coast DP under 250 ms on slow runners.

---

## Testing

```bash
uv run pytest                     # 393 tests, no network: sockets are blocked in tests
uv run pytest -m live             # 14 tests against the real provider (needs ORS_API_KEY)
uv run ruff check . && uv run ruff format --check .
uv run mypy .                     # strict
uv run python manage.py spectacular --validate --fail-on-warn --file /dev/null
```

| Area | Tests | What is covered |
|---|---|---|
| Optimiser | 29 | DP against brute force (hypothesis) with detours, caps and penalties; against the paper's greedy; the least feasible stop count; tie-breaking |
| API | 47 | the contract, every error code, GET and POST, HTML escaping, the throttle, truck/car, borders, ferries, documented shape = real shape, no 500 on any input (hypothesis) |
| Provider client | 32 | request bodies per vehicle, extras parsing, retries and budgets, every error code, timeouts, invalid JSON |
| Route service | 24 | the call budget, single-flight, a failed peer, splitting long routes, snapping, the detour matrix, caching per option |
| Endpoints and places | 81 | every input form, Canadian provinces, ZIP+4, offline vs geocoded |
| Station placement | 135 | exits, roads, crossings, forecourts, chain locators, the build command, error measurement |
| Geometry | 22 | corridor matching, full-line positions, the odometer, the detour curve |
| Ops and scripts | 23 | request IDs, gzip, readiness, OpenAPI, preload, the map page, data build scripts, performance bounds |

**Quality gates in CI** (every push):

1. lint and format (ruff);
2. types (mypy strict);
3. OpenAPI validation;
4. tests;
5. a Docker build, then a smoke test that the container starts and reports healthy.

**Live tests** ([`tests/test_live.py`](tests/test_live.py)) run the real provider through
the whole stack:

- coast to coast in one route call, with detours measured and then cached;
- the longest lower-48 trips, in every input form;
- snapping, the Alaska split and fuel gap, Hawaii and Canada refused;
- Canada flagged and avoided; the Alaska Marine Highway;
- a ferry on the route unless avoided;
- a truck staying off the parkways a car takes.

---

## Configuration

Everything is set through the environment.

| Variable | Default | Meaning |
|---|---|---|
| `ORS_API_KEY` | *(required)* | openrouteservice key; `/readyz` reports 503 without it |
| `ORS_DIRECTIONS_URL` | `https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/json` | the profile segment is rewritten per vehicle |
| `ORS_MATRIX_URL` | `https://api.heigit.org/openrouteservice/v2/matrix/driving-hgv` | as above |
| `ORS_GEOCODE_URL` | `https://api.heigit.org/pelias/v1/search` | |
| `ORS_TIMEOUT_S` | `10` | per call (connect: 3 s) |
| `ORS_DAILY_DIRECTIONS_BUDGET` | `1900` | under the free tier's 2,000 |
| `ORS_DAILY_MATRIX_BUDGET` | `450` | under 500 |
| `ORS_DAILY_GEOCODE_BUDGET` | `2900` | under 3,000 |
| `VEHICLE_RANGE_MI` | `500` | |
| `VEHICLE_MPG` | `10` | the tank is range ÷ mpg = 50 gal |
| `REDIS_URL` | *(unset)* | shared cache, locks and budgets; in-process memory if unset |
| `THROTTLE_RATE` | `60/min` | per client |
| `DJANGO_SECRET_KEY` | dev value | set in production |
| `DJANGO_DEBUG` | `0` | |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | comma-separated |
| `PRELOAD_DATA` | `0` (`1` in Docker) | load data at startup rather than on the first request |
| `LOG_LEVEL` | `INFO` | |

The provider URLs are configuration, not code. `api.openrouteservice.org` was retired on
2026-11-24, and moving to its replacement was a one-line change.

---

## Operations

- **Health.** `/healthz` reports that the process is up. `/readyz` reports that the data
  is loaded and the key is set, and returns `provider_quota_remaining` from the
  provider's last response headers.
- **Tracing.** Every request gets an `X-Request-ID`: kept from a proxy if it is safe,
  minted otherwise. It is echoed in the response and stamped on every log line,
  including an access line with the status and time taken.
- **Protecting the quota.** There is a per-client throttle, daily budgets per service,
  single-flight for identical requests, and a retry counted as the call it is.
- **Degrading gracefully.** If the matrix service is down, the request still succeeds on
  the estimate and says so. If the provider is down, the API answers 503
  `upstream_unavailable`, never a 500.
- **Container.** The image runs as a non-root user, loads the data before forking and
  has a `HEALTHCHECK`. In compose, Redis is LRU with no persistence, because the cache
  is disposable.

---

## Project layout

```text
config/                     settings (all from the environment), URLs, WSGI/ASGI
routing/
├── views.py                RouteView, healthz, readyz: validation → planner → response
├── serializers.py          RouteQuery (input) and *Out (documented response)
├── presenters.py           Trip → JSON
├── openapi.py              response schemas, examples, descriptions for /api/docs
├── openapi_example.json    a recorded LA → NYC response, used as the docs example
├── templates/routing/      map.html: Leaflet map, decodes the polyline itself
├── middleware.py           request IDs and access log
├── wiring.py               process-wide singletons
├── readiness.py            data warm-up for /readyz and --preload
├── services/
│   ├── planner.py          the pipeline: resolve → route → match → optimise → measure → account
│   ├── routes.py           RouteService: provider calls, cache, single-flight, budgets
│   ├── odometer.py         route miles ↔ driven miles around ferries
│   └── snap.py             the nearest on-road point, for unroutable endpoints
├── optimizer/
│   ├── dp.py               the exact DP with detours, stop caps and penalties
│   └── types.py            Candidate, Purchase, Plan, Infeasible, TooFewStops
├── geo/
│   ├── corridor.py         stations along the route (STRtree, haversine)
│   ├── detour.py           the calibrated detour curve
│   ├── endpoints.py        parsing start / finish, offline where possible
│   ├── places.py, names.py offline places and ZIPs
│   └── locate.py, exits.py, pois.py, roads.py, road_place.py   offline station placement
├── upstream/
│   ├── ors.py              openrouteservice client: typed errors, retries, vehicles
│   └── polyline*.py        encoded polyline codec
├── data/                   prices.py (sheet cleaning), stations.py (StationStore)
└── management/commands/    build_stations
scripts/                    build_places, build_boundary, measure_placement
data/                       committed inputs and build outputs (no database)
tests/                      393 offline tests, 14 live; oracle.py, reference_greedy.py
```

---

## Rebuilding the data

The committed files are enough to run the service. Rebuilding is only needed when the
price sheet or the sources change. The source downloads are not committed.

| Output | Command | Sources |
|---|---|---|
| `data/places.csv.gz`, `data/zcta.csv.gz` | `python scripts/build_places.py <places.txt> <zcta.txt> <US.txt> <CA.txt>` | Census 2024 Gazetteer, GeoNames |
| `data/us_boundary.wkb` | `python scripts/build_boundary.py <cb_2024_us_nation_5m.shp>` | Census cartographic boundary |
| `data/stations.csv` | `python manage.py build_stations --exits-dir … --osm-fuel … [--roads …] [--chains-dir …]` | the price sheet, OSM, AllThePlaces, `station_overrides.csv` |
| the placement error table | `python scripts/measure_placement.py <chains-dir>` | AllThePlaces, `stations.csv` |

Each row of `station_overrides.csv` cites its source, for example
`Circle K store locator #4707000, via AllThePlaces`.

---

## Data and attribution

- **Fuel prices:** the provided OPIS sheet (8,151 rows, 6,738 stations).
- **© OpenStreetMap contributors, ODbL:** motorway exits, roads and fuel stations used to
  place stations; map tiles.
- **[AllThePlaces](https://www.alltheplaces.xyz), CC0:** chain store locations and store
  numbers.
- **GeoNames, CC-BY 4.0:** town centres.
- **US Census Bureau, public domain:** places, ZCTAs, the national boundary.
- **Routing, matrix and geocoding:** [openrouteservice](https://openrouteservice.org) by
  HeiGIT.
- **References:** Khuller, Malekian & Mestre, *To Fill or Not to Fill: The Gas Station
  Problem*, ACM TALG 7(3), 2011. Giacomin & Levinson, *Road network circuity in
  metropolitan areas*, 2015. Boscoe, Henry & Zdeb, *A nationwide comparison of driving
  distance versus straight-line distance to hospitals*, 2012.
