# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
RUN uv sync --locked --no-dev

FROM python:3.13-slim
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PRELOAD_DATA=1 \
    DJANGO_DEBUG=0 \
    WEB_CONCURRENCY=2 \
    PORT=8000
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/healthz' % __import__('os').environ['PORT']).status==200 else 1)"
# gthread: requests mostly wait on the routing provider, so threads are cheap.
# Workers come from WEB_CONCURRENCY (each holds ~220 MB of data; 1 fits a 512 MB host)
# and the port from PORT, so a host can set both.
CMD exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT}" --preload \
    --threads 8 --worker-class gthread --timeout 30 --access-logfile -
