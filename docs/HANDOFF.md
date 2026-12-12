# myEasyVFR: handoff for the next session

**As of 2026-11-27 · v0.18.0** (0.18.0 is the safety-hardening pass: missing or untrustworthy data is now INCOMPLETE, infeasible legs and bad inputs are NOGO or 422, see CHANGELOG; 0.17.0 and 0.17.1 cleared the SonarCloud findings; all three waves of the optimization plan are done: live-data cache and refresh, static frontend, NOTAM manual confirmation; error tracking, tests, code health; login rate limiting and the admin editor with audit log and verification).

How the project's documents fit together:
- **`CLAUDE.md`** is the spec, and stays authoritative.
- **`CHANGELOG.md`** records what was built, version by version, including deliberate
  deviations from the spec.
- **This file** is the current state, what's open, and how to work on the repo. It was
  rewritten for the next session. The earlier assessment version is in git:
  `git show 367eb39:docs/HANDOFF.md`.

---

## 1. Where things stand

The app is feature-complete for everything that doesn't need outside data or access:
- the deterministic engine;
- live weather and DABS;
- accounts;
- the one-page PDF;
- Docker deployment and CI.

What's left is blocked on the owner, the club, or a third party (§3.1). There is also a
short optional engineering backlog (§3.3).

| Phase (spec §8) | Status | Notes |
|---|---|---|
| P0 Engine | ✅ | W&B, fuel, nav log, minima. Engine coverage 97.9% (CI gate 95%); whole backend 96% |
| P1 Weather + UI | ✅ | aviationweather.gov METAR/TAF, Next.js app, EN/FR/IT |
| P2 Accounts | ✅ | JWT (PyJWT) + bcrypt, private profiles, forks, saved routes, Alembic migrations |
| P3 DABS | ✅ | PDF parse. CAUTION within 5 nm of the track (centre-point distance, not polygon geometry). INCOMPLETE outside Swiss coverage |
| P4 SkyBriefing | ⛔ stub | Waiting for developer access. NOTAM shows "not retrieved", so the section is INCOMPLETE |
| P5 Club workflow | ⚠️ wiring only | `config/club/LSGL.yaml` loads for departure and destination. Procedures are empty until the club supplies them |
| Performance | ✅ engine | Density altitude from METARs. AFM-table distances once a profile has tables (HB-OJI has none) |
| Deployment | ✅ | API image (Ubuntu, ~540 MB) + static web image (nginx, ~31 MB), amd64 + arm64 in CI, compose with Postgres. No host chosen yet |

**Demo state today:** with no real finding, the demo briefing reads **INCOMPLETE**
("Not checked: NOTAM" because P4 is a stub). The pilot can tick "I checked the NOTAMs on
SkyBriefing" in the NOTAM card. For 6 hours that turns the section INFO ("checked
manually by the pilot"), so NOTAM no longer makes the verdict INCOMPLETE. The HB-OJI
profile is `verified: false`, so every briefing shows the demo-data banner. All of this is
correct and intended.

**Live data (0.14.0):**
- **Cache:** weather is cached in-process for 5 min and DABS for 15 min
  (`ingest/cache.py`). Each section's source line says "live" or "cached, N min old".
- **Refresh:** "Refresh live data" in the app (`?refresh=true`) bypasses the cache.
- **Parallel fetching:** all four sources are fetched at the same time.

**Quality (0.15.0):**
- **Error tracking:** opt-in Sentry for the API (`SENTRY_DSN`) and the browser
  (`NEXT_PUBLIC_SENTRY_DSN`, at build time). Off and silent without a DSN.
- **Bad request bodies:** routers answer 422, never 500 (`routers/_validation.py`).

**Code quality (0.17.0–0.17.1):**
- **Real scans:** the first real SonarCloud scan of `main` found 255 code smells (0 bugs,
  vulnerabilities or hotspots), and nearly all are fixed.
- **Left open:** the remaining items are deliberate design choices and false positives,
  listed in CHANGELOG 0.17.0/0.17.1 for the owner to mark.
- **CI** installs dependencies without running build or install scripts, and Sonar
  authenticates with OIDC (§8).

**Admin and accounts (0.16.0):**
- **Admin editor:** `/admin` edits community aircraft, club procedures, links and
  frequencies. The YAML files stay the seed, and edits are database overrides.
- **Audit and verification:** every action is audited (append-only). Only an admin can
  verify an aircraft, and must give a source. Any edit clears verification.
- **Granting admins:** register first, then
  `docker compose exec api python -m app.admin grant <email>`. `ADMIN_EMAILS` works in
  development only.
- **Rate limits:** login and registration are rate-limited (429 + Retry-After). Behind a
  proxy, set `RATE_LIMIT_IP_HEADER`.
- **Single process:** overrides and rate-limit counters are in-process, which matches
  the single uvicorn worker. Don't add workers without a shared store.

---

## 2. Start here

1. **Read:** `CLAUDE.md` (spec, especially §9 guardrails and §11), then this file, then
   the top two `CHANGELOG.md` entries.
2. **Branch from `main`.** `main` holds everything; there are no open PRs.
3. **Verify the baseline** (expected results in brackets):
   ```bash
   cd backend && cp -n .env.example .env && uv sync --extra dev
   uv run --extra dev pytest                       # [340 passed, 1 skipped]
   cd ../frontend && npm ci && npm run typecheck && npx next build
   ```
   The skip is the Postgres migration test. It runs in CI, or locally with
   `MYEASYVFR_TEST_POSTGRES_URL` set (§7).
4. **Ask the owner** whether any §3.1 inputs have arrived. That's the most valuable work.

---

## 3. What's open

### 3.1 Blocked on the owner, the club, or a third party

1. **HB-OJI aircraft data** (spec §11). The profile is `backend/app/config/aircraft/HBOJI.yaml`.
   Values came from the club's ForeFlight profile (CHANGELOG 0.8.2) and still need a
   human check against the AFM and the weighing report. Open items:
   - **CG envelope:** the light-weight bound (1600 lb vertices) is a placeholder.
   - **Baggage limit:** `max_weight_lb` of 200 lb is a placeholder.
   - **Club rules:** the reserve policy (the engine assumes 30 min) and whether taxi fuel
     gets its own row.
   - **Not modelled yet:** ramp weight 2332 lb, zero-fuel weight 2037 lb and taxi fuel
     1.17 USG are recorded as YAML comments only.
   - **Optional:** AFM take-off/landing charts, digitised into the commented
     `performance:` template, to enable the Performance distances.
   - **Then** set `verified: true`, which removes the demo banner.
2. **Lausanne club data (P5):** sector procedures, altitudes and VAC references, the
   club's Aerogest URL, and the avis-de-vol page.
   - Fill them into `config/club/LSGL.yaml` (it has a commented template) and replace the
     `CONFIRM:` placeholders in `resources/ch_vfr_links.yaml` and
     `resources/ch_frequencies.yaml`.
   - **Never fill these from memory.** A previous session did, and it had to be reverted
     (CHANGELOG 0.9.5).
3. **SkyBriefing developer access (P4).** Ask marketing@skybriefing.com.
   - When it arrives, implement `NotamProvider` in `ingest/skybriefing.py` (the interface
     is ready) and wire it into `assemble_briefing`.
   - This removes the always-on INCOMPLETE.
4. **Hosting.** The plan is an Oracle Cloud Always Free Arm VM (2 OCPU / 12 GB). It isn't
   available yet. Its provisioning runbook is kept outside this public repository.

### 3.2 Agreed plan with the owner (2026-11-27)

All three waves have shipped: 0.14.0, 0.15.0 and 0.16.0. What remains of the plan is owner-side or optional.

- **Wave 2, quality (done in 0.15.0):** Sentry (opt-in), whole-backend coverage 96%
  (five bugs found and fixed, including a private-profile leak through fork), and
  the split of `assemble/briefing.py` and `frontend/app/page.tsx`.
- **Wave 3, accounts and admin (done in 0.16.0):** login and registration rate limiting,
  and the admin role with an in-app editor, audit trail and admin-only verification.
  The owner wants a friend to maintain the data once the platform is live. Next step for
  them: register, then be granted admin with the CLI. Settings stay in browser storage or
  the user account (no httpOnly-cookie migration).
- **Identity:**
  - keep the app's own accounts (needed for preferences, saved flights, private
    profiles);
  - optional Cloudflare Access in front of the whole site for a private beta: no code,
    see `docs/cloudflare-access.md`;
  - later, if wanted, trust the Access identity (`Cf-Access-Jwt-Assertion`) or add
    "Sign in with Google/Microsoft" (OIDC);
  - no self-hosted identity provider.
- **Explicitly declined:** a faster PDF (~3 s is acceptable). API image slimming was
  tried and skipped, because the remaining size is real dependencies.
- **If SkyBriefing refuses or never answers:**
  - keep the manual NOTAM confirmation (done in 0.14.0);
  - evaluate other NOTAM sources (autorouter.aero API, ICAO API (paid), the FAA
    international feed), checking their coverage and terms first;
  - use MeteoSwiss Open Data for GAFOR;
  - never scrape SkyBriefing (spec §7.3).
- **Owner check-in:** around 1 December 2026, check SkyBriefing replies, club data and
  Oracle availability. A SkyBriefing request email was drafted in chat on 2026-11-27 (it
  isn't in the repo).

### 3.3 Optional engineering backlog (unblocked, in rough priority order)

1. **Publish images from CI.**
   - Build multi-arch images and push them to GHCR on `main`. The workflow then needs
     `packages: write`.
   - The server pulls instead of building. Useful once hosting exists.
2. **Next.js 16.**
   - Drop `overrides.next.postcss` in `frontend/package.json` when moving.
   - The `lint` script runs `next lint`, which is deprecated and removed in 16. ESLint
     isn't configured at all, so set up ESLint (flat config) or remove the script.
3. **Performance tables in the UI.** `AircraftEditor` can't edit `performance` tables
   yet; they're YAML/API only.
4. **i18n gaps.** The UI chrome is translated (EN/FR/IT). Not translated: flag labels
   (GO / CAUTION / NO-GO / INCOMPLETE) and backend text (section titles, row labels and
   notes). Also a few hard-coded English strings in the app: the reset, resize and
   delete button tooltips, and some `alert()` messages.
5. **DABS geometry.** Proximity uses each area's centre point. Spec §7.2 calls true
   polygon intersection "a later refinement".
6. **Model the recorded limits** (ramp / zero-fuel weight, taxi fuel), once the owner
   confirms the values.
7. **Frontend tests** (none today, so its Sonar coverage is excluded). Candidates are
   unit tests for `lib/` (units, checks, steps) with Vitest, and a Playwright smoke test of
   the static build.
8. **Admin editor follow-ups (0.16.0).**
   - **Comments:** YAML comments are lost in edited text, because overrides are stored as
     JSON. Consider storing the raw YAML.
   - **Scale-out:** a shared store for overrides and rate limits before running more
     than one worker or replica.
   - **Placeholder warning:** a warning when verifying a profile that still contains
     known placeholders.
   - **Email verification:** a prerequisite for open sign-up at scale, and for any
     email-based admin bootstrap.
9. **Small tidy-ups noted during the 0.15.0 refactor.**
   - Section builders mix names: `build_*_section` for the new ones, and the older
     `_notam_section`, `_route_briefing_section`, `_radio_section` and
     `_performance_section`, kept for imports.
   - In the frontend, `InlineResults` repeats the section titles that
     `lib/steps.ts` lists. The two lists must be kept in sync by hand.
   - Viewing another user's private profile answers 403, while update, delete and fork
     answer 404. Switch to 404 if hiding the profile's existence matters.

---

## 4. How the briefing decides (key design, read before touching `assemble/`)

- **Flags:** INFO < OK < **INCOMPLETE** < CAUTION < NOGO. The overall verdict is
  `worst()` over the section flags (`models/briefing.py`); INFO never counts.
- **INCOMPLETE** means "couldn't be checked" (0.13.0).
  - **When:** Weather, DABS or NOTAM unavailable, or the route leaves Swiss DABS
    coverage.
  - **Where it's set:** `UNAVAILABLE_SOURCE_FLAG` in `assemble/briefing.py`.
  - **Effect:** a briefing with gaps never reads GO, and real findings (CAUTION/NOGO)
    always win.
  - **Display:** the PDF header and the app name the unchecked sections ("Not checked:
    …").
- **Honesty rules:** every section shows real data or an explicit "not retrieved / not on
  file / no AFM table / none issued" row. Nothing is estimated or invented. `CONFIRM:`
  URLs are never rendered as links.
- **PDF** (`render/pdf.py`, `FIT_LEVELS`): one A4 page.
  - **How it fits:** progressively denser layouts: drop links → smaller type → sections
    continue into the next column → 6 pt body (5 pt floor).
  - **Content is never dropped:** an extreme briefing runs onto page 2 instead.
  - **Guarded by `tests/test_render.py`.** Run it after any template or section change.
- **Nav log** is a `SectionTable` (structured columns); `items` keep the same content for
  older clients.

---

### 4.1 Engine backend switch (`ENGINE_BACKEND`, off by default)

The assemblers never import the engine modules directly: they call
`app/engine/backend.py`, which dispatches each computation (W&B, fuel, nav log,
`hours_to_hhmm`, performance, minima) to the Python engine or to the Rust port
(`engine-rs/`, extension `vfr_engine_py`) and converts Rust's dicts back into the
same Python result objects.

- `python` (default): unchanged. `rust`: Rust answers. `shadow`: Python answers,
  Rust runs alongside, and the first differing field is reported
  (`observability.report_engine_divergence`: structured warning log + Sentry if
  configured). An unknown value fails the startup (`settings.engine_backend`).
- Fallback: extension not importable -> Python everywhere, one warning at startup;
  a Rust call (or its conversion) raising -> Python for that call, one warning per
  function. Never a 500, never a Rust result mixed with Python.
- `/healthz` returns `engine: {configured, active, extension_loaded, fell_back,
  fallback_functions, shadow_mismatches}`. The briefing's source texts do **not**
  name the engine, so the JSON stays identical under `python` and `rust`.
- **To enable in production:** `ENGINE_BACKEND=shadow` in `.env`, watch the logs /
  Sentry for `engine mismatch` and `engine error` for a while (and `/healthz`), then
  `rust`. Roll back by unsetting it.
- The API image builds the abi3 wheel in a `rust-build` stage (Rust 1.97.0 copied
  from the pinned `rust:1.97.0-slim-bookworm`, maturin 1.16.0, `--locked`, on the
  Ubuntu 24.04 base so glibc matches) from the named build context `engine-rs`
  (compose passes it via `additional_contexts`; plain `docker build` needs
  `--build-context engine-rs=engine-rs`).
- Tests: `test_engine_backend.py` (all modes with a stand-in extension, runs
  everywhere); `test_engine_rs_backend.py` (real extension: identical briefing JSON
  and HTML for the demo and 8 varied flights x 2 weather sets, no fallback, no shadow
  mismatch; skipped without the extension unless `VFR_REQUIRE_RS=1`).

## 5. Decisions and deliberate deviations from the spec

| Decision | Where recorded |
|---|---|
| Nav-log ground-speed sign: the physically correct *minus*, not the spec's formula | CHANGELOG 0.1.0 |
| Mag-var: WEST positive / EAST negative, `mh = th + mag_var` | CHANGELOG 0.1.0 |
| `club/LSGL.yaml` (named by ICAO) instead of `club/lausanne.yaml` | CHANGELOG 0.9.4 / 0.11.0 |
| Fifth flag `INCOMPLETE` (spec §5 lists four), the owner's choice | CHANGELOG 0.13.0 |
| API image on Ubuntu 24.04, not python:slim (Debian mirrors were unreachable from the build sandbox, so it couldn't be tested) | CHANGELOG 0.9.9 |
| API port **8001** in dev (the frontend default); 8000 in Docker | README |

---

## 6. Conventions for agents working on this repo

- **Safety data:** never fill aircraft, club or airspace values from memory (spec §11).
  Use a `CONFIRM:` placeholder or an explicit "not on file" row instead.
- **Every behaviour change ships with tests.** Safety-relevant math keeps unit and edge
  tests, and engine coverage stays ≥ 95% (CI enforces it).
- **Each version gets a `CHANGELOG.md` entry**, with a *Decisions* note for anything that
  deviates from the spec.
- **Versions are kept aligned** in `backend/pyproject.toml`, `backend/app/main.py`
  (`_APP_VERSION`, used by FastAPI and Sentry), `frontend/package.json`, and the `CLAUDE.md` status header. After
  bumping, run `uv lock` (backend) and `npm install --package-lock-only` (frontend).
- **Keep this file current** when the state changes.
- **Database schema:** edit `app/db/models.py`, then run
  `uv run alembic revision --autogenerate -m "..."` and review the result. Never edit
  revision `0001`: pre-migration databases are adopted by stamping it.

---

## 7. Running and testing

```bash
# backend (dev): migrations run automatically on startup in development
cd backend
cp .env.example .env                       # APP_ENV=development; without it the API acts as production
uv sync --extra dev
uv run --extra dev pytest                  # `uv run pytest` alone fails: pytest is in the dev extra
uv run uvicorn app.main:app --reload --port 8001
#   GET /briefing/demo (JSON), /briefing/demo.html; PDF = POST /briefing.pdf with a FlightRequest

# frontend
cd frontend
npm ci
npm run dev                                # http://localhost:3000 -> API on :8001 (NEXT_PUBLIC_API_BASE to change)
# production build = static export in frontend/out/ (no Node server); served by nginx in Docker

# Postgres migration test locally (needs an empty, disposable database)
MYEASYVFR_TEST_POSTGRES_URL=postgresql://user@host:5432/db uv run --extra dev pytest tests/test_migrations.py

# whole stack in Docker
cp .env.example .env                       # JWT_SECRET + POSTGRES_PASSWORD
docker compose up -d --build               # Postgres 16 + API :8000 + web :3000
```

- **PDF output** needs pango (`brew install pango` on macOS). HTML and JSON work without
  it.
- **Production settings** (`backend/.env.example`, `app/settings.py`):
  - `APP_ENV`: unset means production.
  - `JWT_SECRET`: required, at least 32 bytes.
  - `CORS_ORIGINS`.
  - `DATABASE_URL`: plain `postgres://` URLs are accepted.
  - `SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_TRACES_SAMPLE_RATE`: optional error
    tracking. `NEXT_PUBLIC_SENTRY_DSN` is the browser equivalent (web build arg).

---

## 8. CI (`.github/workflows/ci.yml`)

Runs on every push, on demand, and weekly (Monday 05:17 UTC, on `main`).
- **Backend tests:** Ubuntu 24.04 with the WeasyPrint libraries and a Postgres 16
  service.
  - `MYEASYVFR_REQUIRE_PDF=1` turns a missing PDF library into a failure instead of a
    skip.
  - Coverage is measured over the whole `app` package (~97%), and the run fails if
    engine coverage drops below 95%.
- **Frontend:** `tsc` and `next build`.
- **Dependency audit:** `npm audit --audit-level=high` and `pip-audit` on the lockfile.
- **Rust engine:** `cargo fmt`/`clippy`/`test` of `engine-rs/`, then builds the PyO3
  extension with maturin and runs the differential tests (`VFR_REQUIRE_RS=1`,
  `VFR_DIFF_EXACT=1`) and the engine-switch tests (`test_engine_rs_backend.py`,
  `test_engine_backend.py`).
- **Docker:** only after both test jobs pass; on amd64 and arm64.
  - Runs `compose up --build --wait`, then a smoke test: health, frontend, register,
    login, `/auth/me`, a PDF, and an API restart.
  - The sample PDF is uploaded as an artifact.

- **SonarCloud:** after both test jobs pass. It runs CI-based analysis (automatic
  analysis is off), with project `atikf3_myeasyvfr` and organisation `antoperso`.
  - **Setup:** `sonar-project.properties` at the root.
  - **Coverage:** taken from the backend job's `coverage.xml` (the whole `app` package).
    The frontend is excluded from coverage because it has no tests yet.
  - **Version:** `sonar.projectVersion` comes from `backend/pyproject.toml`, and "new
    code" = "previous version". So **bumping the version starts a new new-code period**;
    keep doing it once per changelog entry.
  - **Auth:** secretless (OIDC). The job has `id-token: write`, and
    `SonarSource/sonarqube-auth-action` gets a short-lived token right before the scan.
    No `SONAR_TOKEN` secret is stored. This needs secretless analysis turned on for the
    `antoperso` organisation in SonarCloud. Before 0.17.0 the job checked for a secret
    that didn't exist, so CI skipped the scan.
  - **Sandbox:** sonarcloud.io is blocked in the original sandbox environment. The
    `myeasyvfr` cloud environment allows it, so pick that environment to read issues
    through the Sonar API.
  - **Reading results here:** on PRs, the quality gate also shows as a GitHub check.

- **Supply-chain settings (0.17.0):**
  - Third-party actions are pinned by commit SHA.
  - Backend dependencies install wheels only (`uv sync --no-install-project --no-build`),
    and the app is imported from the source tree (pytest `pythonpath`).
  - `npm ci --ignore-scripts` in CI and in the web image. If a dependency ever needs an
    install script, that step will break, so allow it deliberately.
- **Reading issues through the API:** the Sonar project is private, so the Web API needs
  a token. Have the owner save a short-lived SonarCloud personal token as a network secret
  for `sonarcloud.io` (`request_credential`); never paste it in chat. Then use
  `/api/issues/search?componentKeys=atikf3_myeasyvfr&branch=main&resolved=false` and
  `/api/hotspots/search?projectKey=atikf3_myeasyvfr&branch=main`. The "Agent apps for
  GitHub" token option only serves Sonar's own agent app inside GitHub, not this sandbox.
- **Open Sonar items:** the false positives and deliberate design choices listed in
  CHANGELOG 0.17.0 and 0.17.1, to be marked in SonarCloud.
- **Branch analysis:** the plan doesn't expose results for branches other than `main`,
  and the gate on a branch compares against the last `main` analysis. To see issues, read
  them on `main` after the merge.

The repo is **private**, so read run status with the GitHub MCP tools
(`actions_list` / `get_job_logs`), not anonymous `curl`.

---

## 9. Notes for the Claude cloud sandbox (learned the hard way)

- **Blocked hosts:** the proxy blocks aviationweather.gov, skybriefing.com,
  tile.openstreetmap.org, docs.oracle.com, Debian mirrors and ghcr.io blob storage.
  Locally, weather and DABS therefore read INCOMPLETE and map tiles don't load. Tests use
  fakes. Ubuntu mirrors, PyPI, npm and Docker Hub work.
- **Docker:** the client is installed, but no daemon runs by default. `dockerd &` works.
  - **Problem:** build containers don't trust the proxy's CA. BuildKit also resolves
    `FROM ubuntu:24.04` from the registry, ignoring a local image with the same tag.
  - **What worked:** build a patched base (`FROM ubuntu:24.04` + `/root/.ccr/ca-bundle.crt`
    + https apt sources + `https_proxy=$HTTPS_PROXY` (the port changes per session; read it
    from the env, it was 34567 once and 38607 another time), `SSL_CERT_FILE`,
    `UV_SYSTEM_CERTS=1`) tagged `sandbox-ubuntu:24.04`.
  - **Then:** build from a scratch copy of the Dockerfile with only the `FROM` line
    changed, using `--network host`. Never commit the sandbox changes.
- **Local Postgres:** the binaries are in `/usr/lib/postgresql/16/bin`. Run as a non-root
  user (e.g. `useradd pgtest`; `runuser -u pgtest -- initdb ...`). Keep the data directory
  outside `/tmp/claude-0`, whose permissions get reset.
- **Next.js:** `next start` spawns a child `next-server` process. After the run, stop it
  with `pkill -f next-server`; a stale one keeps port 3000 and serves an old build.
- **Waiting:** plain `sleep` waits are blocked. Wait on CI with a background `until`
  loop polling the API above.

---

## 10. Code map

```
backend/app/
  engine/          pure + tested: weight_balance, fuel, navlog, minima, performance, units;
                   backend.py = ENGINE_BACKEND dispatch (Python / Rust / shadow) the assemblers call
  ingest/          weather_avwx (live), dabs (PDF parse + geo), skybriefing (stub), cache.py (TTL), route_import/ (.fpl/.gpx)
  assemble/        briefing.py = orchestrator + overall verdict (§4); sections/ = one module per section;
                   sources.py (parallel fetch, freshness), links.py, geo.py, constants.py
  render/          Jinja2 template (one-page sheet) + WeasyPrint fit loop
  models/          Pydantic: flight, aircraft (+ PerformanceTable), briefing (Flag, SectionTable), weather
  routers/ auth/ db/   accounts, profiles, saved routes, admin (_validation.py: 422 helpers); auth/ratelimit.py; db/migrate.py = `python -m app.db.migrate`
  overrides.py, community_docs.py   admin overrides of the YAML community data, audit, verification; admin.py = `python -m app.admin` CLI
  observability.py opt-in Sentry
  settings.py      env config, fails closed outside development
  config/          aircraft/HBOJI.yaml, minima/{student,ppl_standard,ch_vfr_legal}.yaml, club/LSGL.yaml
  resources/       ch_vfr_links.yaml, ch_frequencies.yaml (CONFIRM: placeholders = not yet supplied)
backend/migrations/  Alembic (0001 = baseline, 0002 = admin + community_documents + audit_log)
backend/tests/       22 test modules + conftest.py (pins APP_ENV=test; shared api/client/register fixtures)
frontend/            Next.js 15 (static export), Tailwind v4, Leaflet, messages/{en,fr,it}.json; nginx.conf for the image
                     app/page.tsx = composition only; hooks/ = state + effects; components/panels/ = one per sidebar category
docker-compose.yml, backend/Dockerfile, frontend/Dockerfile, .env.example
.github/workflows/ci.yml
docs/                this file, cloudflare-access.md, ios-share-wrapper.md (proposed, not built)
```
