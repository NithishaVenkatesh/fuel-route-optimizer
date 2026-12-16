import socket

import pytest
from django.core.cache import cache
from rest_framework.throttling import AnonRateThrottle


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    """Tests never touch the network: a test that forgets its fake fails loudly
    instead of quietly spending the real provider quota (or passing on a 401).
    Only tests marked `live` (tests/test_live.py) may, and only when asked for."""
    if request.node.get_closest_marker("live"):
        return

    def refuse(self, address, *a, **kw):
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1", "localhost"):
            return real_connect(self, address, *a, **kw)
        raise NetworkBlocked(f"network access in tests: {address!r}")

    real_connect = socket.socket.connect
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda host, *a, **kw: (_ for _ in ()).throw(NetworkBlocked(host))
    )


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """Every test starts with an empty cache and no throttling (test_ops re-enables it)."""
    cache.clear()
    monkeypatch.setattr(AnonRateThrottle, "THROTTLE_RATES", {"anon": "1000000/min"})
    yield
    cache.clear()
