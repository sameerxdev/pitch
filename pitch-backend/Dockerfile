# syntax=docker/dockerfile:1
# Base image pinned by version and digest so rebuilds are reproducible.
# To update: docker pull python:3.12-slim-bookworm, then copy the new digest
# (docker inspect --format '{{index .RepoDigests 0}}' python:3.12-slim-bookworm).
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---- build: install the locked dependencies into a venv ----
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt ./
# Every dependency ships a wheel, so no compiler is needed; hashes are enforced.
RUN pip install --require-hashes --only-binary=:all: -r requirements.txt

# ---- runtime: venv + app code, running as an unprivileged user ----
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

RUN useradd --system --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app \
 && mkdir -p /data/uploads \
 && chown app:app /data/uploads

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Code stays root-owned and read-only to the app user.
COPY app ./app

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# Client IPs come from X-Forwarded-For only via TRUSTED_PROXIES (app.core.ratelimit),
# so uvicorn's own proxy-header handling is switched off.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-server-header"]
