# Fuel route optimizer

A Django API that takes a start and finish in the USA and returns the driving route, the
cheapest set of fuel stops along it, and what the trip costs in fuel. The vehicle has a
500-mile range at 10 mpg (both configurable).

```
GET /api/v1/route?start=Los Angeles, CA&finish=New York, NY
```

LA to NYC is 2,794 miles: the cheapest plan is 10 stops and $851.56 of fuel, with a
6-stop alternative for $6.22 more. Cold, it takes one route call plus two calls that
measure the real road detour to the chosen stations (3.2 s); repeated, 135 ms and no
call at all. **No request ever makes more than three provider calls.**

## Running it

```bash
uv sync
export ORS_API_KEY=...            # free key from https://openrouteservice.org (HeiGIT)
uv run python manage.py runserver
```

or `docker compose up` (API + Redis).

- `/api/v1/route`: JSON, or `&format=html` for a Leaflet map
- `/api/docs`: Swagger UI; `/api/schema`: OpenAPI 3
- `/healthz`, `/readyz`: liveness, and readiness once the data is loaded (also reports
  the provider's remaining daily quota)

### Parameters (GET query or POST JSON)

| name | default | meaning |
|---|---|---|
| `start`, `finish` | required | `"City, ST"`, a 5-digit ZIP, `"lat,lon"`, or any free-text address |
| `start_fuel` | `1` | fraction of a tank at the start (0–1) |
| `start_fuel_gal` | | the same, in gallons; can't be combined with `start_fuel` |
| `max_stops` | none | hard cap on the number of stops |
| `stop_penalty_usd` | `0` | weigh each stop at this many dollars; `0` is the cheapest plan |
| `detour_mode` | `road` | `road`: measure the chosen stops' detours on real roads (within the 3-call cap); `estimate`: calibrated curve, one call |
| `corridor_mi` | `3` | how far off the route a station may be |
| `format` | `json` | `json` or `html` |

### Response (abridged)

```json
{
  "distance_mi": 2794.4,
  "fuel_stops": [
    {"sequence": 1, "name": "Maverik Country Store #709", "address": "I-40 Exit 163",
     "city": "Williams", "state": "AZ", "lat": 35.259164, "lon": -112.192757,
     "mile_marker": 431.6, "offroute_mi": 0.03, "detour_mi": 0.08, "detour_source": "road",
     "price_per_gallon": 3.219, "price_range": [3.219, 3.219], "gallons": "6.092",
     "cost": "19.61", "location_method": "exit", "location_uncertainty_mi": 0.5}
  ],
  "fuel": {"total_cost": "851.56", "purchased_cost": "681.61",
           "starting_fuel_value": "169.95", "arrival_fuel_gallons": "0.000", "...": "..."},
  "fewer_stops_alternative": {"stop_penalty_usd": 5.0, "extra_cost": "6.22",
                              "fuel_stops": ["..."], "fuel": {"...": "..."}},
  "route": {"polyline": "...", "geojson": {"type": "LineString", "...": "..."}},
  "meta": {"external_calls": 3, "directions_calls": 1, "matrix_calls": 2, "geocode_calls": 0,
           "detour_mode": "road", "cache_hits": [], "timings_ms": {"...": 0}, "warnings": []}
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
  adds a fixed cost per stop *inside* the objective (exactly, not as a post-filter).
  The default is `0`, the true cheapest plan; because that plan can chase a few cents
  with small top-ups, the response also carries the plan at $5 a stop and its extra cost.
- **Testing.** The DP is checked against a brute-force oracle with property-based tests
  (hypothesis): with detours, stop caps and stop penalties, and against an independent
  implementation of the paper's greedy (kept in `tests/`) when every station is on the
  route. Ties break the same way everywhere, so the plans match, not just the costs.
- **Starting fuel and reserve.** Starting fuel is modelled as a free virtual station
  behind the origin. "Empty" means on reserve: enough to reach a station just off the
  road.

### 2. Detours: measured, or estimated from real-road data

Leaving the highway for a station and coming back costs fuel. The estimate is a curve
fitted to 1,747 real detours measured with the provider's matrix service (OSM fuel
stations along 31 routes), not a flat factor. Short detours are the most circuitous,
about 1.8x the straight-line distance out and back under 0.25 mi (ramps), falling to
about 1.05x at 1–5 mi, which matches the literature (short trips are more circuitous).
Cross-validated by route, the average error drops from 2.86 mi (flat 1.3x) to 1.93 mi.
Calibration table and method: `routing/geo/detour.py`.

Distance alone still can't predict an access road (two stations equally far off can
differ 4x), so `detour_mode=road` plans with the estimate, then measures the chosen
stops and their closest rivals in one matrix call and re-plans; a second call only if
the new plan picked an unmeasured station. One LA to NYC stop estimated at 0.08 mi
was really 6.17 mi. Measurements are cached per station and stretch of road.

### 3. External calls: three at most, one when cached or simple

The routing provider is HeiGIT openrouteservice. It is free: 2,000 routes and 3,000
geocodes a day.

- **Geocoding is mostly offline.** `"City, ST"`, ZIPs and coordinates resolve locally
  against Census 2024 places and ZCTAs plus GeoNames. Only free-text addresses go to the
  geocoder, and two of them are sent concurrently.
- **One directions call** for the route, returned as an encoded polyline (about 6x
  smaller than GeoJSON). Detour measuring then spends only what is left of a hard cap
  of three calls per request; beyond it, the estimate is used and the response says so.
- **Route cache.** 7 days, keyed on a ~100 m grid. A single-flight lock means a burst
  of identical requests makes one upstream call. Redis is used if configured, otherwise
  in-process memory.
- **Long routes.** Routes over the provider's 6,000 km limit are split at an on-road
  midpoint (2 calls).
- **Unreachable points.** A point with no road within 350 m is snapped to the nearest
  precisely placed station and retried once; the response says how far it moved.
- **Limits.** Daily call budgets are enforced so the free quota is never exceeded
  (2,000 routes, 500 matrices, 3,000 geocodes a day). Upstream 429/5xx are retried once.
  If the matrix service is down, the request still succeeds on the estimate.

### 4. Where the stations are

The price sheet has names and addresses like `I-44, EXIT 283` but no coordinates.
Geocoding 6,738 rows through a free API at request time is out of the question, so an
offline build step (`manage.py build_stations`) places each row and records how:

| method | stations | how | uncertainty |
|---|---|---|---|
| `exit_poi` | 24.1% | the same-brand OSM fuel station at the matched motorway exit | 0.1 mi |
| `exit` | 27.3% | OSM `motorway_junction` with that road and exit number | 0.5 mi |
| `mile_marker` | 0.2% | interpolated along the interstate | 1.5 mi |
| `poi_store` | 2.4% | OSM fuel station with the same brand and store number near the town | 0.2 mi |
| `crossing_poi` | 5.1% | same-brand forecourt where the address's roads cross (`US-79 & FM-485`) | 0.5 mi |
| `road_poi` | 4.7% | the only same-brand forecourt on the address's road in that town | 1.5 mi |
| `poi_name` | 4.3% | the only OSM station with that name near the town | 2 mi |
| `crossing` | 7.9% | the crossing point of the address's roads | 4 mi |
| `town` | 23.9% | the town centre | 10 mi |
| `override` | 0.1% | hand-pinned (8 rows the sheet names oddly) | per row |

The road-based uncertainties are measured, not assumed: they are the 90th-percentile
errors against stations whose position is known independently. A fourth method ("nearest
point of the road to the town") was measured too, was no better than the town centre,
and is not used. The sheet itself has no coordinates (OPIS station IDs map to
coordinates only in OPIS's paid data); placing every station at its town would be the
baseline, and 76% are placed better than that.

Each station's uncertainty is added to the matching corridor, so a station placed only
by its town can still match a route through that town.

Stations are matched to the route with an STRtree over route segments in an
equal-area projection. Distances are haversine. Each pass of the route is counted once
(for out-and-back roads).

A station with several quotes in the sheet uses the median price (the build can use
`min` or `max` instead), and the response includes the quoted range.

## Development

```bash
uv run pytest            # 324 tests, incl. property tests against the oracle; no network
uv run ruff check . && uv run mypy .
```

CI runs lint, types (mypy strict), tests and a Docker build plus smoke test on every push.

### Rebuilding the data

The source downloads are not committed.

- `scripts/build_places.py`: Census Gazetteer + GeoNames → `data/places.csv.gz`, `data/zcta.csv.gz`
- `scripts/build_boundary.py`: Census cartographic boundary → `data/us_boundary.wkb`
- `manage.py build_stations --exits-dir ... --osm-fuel ... --roads ...`: → `data/stations.csv`

Nothing is stored at runtime: there is no database to create or migrate.

## Data and attribution

- Fuel prices: the provided sheet.
- © OpenStreetMap contributors, ODbL: motorway exits, roads and fuel stations used to place stations.
- GeoNames, CC-BY 4.0: town centres.
- US Census Bureau (public domain): places, ZCTAs, national boundary.
- Routing and geocoding: openrouteservice by HeiGIT. Map tiles: OpenStreetMap.
