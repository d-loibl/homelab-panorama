# syntax=docker/dockerfile:1
FROM python:3.12-slim

# uv instead of pip: faster and uses the same uv.lock as local development.
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/usr/local \
    PYTHONUNBUFFERED=1

# Dependencies first -> this layer stays cached while the code changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY frontend ./frontend
COPY config.yaml external-nodes.yaml ./

# Run unprivileged. Container metrics go through the socket proxy (TCP), so the
# container never needs access to /var/run/docker.sock.
RUN useradd --system --uid 10001 --no-create-home panorama
USER panorama

# Bind address/port come from PANORAMA_HOST / PANORAMA_PORT (see app/__main__.py);
# the health check follows the same variables.
ENV PANORAMA_HOST=0.0.0.0 \
    PANORAMA_PORT=8800
EXPOSE 8800
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import os,sys,urllib.request; h=os.environ.get('PANORAMA_HOST','0.0.0.0'); h='127.0.0.1' if h in ('','0.0.0.0','::') else h; h='['+h+']' if ':' in h else h; sys.exit(0 if urllib.request.urlopen('http://%s:%s/healthz' % (h, os.environ.get('PANORAMA_PORT','8800')),timeout=4).status==200 else 1)"

CMD ["python", "-m", "app"]
