"""Settings. Everything deploy-specific comes from the environment."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = [
    h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h
]

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "routing",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "routing.middleware.RequestIdMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

# Nothing is stored: station data is a file loaded at startup, and caching goes to
# Redis or memory. No database, so nothing to migrate or back up.
DATABASES: dict[str, dict[str, str]] = {}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_TZ = True
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "UNAUTHENTICATED_USER": None,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # ?format= is our own parameter (json|html), not DRF content negotiation.
    "URL_FORMAT_OVERRIDE": None,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    # Each uncached request can spend provider quota; keep one client from draining it.
    "DEFAULT_THROTTLE_RATES": {"anon": os.environ.get("THROTTLE_RATE", "60/min")},
}

# Upstream routing provider (HeiGIT openrouteservice). Base URLs are config, not code:
# api.openrouteservice.org was retired 2026-11-24, and the next move should be a config change.
ORS_API_KEY = os.environ.get("ORS_API_KEY", "")
ORS_DIRECTIONS_URL = os.environ.get(
    "ORS_DIRECTIONS_URL",
    "https://api.heigit.org/openrouteservice/v2/directions/driving-hgv/json",
)
ORS_GEOCODE_URL = os.environ.get("ORS_GEOCODE_URL", "https://api.heigit.org/pelias/v1/search")
ORS_MATRIX_URL = os.environ.get(
    "ORS_MATRIX_URL", "https://api.heigit.org/openrouteservice/v2/matrix/driving-hgv"
)
ORS_TIMEOUT_S = float(os.environ.get("ORS_TIMEOUT_S", "10"))
ORS_DAILY_DIRECTIONS_BUDGET = int(os.environ.get("ORS_DAILY_DIRECTIONS_BUDGET", "1900"))
ORS_DAILY_GEOCODE_BUDGET = int(os.environ.get("ORS_DAILY_GEOCODE_BUDGET", "2900"))
ORS_DAILY_MATRIX_BUDGET = int(os.environ.get("ORS_DAILY_MATRIX_BUDGET", "450"))

VEHICLE_RANGE_MI = float(os.environ.get("VEHICLE_RANGE_MI", "500"))
VEHICLE_MPG = float(os.environ.get("VEHICLE_MPG", "10"))

# Route/geocode cache. Redis when REDIS_URL is set (shared across workers, so
# single-flight works across processes); in-process memory otherwise.
CACHES: dict[str, dict[str, object]]
if os.environ.get("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": os.environ["REDIS_URL"],
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "OPTIONS": {"MAX_ENTRIES": 5000},
        }
    }

SPECTACULAR_SETTINGS = {
    "TITLE": "Fuel Route Optimizer",
    "DESCRIPTION": (
        "Cheapest fuel stops along a US driving route (500 mi range, 10 mpg), routed as "
        "a tractor-trailer or a car. Exact optimisation over 6,738 priced stations; one "
        "routing-provider call per request is typical, three at most."
    ),
    "VERSION": "1.0.0",
    # The docs show the API, not the schema endpoint that serves them.
    "SERVE_INCLUDE_SCHEMA": False,
    # detour_mode (the request) and detour_source (each stop) share one set of values.
    "ENUM_NAME_OVERRIDES": {"DetourModeEnum": "routing.serializers.DETOUR_MODES"},
    "TAGS": [{"name": "route", "description": "Route and fuel plan"}],
    "SWAGGER_UI_SETTINGS": {
        "defaultModelsExpandDepth": 0,
        "displayRequestDuration": True,
        "deepLinking": True,
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "routing.middleware.RequestIdFilter"}},
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"}
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "plain",
            "filters": ["request_id"],
        }
    },
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
