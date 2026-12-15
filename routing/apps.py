import logging
import os

from django.apps import AppConfig

log = logging.getLogger(__name__)


class RoutingConfig(AppConfig):
    name = "routing"

    def ready(self) -> None:
        # Load the station table, place index and US boundary once, up front, so the
        # first request doesn't pay for it. With gunicorn --preload this happens in
        # the master and workers share the pages copy-on-write.
        if os.environ.get("PRELOAD_DATA", "0") == "1":
            from routing.readiness import warm_up

            try:
                warm_up()
            except (OSError, ValueError):
                # Don't take the process down; /readyz reports it and retries.
                log.exception("data preload failed")
