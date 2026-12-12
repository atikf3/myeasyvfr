# myEasyVFR

Lightweight VFR flight-briefing assistant for Swiss student and club pilots. It
produces a single-page pre-flight briefing that mirrors a real club protocol:
timetable → nav → weather → DABS → NOTAM → route → weight & balance →
performance → documents → flight announcement → fuel.

**Decision support, not a decision-maker.** The GO/CAUTION/NO-GO verdict is a
transparent rules engine — every row shows the value, the threshold, and the
resulting flag. No LLM in the decision path. See `CLAUDE.md` for the full brief.

## Status (build phases)

Current state, known issues and next steps: **[docs/HANDOFF.md](docs/HANDOFF.md)**.
What was built per milestone: **[CHANGELOG.md](CHANGELOG.md)**.

- ✅ **P0 — Engine MVP** Weight & Balance, fuel, nav log (pure, tested), the
  briefing assembler, Jinja2/WeasyPrint render, and `POST /briefing`.
- ✅ **P1 — Weather + UI** Live METAR/TAF from aviationweather.gov wired into the
  minima engine, plus the polished Next.js briefing view (the demo surface).
- ✅ **P2 — Accounts & profiles** Email + password (bcrypt, JWT), private aircraft
  and minima profiles, fork of community profiles, saved routes, Alembic
  migrations. Deployable with Docker (see **Deploy** below).
- ✅ **P3 — DABS** Daily DABS PDF parsed into active areas, with a CAUTION for
  areas near the planned track and for routes leaving Swiss coverage.
- ✅ **Extras** `.fpl` / `.gpx` route import with map, EN / FR / IT, inline
  overrides for aircraft, minima and fuel plan, and an admin editor for the community
  data (with audit log and verification).
- ⛔ **P4 — Official SkyBriefing** Stub until developer access is granted; NOTAM
  shows "not retrieved" (verdict INCOMPLETE) until the pilot ticks the manual
  NOTAM check.
- ⚠️ **P5 — Club workflow** Wiring only; Lausanne procedures and links await the
  club (`backend/app/config/club/LSGL.yaml`).

## Run it

**Backend** (FastAPI + the deterministic engine):

```bash
cd backend
cp .env.example .env                            # local dev settings (APP_ENV=development)
uv sync --extra dev
uv run --extra dev pytest                       # the safety gate
uv run uvicorn app.main:app --reload --port 8001
```

Without `APP_ENV=development` the API treats itself as **production** and will
not start unless `JWT_SECRET` (at least 32 bytes) is set. Production should also
set `CORS_ORIGINS` (comma-separated frontend origins) unless the frontend is
served from the same origin. All variables are documented in
`backend/.env.example` and `backend/app/settings.py`.

PDF output needs native libs (`brew install pango` on macOS); HTML and JSON
always work, and the app finds Homebrew's libs automatically. PDF is
`POST /briefing.pdf`; the demo briefing is at `GET /briefing/demo` (JSON) and
`/briefing/demo.html`.

**Frontend** (Next.js, tablet-first):

```bash
cd frontend
npm ci
npm run dev          # http://localhost:3000, talks to the API on :8001
```

To point the frontend at an API elsewhere, set
`NEXT_PUBLIC_API_BASE` (e.g. `NEXT_PUBLIC_API_BASE=http://localhost:8000 npm run dev`).

`npm run build` produces a fully static site in `frontend/out/` (Next.js static
export): serve it with any static file server, no Node needed in production.

**Database schema** is managed by Alembic (`backend/migrations/`). In development
the API applies migrations itself on startup; to run them by hand:
`uv run python -m app.db.migrate`. Older local databases (created before
migrations existed) are adopted automatically. After changing
`backend/app/db/models.py`, add a migration with
`uv run alembic revision --autogenerate -m "..."` and review it; a test fails if
the models and migrations drift apart.

## CI

GitHub Actions (`.github/workflows/ci.yml`) runs on every push:
- **Backend tests:** including PDF rendering and migrations on Postgres, with an
  engine coverage gate of 95%.
- **Frontend:** type check and production build.
- **Dependency audit:** npm and Python, also weekly.
- **Rust engine:** fmt, clippy and tests of `engine-rs/`, the Python-vs-Rust
  differential tests, and the `ENGINE_BACKEND=rust`/`shadow` briefing tests.
- **Docker:** both images built and a smoke test of the full compose stack.
- **Secret scan:** gitleaks over the full git history (`.github/workflows/secrets.yml`,
  config in `.gitleaks.toml`), on every push and pull request, docs included.
- **SonarCloud:** code quality and the quality gate (project `atikf3_myeasyvfr`,
  organisation `antoperso`), with backend coverage. It needs the `SONAR_TOKEN`
  repository secret and is skipped without it. Sonar's "new code" is everything since
  the previous version (the version in `backend/pyproject.toml`).

## Deploy (Docker)

```bash
cp .env.example .env          # set JWT_SECRET and POSTGRES_PASSWORD
docker compose up -d --build  # Postgres + API (:8000) + web app (:3000)
```

- **`backend/Dockerfile`**: Ubuntu 24.04 LTS (Python 3.12, plus the Pango and
  fonts WeasyPrint needs for the PDF). Runs as a non-root user and starts in
  production mode. On every start it checks the configuration, applies
  migrations, then serves on port 8000. On its own it uses SQLite on the `/data`
  volume:
  `docker run -p 8000:8000 -e JWT_SECRET=... -v myeasyvfr-data:/data myeasyvfr-api`.
  Set `DATABASE_URL` for Postgres (plain `postgres://` URLs work).
- **`frontend/Dockerfile`**: static export of the Next.js app served by
  unprivileged nginx on port 3000 (~30 MB image, no Node at runtime; config in
  `frontend/nginx.conf`: `/login` resolves to `login.html`, unknown paths get
  the 404 page, hashed `_next/static` assets are cached for a year and HTML is
  `no-cache`). The API's public URL is baked in at build time
  (`NEXT_PUBLIC_API_BASE`, or `PUBLIC_API_BASE` in `.env` for compose).
- **Behind a domain** (TLS terminated by your reverse proxy): set
  `PUBLIC_API_BASE` and `CORS_ORIGINS` in `.env`, then rebuild the web image.
- **Backups**: the Postgres data lives in the `pgdata` volume, e.g.
  `docker compose exec db pg_dump -U myeasyvfr myeasyvfr > backup.sql`.
- **Error tracking** (opt-in, off by default): set `SENTRY_DSN` in `.env` to send
  API errors to Sentry (`SENTRY_ENVIRONMENT`, `SENTRY_TRACES_SAMPLE_RATE` optional;
  errors only by default). Set `NEXT_PUBLIC_SENTRY_DSN` and rebuild the web image
  to enable it in the browser. No request bodies, cookies, auth headers or emails
  are sent. With both unset, nothing is initialised and nothing is sent.

### Rust engine (optional, off by default)

The deterministic engine (W&B, fuel, nav log, performance, minima) also exists
as a Rust port (`engine-rs/`), which the API image contains as the
`vfr_engine_py` extension. `ENGINE_BACKEND` selects which one the briefing uses:

| value | behaviour |
| --- | --- |
| `python` (default) | the Python engine, as always |
| `shadow` | Python answers; Rust computes alongside and every difference is logged as a warning (and sent to Sentry when `SENTRY_DSN` is set). The response never changes. |
| `rust` | Rust answers, converted to the same result objects: identical JSON and PDF |

Any Rust failure (extension missing, a call raising) falls back to Python for
that call and logs a warning; it never fails a briefing. `GET /healthz` shows
the configured and active engine and any fallback. **Run `shadow` in
production first** and switch to `rust` only after a period without mismatch
warnings. Set it in `.env` (`ENGINE_BACKEND=shadow`) and `docker compose up -d`.
Locally, build the extension as in `engine-rs/README.md`. Outside compose, build
the image from the repo root with
`docker build --build-context engine-rs=engine-rs -t myeasyvfr-api backend`.

The page opens on the live HB-OJI demo flight (LSGL→LSGS, alt LSGG) with real
weather. The workspace is **category-navigated** (sidebar, tablet-first): Flight
& route · Aircraft · Load & fuel · Weather & minima · Full briefing. Each editing
category shows its own result inline; "Generate" re-runs the briefing, and the
sidebar dots reflect the latest GO/CAUTION/NO-GO per category.

What you can control:
- **Units** — global LB/KG toggle; the backend stays canonical in lb (AFM units)
  and the UI converts at the input boundary.
- **Aircraft** — pick a community baseline, then edit any figure (empty weight,
  arms, MTOW, burn, usable fuel, **stations**, and the **CG envelope**). Edits
  become a private, unverified copy (demo banner stays) — community profiles are
  never mutated in place.
- **Load** — one input per station, generated from the selected aircraft.
- **Fuel plan** — override trip / alternate / reserve / extra directly; blank
  fields fall back to the computed (nav-log) or profile defaults.
- **Performance** — density altitude for each aerodrome with a METAR, and
  take-off/landing distances once the aircraft profile has digitised AFM charts
  (`performance:` in the profile YAML; interpolated, never extrapolated).
- **Weather & minima** — every weather row is labelled by aerodrome and role
  (dep / dest / altn). All numeric minima thresholds (visibility, ceiling, wind,
  crosswind, gust spread, and caution bands) are editable directly in the tab;
  an `↩` button next to each overridden field and a "Reset to profile" banner
  button revert individual or all overrides. Switching profile clears overrides.
- **Reset defaults** (top-bar button) — restores the entire form to the example
  flight in one click.

Per-step resource links (VAC, approach plates, webcams, GAFOR, Aerogest, avis de
vol, flight-plan filing) are config-driven in
`backend/app/resources/ch_vfr_links.yaml`; items marked `CONFIRM:` are awaiting
real URLs and are hidden from the briefing until filled in there (no code change
needed).

## Admin

Admins maintain the community data (aircraft profiles, club procedures, links,
frequencies) at `/admin`. They don't need to edit files or redeploy.
- **Overrides:** the YAML files stay the seed. Edits are stored as overrides,
  validated like the files, and "reset to file" undoes them.
- **Audit log:** every change is logged with who made it, when and the source given.
- **Verification:** only an admin can mark an aircraft verified, and must name the
  source. Any later edit clears it.
- **Export:** `/admin/export` downloads the overrides as YAML, to commit back to the
  repository.

To make someone an admin, they register in the app, then on the server run:
`docker compose exec api python -m app.admin grant friend@example.com`. Use `revoke`
to remove it and `list` to see admins. `ADMIN_EMAILS` exists for development only.

Login and registration are rate-limited. Behind a reverse proxy, set
`RATE_LIMIT_IP_HEADER` (see `.env.example`). For a private beta, see
`docs/cloudflare-access.md`.

## Guardrails

- Community aircraft data (`backend/app/config/aircraft/HBOJI.yaml`) is **not verified**
  against the AFM + weighing report; `verified: false` profiles render a
  "demo data" banner and are not usable for flight (spec §9, §11).
- Unavailable data sources (and route parts outside DABS coverage) are marked
  "verify manually" and flagged **INCOMPLETE**, so the overall verdict can't read
  GO without them. CAUTION and NO-GO stay reserved for real findings and always
  outrank INCOMPLETE.
- Club procedures, altitudes and frequencies come from the club and the current
  VAC only. Nothing safety-relevant is filled in from memory.

## License

MIT, see [LICENSE](LICENSE). Aircraft and club data under `backend/app/config/` are
convenience baselines from published sources: verify against the current AFM before flight.
