import pytest
from django.core.cache import cache
from rest_framework.throttling import AnonRateThrottle


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    """Every test starts with an empty cache and no throttling (test_ops re-enables it)."""
    cache.clear()
    monkeypatch.setattr(AnonRateThrottle, "THROTTLE_RATES", {"anon": "1000000/min"})
    yield
    cache.clear()
