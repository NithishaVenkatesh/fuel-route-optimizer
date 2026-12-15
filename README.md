# Fuel route optimizer

A Django API that takes a start and finish in the USA and returns the driving route, the
cheapest set of fuel stops along it, and what the trip costs in fuel. The vehicle has a
500-mile range at 10 mpg (both configurable).

```
GET /api/v1/route?start=Los Angeles, CA&finish=New York, NY
```

LA to NYC is 2,794 miles. It takes **one** routing call and about 1.8 s cold, of which
1.1 s is the routing provider; the same route from cache takes 75 ms. The result is
6 stops and $855.69 of fuel.

## Running it

```bash
uv sync
export ORS_API_KEY=...            # free key from https://openrouteservice.org (HeiGIT)
uv run python manage.py runserver
```

or `docker compose up` (API + Redis).

- `/api/v1/route`: JSON, or `&format=html` for a Leaflet map
- `/api/docs`: Swagger UI; `/api/schema`: OpenAPI 3
- `/healthz`, `/readyz`: liveness, and readiness once the data is loaded

### Parameters (GET query or POST JSON)

| name | default | meaning |
|---|---|---|
| `start`, `finish` | required | `"City, ST"`, a 5-digit ZIP, `"lat,lon"`, or any free-text address |
| `start_fuel` | `1` | fraction of a tank at the start (0–1) |
| `start_fuel_gal` | | the same, in gallons; can't be combined with `start_fuel` |
| `max_stops` | none | hard cap on the number of stops |
| `stop_penalty_usd` | `5` | a stop must save more than this to be worth making; `0` gives the pure fuel optimum |
| `corridor_mi` | `3` | how far off the route a station may be |
| `format` | `json` | `json` or `html` |

### Response (abridged)

```json
{
  "distance_mi": 2794.4,
  "fuel_stops": [
    {"sequence": 1, "name": "Maverik Country Store #709", "address": "I-40 Exit 163",
     "city": "Williams", "state": "AZ", "lat": 35.259164, "lon": -112.192757,
     "mile_marker": 431.6, "offroute_mi": 0.03, "price_per_gallon": 3.219,
     "price_range": [3.219, 3.219], "gallons": "39.500", "cost": "127.15",
     "location_method": "exit", "location_uncertainty_mi": 0.5}
  ],
  "fuel": {"total_cost": "855.69", "purchased_cost": "685.74",
           "starting_fuel_value": "169.95", "arrival_fuel_gallons": "0.000", "...": "..."},
  "route": {"polyline": "...", "geojson": {"type": "LineString", "...": "..."}},
  "meta": {"external_calls": 1, "cache_hits": [], "timings_ms": {"...": 0}, "warnings": []}
}
```

**How the total is charged.** Only fuel actually burned is charged. Fuel you start with
is valued at the cheapest station near the origin. Fuel left in the tank on arrival is
reported but not charged.

### Errors

Every error has the shape `{"error": {"code", "message", ...}}`.

| status | code | when |
|---|---|---|
| 400 | `invalid_request`, `invalid_location` | bad parameters, or a place that can't be found |
| 422 | `outside_usa` | an endpoint outside the US (checked offline, e.g. `Toronto, ON`) |
| 422 | `no_drivable_route` | no road between the points (e.g. Honolulu) |
| 422 | `no_fuel_in_range` | a stretch longer than the range with no station; includes `gap_start_mi` and `gap_end_mi` |
| 422 | `max_stops_too_low` | the trip is drivable, but not within the cap; includes `min_stops_needed` |
| 429 | | per-client throttle |
| 503 | `upstream_unavailable` | routing provider down, or the daily budget is spent |

## Design

### 1. Optimisation: exact, not a heuristic

This is the fixed-path gas station problem (Khuller, Malekian & Mestre, *To Fill or Not
to Fill*, TALG 2011).

- **Stations on the route.** The paper's O(n log n) greedy: drive to the next cheaper
  station in range, buying just enough to reach it. If there is none, fill up and go to
  the cheapest station in range.
- **Stations off the route.** Leaving the highway costs fuel both ways, so the greedy is
  no longer exact. In that case the paper's DP runs instead. It relies on one fact: you
  arrive at a stop either empty or with exactly what you had after the last fill, less
  the distance driven. That keeps the state space finite.
  - The cheaper-successor term becomes a suffix minimum over successors sorted by
    distance, giving O(n·W log W).
  - 300 stations plan in about 12 ms.
- **Optional constraints.** `max_stops` adds a stop-count dimension. `stop_penalty_usd`
  adds a fixed cost per stop *inside* the objective. With falling prices the pure
  optimum makes many one-gallon top-ups; the penalty removes them exactly, not as a
  post-filter.
- **Testing.** Both solvers are checked against a brute-force oracle with property-based
  tests (hypothesis): greedy = oracle, DP = greedy, DP = oracle with detours, stop caps
  and stop penalties. Ties break the same way everywhere, so the plans match, not just
  the costs.
- **Starting fuel and reserve.** Starting fuel is modelled as a free virtual station
  behind the origin. "Empty" means on reserve: enough to reach a station just off the
  road.

### 2. External calls: one per request, usually

The routing provider is HeiGIT openrouteservice. It is free: 2,000 routes and 3,000
geocodes a day.

- **Geocoding is mostly offline.** `"City, ST"`, ZIPs and coordinates resolve locally
  against Census 2024 places and ZCTAs plus GeoNames. Only free-text addresses go to the
  geocoder, and two of them are sent concurrently.
- **A typical request is one directions call**, returned as an encoded polyline (about
  6× smaller than GeoJSON).
- **Route cache.** 7 days, keyed on a ~100 m grid. A single-flight lock means a burst
  of identical requests makes one upstream call. Redis is used if configured, otherwise
  in-process memory.
- **Long routes.** Routes over the provider's 6,000 km limit are split at an on-road
  midpoint (2 calls).
- **Unreachable points.** A point with no road within 350 m is snapped to the nearest
  station and retried once.
- **Limits.** Daily call budgets are enforced so the free quota is never exceeded.
  Upstream 429/5xx responses are retried once.

### 3. Where the stations are

The price sheet has names and addresses like `I-44, EXIT 283` but no coordinates.
Geocoding 6,738 rows through a free API at request time is out of the question, so an
offline build step (`manage.py build_stations`) places each row and records how:

| method | stations | how | uncertainty |
|---|---|---|---|
| `exit_poi` | 24.0% | the OSM fuel station nearest the matched motorway exit | 0.1 mi |
| `exit` | 27.3% | OSM `motorway_junction` with that road and exit number | 0.5 mi |
| `mile_marker` | 0.2% | interpolated along the interstate | 1.5 mi |
| `poi_store` | 2.4% | OSM fuel station with the same brand and store number, near the town | 0.2 mi |
| `poi_name` | 8.5% | the only OSM station with that name near the town | 2 mi |
| `town` | 37.5% | the town centre | 10 mi |
| `override` | 0.1% | hand-pinned (8 rows the sheet names oddly) | per row |

Each station's uncertainty is added to the matching corridor, so a station placed only
by its town can still match a route through that town.

Stations are matched to the route with an STRtree over route segments in an
equal-area projection. Distances are haversine. Each pass of the route is counted once
(for out-and-back roads).

A station with several quotes in the sheet uses the median price (the build can use
`min` or `max` instead), and the response includes the quoted range.

## Development

```bash
uv run pytest            # 219 tests, including property tests against the oracle
uv run ruff check . && uv run mypy .
```

CI runs lint, types (mypy strict), tests and a Docker build plus smoke test on every push.

### Rebuilding the data

The source downloads are not committed.

- `scripts/build_places.py`: Census Gazetteer + GeoNames → `data/places.csv.gz`, `data/zcta.csv.gz`
- `scripts/build_boundary.py`: Census cartographic boundary → `data/us_boundary.wkb`
- `manage.py build_stations --exits-dir ... --osm-fuel ...`: → `data/stations.csv`

## Data and attribution

- Fuel prices: the provided sheet.
- © OpenStreetMap contributors, ODbL: motorway exits and fuel stations used to place stations.
- GeoNames, CC-BY 4.0: town centres.
- US Census Bureau (public domain): places, ZCTAs, national boundary.
- Routing and geocoding: openrouteservice by HeiGIT. Map tiles: OpenStreetMap.
