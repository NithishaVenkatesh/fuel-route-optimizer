from __future__ import annotations

import logging
import time

log = logging.getLogger(__name__)
_ready = False


def warm_up() -> None:
    global _ready
    from routing.data.stations import default_store
    from routing.geo.endpoints import in_usa
    from routing.geo.places import default_index

    t = time.perf_counter()
    store = default_store()
    _ = store.points  # builds projected station geometries
    default_index()
    in_usa(39.8, -98.6)  # loads and prepares the boundary
    _ready = True
    log.info("data loaded: %d stations in %.0f ms", len(store), (time.perf_counter() - t) * 1000)


def is_ready() -> bool:
    return _ready
