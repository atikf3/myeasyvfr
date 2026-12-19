# syntax=docker/dockerfile:1
#
# myEasyVFR API image.
#
#   docker build -t myeasyvfr-api --build-context engine-rs=engine-rs backend
#   docker run -p 8000:8000 -e JWT_SECRET=<32+ bytes> -v myeasyvfr-data:/data myeasyvfr-api
#
# (run from the repository root; docker compose passes the engine-rs context
# itself, see docker-compose.yml). The image contains the Rust engine extension
# vfr_engine_py, used only when ENGINE_BACKEND=rust|shadow (default: python).
#
# Runs as production (APP_ENV=production): refuses to start without JWT_SECRET.
# Default database is SQLite on the /data volume; set DATABASE_URL for Postgres
# (plain postgres:// URLs work). Migrations run on every start, before the API.
#
# Ubuntu 24.04 LTS base: ships Python 3.12 and the Pango/HarfBuzz versions
# WeasyPrint needs for the PDF briefing, with security updates until 2029.

FROM ubuntu:24.04 AS base
ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3.12 ca-certificates \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
      fonts-inter fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

# --- Rust engine extension (engine-rs/ -> abi3 wheel) --------------------------
# Source: the named build context "engine-rs". Toolchain: copied from the pinned,
# multi-arch official image (no curl | sh). The wheel is built on the same Ubuntu
# base as the runtime, so its glibc requirement matches the runtime by
# construction (a Debian-trixie build could need a newer glibc than 24.04 has).
FROM rust:1.100.0-slim-bookworm AS rust-toolchain

FROM base AS rust-build
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc libc6-dev \
 && rm -rf /var/lib/apt/lists/*
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup
COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
COPY --from=astral/uv:0.11.32 /uv /usr/local/bin/uv
ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH=/usr/local/cargo/bin:$PATH \
    RUSTUP_TOOLCHAIN=1.97.0 \
    UV_PYTHON=/usr/bin/python3.12 \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /src/engine-rs
COPY --from=engine-rs Cargo.toml Cargo.lock ./
COPY --from=engine-rs vfr_engine ./vfr_engine
COPY --from=engine-rs vfr_engine_py ./vfr_engine_py
# --locked: exactly Cargo.lock. abi3-py312 (vfr_engine_py/Cargo.toml): one wheel
# for every CPython >= 3.12. Built natively for the target arch (amd64/arm64).
RUN rustc --version \
 && uv tool run --from maturin==1.16.0 maturin build --release --locked --strip \
      --interpreter /usr/bin/python3.12 -m vfr_engine_py/Cargo.toml --out /wheels

# --- dependencies (from the lockfile; cached until pyproject/uv.lock change) --
FROM base AS build
COPY --from=astral/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON=/usr/bin/python3.12 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-build
# The Rust engine extension (not in uv.lock: built above from engine-rs/).
# Imported once here so a broken wheel fails the build, not a deployment.
COPY --from=rust-build /wheels /wheels
RUN uv pip install --python /app/.venv/bin/python --no-deps /wheels/vfr_engine_py-*.whl \
 && /app/.venv/bin/python -c "import vfr_engine_py; vfr_engine_py.hours_to_hhmm(1.5)"

# --- runtime ----------------------------------------------------------------
FROM base AS runtime
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app \
 && mkdir -p /data && chown app:app /data
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV PATH="/app/.venv/bin:$PATH" \
    APP_ENV=production \
    DATABASE_URL=sqlite:////data/myeasyvfr.db \
    ENGINE_BACKEND=python
USER app
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
ENTRYPOINT ["docker-entrypoint.sh"]
# Exactly one worker: admin overrides of the community data live in a per-process
# store (app/overrides.py), so more workers would serve stale data after an edit.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
