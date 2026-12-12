# Changelog

All notable changes to myEasyVFR. Format loosely follows
[Keep a Changelog](https://keepachangelog.com/); versions are build milestones,
not releases. Dates are absolute.

`CLAUDE.md` remains the authoritative spec/brief. This file records what was
actually built against it, including deliberate deviations (see **Decisions**).

---

## [Unreleased]

- **`ppl_standard` visibility caution band 12 → 10 km** (owner decision). METAR/TAF
  visibility caps at 10 km ("9999"), so the 12 km band made every report CAUTION. Now
  8 to just under 10 km is CAUTION and 9999 is OK.
- **Safety fixes: NOTAM classification, unverified profiles, minima override, unknown flags.**
  NOTAMs are classified by explainable keyword rules (AD/RWY CLSD, R/D/P area ACT,
  TEMPO RESTRICTED, OBST, other); a closure at departure/destination overlapping the
  flight window is NOGO, otherwise CAUTION, and any non-empty list is at least CAUTION
  (each row names its rule). The 6 h "NOTAMs checked" confirmation must now also be
  within 6 h before ETD. An unverified (demo) profile can never read GO: overall is at
  least INCOMPLETE with a W&B reason row, and the UI/PDF show "DEMO — not a verdict"
  (EN/FR/IT). The flat `gust_spread_caution_kt` override is honoured. The frontend no
  longer crashes on unknown flag strings (renders as NO-GO and warns).
- **Daylight check and honest Performance verdict.** New pure
  `engine/daylight.py` (NOAA solar algorithm, no dependency, ±2 min; sunrise,
  sunset, civil twilight at −6°; polar day/night return `None` instead of
  raising). The Timetable now computes ETA (ETD + nav-log time) and sets NOGO
  when ETA + `reserve_time_h` (default 0.5 h) is after the end of evening civil
  twilight at the destination, or ETD is before morning / after evening civil
  twilight at the departure (an ETD of 22:30 in November was "OK" before);
  CAUTION within 30 min; INCOMPLETE when the route is not flyable or aerodrome
  coordinates are unknown. New bool threshold `night_vfr_allowed` (default
  `false` in all shipped profiles = day VFR only); `true` turns NOGO into
  CAUTION "night VFR". The Performance section is INCOMPLETE (not INFO) when
  distances cannot be computed (no AFM table, no METAR conditions, or take-off
  weight above the table's); a table at or above the actual weight is used and
  says so. Engine functions are unchanged (Rust differential test unaffected).
- **Safety fix: the TAF is evaluated over the flight window, and the weather is
  judged at the ETD, not "now"** (audit bugs; Python and Rust engines, exact
  differential parity). (1) The TAF used to be kept as raw text (`trend=None`, an
  `n/a` INFO row that `worst()` ignored), so a `TEMPO 1500 +TSRA BKN005CB` over
  the flight read OK. `ingest/weather_avwx.py` now decodes the raw TAF into BASE /
  FM / BECMG / TEMPO / PROB30/40 (incl. PROB TEMPO) groups with UTC validity
  (pure decoder; an undecodable TAF keeps no groups). The engine evaluates every
  period overlapping the window ETD → ETA (ETA = ETD + nav-log total time; ETD +
  1 h, said in the row note, when the nav log has no total) with the METAR rules
  (visibility, ceiling, wind, gust spread, crosswind, phenomena). Policy: the
  prevailing forecast (BASE, FM, the state after each BECMG; old and new state
  both during a BECMG) below minima = the METAR flag (NOGO); TEMPO/PROB below
  minima = CAUTION, never lower ("temporary/probable … plan an alternative"). A
  TAF missing (alternate included, owner decision), undecoded, not covering the
  whole window, or an unknown window = INCOMPLETE, never INFO. One row per
  failing period (group, values, thresholds), or one "within minima" row. (2) A
  METAR observed more than 2 h from the ETD (`metar_representative_min`, an
  `evaluate()` argument, not a profile key) is context only: its decision rows
  become INFO ("context only: observed … before ETD") and, unless a TAF covers
  the window, a "METAR vs ETD" INCOMPLETE row is added. Staleness vs "now" is
  unchanged; an unknown observation time keeps the METAR flags. A station with
  neither METAR nor TAF now has one `METAR/TAF none issued` row.
  `engine/backend.py` and `build_weather_section` take `etd`/`eta` (`flight`,
  `nav`); `assemble/briefing.py` passes them (one-line change).

- **Rust engine behind a feature flag (`ENGINE_BACKEND`, default `python`).**
  The assemblers now call one adapter, `app/engine/backend.py`, instead of the
  engine modules. `rust` computes W&B, fuel, nav log, performance and minima with
  the PyO3 extension `vfr_engine_py` (`engine-rs/`) and converts the results back
  into the same Python objects (briefing JSON/HTML identical, tested end to end
  on the demo flight and 8 varied flights in two weather scenarios). `shadow`
  serves Python and reports any Rust difference (warning log, Sentry when
  configured). Any Rust failure falls back to Python for that call; a missing
  extension falls back everywhere with a startup warning. An unknown value fails
  the startup. `/healthz` now also returns the engine status. The API image
  builds the abi3 wheel (Rust 1.97.0, maturin 1.16.0, `--locked`) from the
  `engine-rs` build context (`docker-compose.yml` passes it; plain `docker build`
  needs `--build-context engine-rs=engine-rs`). Recommended rollout: `shadow` in
  production first, then `rust`.
- **Minima policy (Python engine; Rust port to follow).** (1) A core check
  (visibility, ceiling, wind, crosswind, gust spread) whose limit is absent from
  the profile now emits an explicit `INCOMPLETE` row ("not evaluated" / "no limit
  in profile") instead of being silently dropped (crosswind only for route
  aerodromes, as before); a METAR without wind speed gets the `INCOMPLETE`
  wind row even when only a crosswind limit is set. (2) `gust_spread_max_kt: 0`
  now means "no gusts allowed" (spread > 0 is `NOGO`); it used to disable the
  check. (3) `bands.gust_spread_caution_kt` is wired: spread above it (and within
  the max) is `CAUTION`. Shipped profiles set all limits, so only `ppl_standard`
  briefings change (gust spread 9-12 kt is now `CAUTION`).
- **Removed the stale root `config/` copies** (`config/minima/student.yaml`,
  `config/aircraft/HBOJI.yaml`), left over from the initial commit. The app only
  loads `backend/app/config/`, and the copies had drifted: under the root
  `student.yaml`, a 9999 METAR would read CAUTION.
- **Minima thresholds are validated by type at every boundary.** The profile
  `thresholds` dict was untyped: a bool counted as 1, a string or null
  `metar_max_age_min` or a non-dict `bands` crashed the engine, huge ints overflowed.
  One shared validator (`models/minima_schema.py`) now requires numeric keys to be
  int/float (not bool), finite, 0 to 1e9, list keys to be lists of strings and `bands`
  to be a dict of such numbers; unknown keys are kept. It guards YAML loading
  (`MinimaProfile`, fails at load), private minima profile creation (422) and
  `minima_override` on briefing requests (422). The engine guard stays and now applies
  the same rules, so a bad row already stored degrades to the INCOMPLETE "Minima
  profile" row instead of crashing. No threshold values or absent-key behaviour changed.
- **NaN METAR readings no longer read OK.** NaN fails every comparison, so a
  visibility or wind speed of NaN (from `_num("nan")` or a JSON `NaN` upstream)
  passed the minima checks as OK. Non-finite readings, and negative visibility,
  wind or gust, are now treated as missing, which the minima engine reports as
  INCOMPLETE. The Rust minima differential test found it.
- **Engine: no more inf/NaN/crash on extreme inputs; Rust port now agrees.** Five edge
  cases the Rust port had pinned as divergences are fixed in Python (no verdict becomes
  more favourable) and mirrored in `engine-rs/`: (1) W&B totals that overflow (fuel
  ~1e308 USG) give a clean NOGO with zeroed rows/totals and a `total (not finite)`
  entry; (2) a nav-log total distance that overflows is `None`, all totals are `None` and
  `NavLogResult.feasible` is false whenever a total is missing; (3) a NaN, negative or
  infinite default reserve sets `default_reserve_invalid` and a CAUTION "Invalid default
  reserve" row in the Fuel section (NOGO still wins); (4) `hours_to_hhmm` renders "—" for
  negative, non-finite or > 1e6 h; (5) `pressure_altitude_ft`, `density_altitude_ft` and
  `isa_temp_c` return `None` outside their real, finite domain and the Performance
  section shows "not computed". The `test_divergence_*` tests are now equality
  assertions; new regression tests in `backend/tests/test_nonfinite_edge_cases.py`.

---

## [0.18.0] — 2026-11-27 — Safety hardening (guardrail audit)

A read-only audit by four subagents (Opus on the engine, Sonnet on the backend
and frontend/CI, Haiku on metrics) found cases that SonarCloud and 97% coverage did
not: inputs where the briefing read **GO** when it should have read NOGO or
"verify manually". Each was confirmed with a probe, fixed in its own worktree,
and pinned with a regression test. Backend tests: 341 → 479.

### Fixed — weather & minima (§6.4, §9)
- **Missing data is INCOMPLETE, never INFO.** No METAR at a route aerodrome, an
  empty METAR, missing visibility or wind, and weather unavailable used to be
  INFO, which `worst()` ignores, so a missing departure METAR could still give OK.
- **CAVOK** is read only from the observation group; `BECMG CAVOK` in the trend
  no longer overrides an observed 3 km.
- **Vertical visibility** (`VVnnn`, aviationweather `OVX`) counts as a ceiling. A
  BKN/OVC/VV layer with no base, or no sky report, is INCOMPLETE.
- **Compound weather codes** (TSGR, SHGR, FZFG, BCFG, MIFG, VCTS, SHRASN…) are split
  into descriptor + phenomena and matched against the profile lists.
- **Crosswind.** There is no runway data in the repo and none is invented (§11).
  If the total wind or gust is within the caution band, that also bounds the
  crosswind, so the check is OK. VRB wind above the crosswind limit is CAUTION.
  Anything else is INCOMPLETE: "Crosswind not evaluated — verify against runway
  in use". VRB is displayed as "VRB", not 0°.
- **METAR age.** New profile key `metar_max_age_min` (90). An older METAR, or one
  with an unknown observation time, is INCOMPLETE and the age is shown.
- **Missing TAF** for dep/dest is INCOMPLETE, no longer silent.
- **Malformed upstream items** are dropped per station instead of raising.
- **Non-finite or negative minima overrides** are rejected. A NaN threshold used
  to disable its check.

### Fixed — nav log, W&B, fuel, models (§6.1–6.3)
- **Infeasible legs.** Headwind ≥ TAS (previously a 500) or crosswind > TAS
  (previously a plausible but impossible GS) mark the leg infeasible. Route
  totals become `None`, and Timetable, Nav log and Fuel go NOGO. No inf or NaN
  reaches the output.
- **Unknown load station** (e.g. `bagage`) is NOGO with an "Unknown station" row,
  or 422 with `aircraft_override`. It used to be silently placed at arm 0.
- **Input validation.** Rejected with 422: NaN, inf and negative loads and fuel;
  non-positive weights, burn and density; routes with no legs (max 100 legs);
  bad course and wind ranges; JSON `NaN` literals (previously a 500).
- **CG envelope** needs ≥ 3 distinct vertices, non-zero area and no
  self-intersection.
- **Fuel overflow.** A non-finite computed quantity is NOGO. A subnormal burn
  (e.g. 5e-324) passed the `> 0` check, `extra / burn` overflowed, and the table
  read **OK with an infinite block time**. The Rust differential soak found it.
- **Fuel reserve** below the profile's `reserve_time_h` is CAUTION.
  `table_lookup` returns None instead of NaN.
- **Property-based tests** (`hypothesis`) cover nav-log invariants (finite or
  explicitly infeasible; heading in [0, 360); GS ≤ TAS + WS; the wind-triangle
  vector identity), W&B invariants and model rejection. They found
  `_norm360(-7e-15) == 360.0`, now fixed.

### Fixed — DABS, auth, inputs
- **Untrustworthy DABS parses.** A parse is unavailable (INCOMPLETE) when the
  PDF has no text, zero rows parse, more than 10% of blocks fail the row regex,
  or the bulletin date is missing or doesn't match the ETD date. An ETD 2 or
  more days ahead reads "not yet published".
- **DABS proximity** uses (centre distance − radius). Areas with no centre point
  are INCOMPLETE ("proximity not checked"). Manual routes state the limitation.
- **Auth.** Passwords over 72 bytes get 422 (previously a bcrypt 500), and bcrypt
  runs off the event loop. Emails are case-insensitive. Migration `0003` adds a
  unique `lower(email)` index.
- **Limits.** `/route/import` is capped at 1 MB (413), parsed in a thread, and
  limited to 200 points. ICAO codes are validated before fetch or caching, and
  the cache holds at most 256 entries. Admin verify requires `expected_revision`.

### Fixed — frontend
- **Stale verdict.** After an input change, an error, or while a request is in
  flight, the badge greys to "STALE — regenerate" (EN/FR/IT), and export and
  save are disabled. Exports use the flight that produced the shown briefing.
- **Small hardening.** Resource links are limited to `http(s)`, and localStorage
  access is guarded.

### CI & tooling
- **Triggers:** the `pull_request` trigger is added.
- **Pinning:** all actions are SHA-pinned.
- **Dependabot:** covers uv, npm, Actions and Docker.
- **Backend checks:** `ruff check` (Ruff pinned at 0.16.9, 0 findings) and
  `mypy app/engine` now run as CI checks.
- **Frontend checks:** ESLint (flat config) and vitest 5. vitest 3 pulled in
  critical advisories; `npm audit` now reports 0 vulnerabilities.
- **Sonar quality gate:** blocking on `main` (`sonar.qualitygate.wait`). The
  SonarCloud plan exposes gate results for `main` only.

### Behaviour changes to know
- **Demo weather:** the demo departs LSGL, which issues no METAR, so its weather
  section now reads INCOMPLETE. This is correct under the rule.
- **DABS date:** a past ETD, or one 2 or more days out, shows DABS as INCOMPLETE.
- **Stored data:** saved routes or private profiles stored with now-invalid data
  (no legs, a degenerate envelope) fail validation when loaded.

---

## [0.17.1] — 2026-11-27 — SonarCloud full-scan clean-up

After 0.17.0, CI scanned `main` in full for the first time. Before, the scan had been
silently skipped, and the old baseline didn't include v0.16.0's code. The scan
reported 255 code smells, with 0 bugs, 0 vulnerabilities and 0 hotspots. Nearly all of
them are fixed here, by five subagents (Haiku for the mechanical fixes, Sonnet for the
logic), each in its own worktree. Every batch was reviewed and checked before merging.
No behaviour change.

### Changed
- **Backend complexity** (S3776 ×9): `engine/minima.py`, the DABS, performance and
  route section builders, `assemble/geo.py`, `config_loader.validate_document`, the DABS
  PDF parser and the Garmin FPL parser are split into small helpers.
  - **Same output:** row order, flag precedence and `worst()` are unchanged.
  - **Checked against the old code:** a randomised differential check (about 3,600
    minima cases, 500 route geometries, 400 DABS and 400 performance cases, the Garmin
    parser, `validate_document` and the real DABS PDF) gave byte-identical JSON. The
    reviewer re-ran it independently.
  - **14 characterization tests**, in `tests/test_refactor_characterization.py`, pin
    branches that weren't covered before. They pass on both the old and the new code.
- **DABS radius:** the regex is replaced by `_radius_nm_token()`, a linear scan with no
  backtracking. Sonar doesn't credit possessive quantifiers.
  - Over all 5,380,840 strings up to 7 characters (alphabet `1.2 NMXk/`), it returns
    exactly what `([\d.]+)\s*NM` captured.
  - A malformed radius still makes the parse fail loudly (see 0.17.0).
- **API docs:** error responses (400/401/403/404/409/415/422/503) are now documented in
  OpenAPI through shared dicts in `routers/_responses.py` (S8415). Redundant
  `response_model` arguments are removed where the return annotation is the same model
  (S8409). A diff of `app.openapi()` shows only the added error responses.
- **Backend tidy-ups:**
  - Module constants replace repeated literals. (S1192)
  - PEP 695 generics in `ingest/cache.py` and `routers/_validation.py`. (S6792/S6796)
  - The unused `icaos` parameter is removed from the private `_notam_section`. (S1172)
  - Unused geometry locals removed, and briefing sections assembled with `extend`.
  - The `noqa` comment syntax is fixed.
- **Tests:** 123 composite `assert a and b` are split into one assert per condition
  (S9073). An AST check confirmed that no condition was lost. 4 `try/except →
  pytest.fail` wrappers are removed (S8714).
- **Frontend:**
  - `Readonly` props. (S6759 ×36)
  - Nested ternaries extracted. (S3358)
  - `string & {}` keeps the open string unions while keeping autocomplete. (S6571)
  - `<output>` instead of `role="status"`, plus the `replaceAll`, `dataset` and
    template-literal fixes.
  - Inner components hoisted to module level. (S6478)
  - The i18n context value is memoized. (S6481)
  - **Stable list keys** (S6479). Read-only tables use content keys. Editable lists (legs,
    frequencies, stations, CG vertices) get generated row ids from the new
    `lib/useRowKeys.ts`. The ids are never sent to the API. A Playwright check confirmed
    that inputs keep focus while typing.

### Decisions
- **Left as is (deliberate design), for the owner to mark in SonarCloud:**
  - `python:S7503` "async without await" on `auth/deps.py` `require_admin` (a FastAPI
    dependency; making it sync moves it onto the threadpool), on `StubDabsProvider.fetch`
    and on the SkyBriefing stub. Both stubs implement async Protocols that their callers
    `await`.
  - `python:S1172` on the SkyBriefing stub's `icaos`. It's part of the `NotamProvider`
    Protocol, which the real P4 client will use.
  - `typescript:S6819` on the admin confirm dialog (`role="dialog"` → `<dialog>`). A
    native `<dialog>` brings browser styles and modal behaviour, which is a visual change
    to decide on separately.
  - `typescript:S6754` on `i18n.tsx` (`setLocaleState`). The name `setLocale` is already
    taken by the public callback.
  - `python:S5886` in `ingest/cache.py`. The annotation is fixed. If it still fires,
    it's a false positive from the typing of `dataclasses.replace`.
  - `python:S8415` on the 404/403 raised in the shared helpers
    `_resolve_aircraft_profile` and `_build` (`main.py`). Every route that calls them
    documents 404/403 through `_BRIEFING_RESPONSES`, but Sonar only links a raise to the
    decorator of the function it sits in.

---

## [0.17.0] — 2026-11-27 — SonarCloud clean-up

All 21 open SonarCloud issues on `main` (quality profile "Sonar way comprehensive") were
triaged. 19 are fixed. 2 are false positives, listed below so the owner can mark them in
SonarCloud. There were no security hotspots. No briefing behaviour changes. This version
bump starts a fresh new-code period.

### Changed
- **CI supply-chain hardening** (`.github/workflows/ci.yml`).
  - `astral-sh/setup-uv` is pinned to a full commit SHA (v7.6.0). GitHub's own
    `actions/*` stay on tags. (S7637)
  - Backend dependencies install wheels only: `uv sync --no-install-project --no-build`,
    so no sdist build script can run. The app itself isn't installed: pytest imports it
    from the source tree (`pythonpath = ["."]` in `pyproject.toml`), and the test steps
    use `uv run --no-sync`. (S8541)
  - `npm ci --ignore-scripts`. No dependency in the lockfile has install scripts today.
    (S6505)
  - Type check runs through the new `npm run typecheck` script instead of `npx tsc`,
    so `npx` can't fetch a package on the fly. (S6505, S8543)
- **SonarCloud CI analysis now actually runs, without a stored secret (OIDC).** The job
  used to gate on a `SONAR_TOKEN` secret that was never set, so CI skipped the scan.
  It now requests `id-token: write` and runs `SonarSource/sonarqube-auth-action`
  (pinned by SHA) right before the scan, as SonarCloud's secretless-analysis docs
  describe.
- **Dockerfiles:** the API image's `uv sync` adds `--no-build`, and the web image's
  `npm ci` adds `--ignore-scripts`. (docker:S8541, docker:S6505)
- **DABS radius regex** (`ingest/dabs.py`): rewritten to run in linear time. The lookbehind
  and possessive quantifiers give exactly the same captures as before. (S8786)
  - New tests compare it with the original pattern on typical and malformed inputs, and
    check that adversarial inputs finish quickly.
- **Frontend:** (none of these change behaviour)
  - `Number.parseInt` / `Number.isNaN` replace the globals. Every argument was already a
    number. (S7773)
  - `reduce()` gets an initial value (`flags[0]`), and the empty case still returns
    early. (S6959)
  - Login labels are linked to their inputs with `htmlFor`/`id`, for both email and
    password. (S6853)
  - Fire-and-forget promises are marked with `void`. Each callee already catches its own
    errors. (S9383)

### Decisions
- **A malformed DABS radius still fails the parse loudly.** The first rewrite of the
  regex (S8786) ignored a malformed radius such as `1.2.3NM`. The previous code let
  `float()` raise, which marks DABS unavailable ("verify manually"). The radius feeds the
  proximity check (`radius + 5 NM`), so ignoring it could hide an active area without any
  warning. The pattern was therefore kept exactly equivalent, and a test pins this.
- **Not fixed: false positives for the owner to mark in SonarCloud.**
  - `githubactions:S8482` (×2, BLOCKER) on the Docker job: `docker compose up --build`
    and the `curl` smoke test. Compose builds this repository's own Dockerfiles, and
    `curl` only calls `localhost`. Nothing downloaded is executed.

---

## [0.16.0] — 2026-11-27 — Admin editor for community data, login rate limiting

Wave 3 of the optimization plan (`docs/HANDOFF.md` §3.2). The admin editor was built by an
agent in a separate worktree. Rate limiting and the Cloudflare Access plan were done
alongside it. Everything was then reviewed, merged and verified together.

### Added
- **Admin role.**
  - **Storage:** `users.is_admin`, added by Alembic migration `0002`.
  - **Granting:** after the person has registered, run
    `python -m app.admin grant|revoke|list <email>` (in Docker:
    `docker compose exec api python -m app.admin grant <email>`).
  - **API:** `/auth/me` returns `is_admin`, and the app shows an "Admin" link only to admins.
- **Admin editor at `/admin`** for the community data: aircraft profiles, club
  procedures, resource links and frequencies.
  - **YAML stays the seed.** An admin edit is stored in the new `community_documents`
    table and overrides that file. "Reset to file" removes the override.
  - **Editing:** a YAML text editor with the file version alongside. A source or note
    is required for every change.
  - **Validation:** edits go through the same models as the files. Invalid YAML or
    content answers 422 with the line, column or field.
  - **Stale writes:** a revision check answers 409, so two admins can't silently
    overwrite each other.
  - **Club documents** now have a Pydantic model (`models/club.py`).
  - **UI:** EN/FR/IT. The page tells the editor to enter values only from the current
    AFM, weighing report, VAC or official source, never from memory.
- **Audit log** (`audit_log`, append-only).
  - **What it records:** every edit, verify, unverify, reset, grant and revoke, with the
    actor, the time, the before and after content, and the note.
  - **No changes allowed:** no endpoint updates or deletes rows, and an ORM guard
    refuses it in code.
  - **Where to see it:** each document's history is shown in the editor.
- **Verification of community aircraft profiles** (spec §9/§11).
  - **Who:** only an admin can verify, and must give the source the values were checked
    against (e.g. "AFM rev. 12 + weighing report 2026-03-04"). It records who, when and
    against what.
  - **Edits reset it:** any later content edit, or a reset to file, clears
    verification, so changed data must be re-checked. The demo-data banner keys off it
    as before.
  - **Display:** the W&B source line in the briefing reads "Verified by … on … against …"
    and still fits on the one-page PDF.
- **Export:** `GET /admin/export` returns all overrides as YAML files in a zip, so they can
  be committed back to the repository.
- **Login and registration rate limiting** (`auth/ratelimit.py`).
  - **Login:** 5 failed logins per account per 15 min (a success clears the count),
    and 30 login attempts per client IP per 5 min.
  - **Registration:** 5 per client IP per hour. Already-registered emails (409) count
    too, which slows email enumeration.
  - **Over the limit:** the API answers 429 with `Retry-After` and "try again in N min".
  - **Settings:** `RATE_LIMIT_*` makes the limits configurable. Behind a proxy,
    `RATE_LIMIT_IP_HEADER` names the real-client-IP header (`CF-Connecting-IP`, or the
    right-most `X-Forwarded-For` entry).
- **SonarCloud analysis in CI** (`sonar-project.properties`, a `sonar` job), after the
  test jobs.
  - **Coverage:** whole-backend coverage (~97%) is reported. The 95% engine gate is
    kept as its own step.
  - **Version:** CI sends `sonar.projectVersion` from `backend/pyproject.toml`, so
    "new code" = everything since the previous version.
  - **Frontend:** excluded from coverage, because it has no tests yet.
  - **Token:** the job is skipped with a notice when `SONAR_TOKEN` isn't set.
- **`docs/cloudflare-access.md`:** how to run a private beta behind Cloudflare Access
  with no code changes, serving web and API from one hostname. This is a plan; hosting
  isn't set up yet.

### Decisions
- **`ADMIN_EMAILS` is development-only.** The API refuses to start in production when
  it is set.
  - **Why:** sign-up doesn't verify email ownership, so anyone could register a listed
    address first and become admin.
  - **In production:** register first, then grant with the CLI.
- **Admin overrides are cached in-process,** loaded at startup and refreshed after each
  write. That matches the single uvicorn worker per API container. Scaling out needs a
  shared cache first. This is noted in `overrides.py` and the Dockerfile.
- **Rate-limit counters are in-process** for the same reason.
- **`revision` counts audit entries,** so a reset-then-edit can't reuse an old revision
  number.

### Known limitations
- **Lost YAML comments:** overrides are stored as JSON, so the provenance comments in
  the YAML files don't survive in the edited text. The file version is shown beside it.
- **No content check:** verifying records a human's claim and doesn't inspect the
  values. An admin could verify a profile that still has the known placeholders.
- **Concurrent writes:** two admin writes in the same instant could both pass the
  revision check. The risk is low with one or two admins.

### Verified
- **Tests:** backend 312 passed and 1 skipped (Postgres, in CI). New: `test_admin.py`
  (36 tests), `test_ratelimit.py`, and settings tests for the production refusal. PDF
  one-page tests pass with `MYEASYVFR_REQUIRE_PDF=1`.
- **Frontend:** `tsc` and the static build pass, and `admin.html` is exported.
- **Browser (Playwright):**
  - Non-admins see "Admins only".
  - Editing HB-OJI and verifying it showed the "Verified by" line and removed the demo
    banner. Editing again brought the banner back.
  - A stale second tab got the 409 message, and reset to file worked.

---

## [0.15.0] — 2026-11-27 — Error tracking, broader tests (five bugs fixed), code health

Wave 2 of the optimization plan (`docs/HANDOFF.md` §3.2). Built by parallel agents in
separate worktrees, then reviewed, merged and verified together.

### Added
- **Error tracking (opt-in, off by default).**
  - **API:** Sentry via `app/observability.py`. Set `SENTRY_DSN`; `SENTRY_ENVIRONMENT`
    defaults to `APP_ENV`, and `SENTRY_TRACES_SAMPLE_RATE` defaults to 0 (errors only).
  - **Browser:** `components/Observability.tsx`, enabled by `NEXT_PUBLIC_SENTRY_DSN` at
    build time.
  - **Privacy:** no request bodies, cookies, auth headers or emails are sent. With no DSN,
    nothing is initialised and nothing leaves the server.
- **Tests:** 94 new tests, from 166 to 260. They cover the profile and saved-route routers,
  the main endpoints (`/briefing*`, demo routes, route import), HTTP ingest (respx), the
  cache and observability.
  - **Coverage:** whole-backend coverage went from 86% to 96%. Engine coverage is
    97.9% (the CI gate stays at 95%).
  - **Async coverage:** coverage now follows SQLAlchemy's greenlets
    (`concurrency = ["greenlet", "thread"]`), so `--cov=app` measures the DB-backed
    routers correctly.

### Fixed (found by the new tests)
- **Privacy:** any logged-in user could fork, and therefore read, another user's
  private aircraft profile. They now get 404, as with update and delete.
- **Invalid aircraft** on profile create or update answered 500. It now answers 422 with
  the validation errors, and leaves the stored profile untouched.
- **Invalid flight** on saved-route create or update answered 500. It now answers 422.
- **Missing or blank name** on a minima profile or saved route answered 500. It now
  answers 422.
- **Malformed XML** in `.fpl`/`.gpx` import answered 500. It now answers 422 ("Could not
  parse route file").

### Changed (no behaviour change)
- **`assemble/briefing.py` split into a package.** It was ~930 lines; the orchestrator is
  now 159 lines.
  - **New modules:** `constants.py`, `links.py`, `sources.py`, `geo.py`, plus
    `sections/` with one module per protocol section (timetable + nav log, weather,
    DABS, NOTAM, route + radio, W&B, performance, documents + announcement, fuel).
  - **Compatibility:** private helpers are re-exported from `app.assemble.briefing`, so
    existing imports keep working.
  - **Proof:** the JSON and HTML output across five scenarios (all sources present, all
    unavailable, all providers raising, NOTAM confirmed, foreign route beyond range) was
    diffed before and after. It is identical.
- **`frontend/app/page.tsx` broken up.** It went from 695 to 104 lines.
  - **Hooks:** `hooks/` holds `useBriefing`, `useFlightWorkspace`, `useAccount`,
    `useContentWidth` and `useActiveStep`.
  - **Components:** `TopBar`, `ExportButtons`, `SavedRoutesPanel`, `ResizeHandle` and
    `panels/` (one per sidebar category).
  - **Steps:** `lib/steps.ts` holds the step definitions and the sidebar's worst-flag logic.
  - **Proof:** before/after screenshots of every category at tablet size match. The only
    difference is the "Generated" timestamp.
  - **One tiny difference:** signing out and back in clears a half-typed "save route" name.

### Verified
- **Tests:** backend 260 passed and 1 skipped (the Postgres test, which runs in CI). PDF
  tests pass with `MYEASYVFR_REQUIRE_PDF=1`.
- **Frontend:** `tsc` and the static `next build` pass.

---

## [0.14.0] — 2026-11-27 — Faster live data, refresh button, manual NOTAM confirmation, static frontend

Wave 1 of the optimization plan agreed with the owner (`docs/HANDOFF.md` §3.2). Built by
three parallel agents, then reviewed, merged and verified together.

### Added
- **TTL cache for live sources** (`ingest/cache.py`).
  - **Lifetimes:** METAR and TAF for 5 min, DABS for 15 min. Override with
    `VFR_CACHE_METAR_TTL_S`, `VFR_CACHE_TAF_TTL_S` and `VFR_CACHE_DABS_TTL_S`.
  - **Single-flight:** concurrent requests share one fetch.
  - **No caching of failures:** empty or unavailable results are never cached.
  - **Freshness:** Weather and DABS source lines say "fetched 08:15Z (live)" or "(cached,
    4 min old)".
- **"Refresh live data" button** in the app. `?refresh=true` on `/briefing`,
  `/briefing.html`, `/briefing.pdf` and the demo routes bypasses the cache for that
  request.
- **Manual NOTAM confirmation.** Until official NOTAMs are wired (P4), the NOTAM card
  offers "I checked the NOTAMs on SkyBriefing" plus a link (EN/FR/IT).
  - **Request field:** `FlightRequest.notam_confirmed_at`, in UTC.
  - **Confirmed:** the section turns INFO ("checked manually by the pilot", with the
    time), so NOTAM no longer makes the verdict INCOMPLETE. The section stays
    `available=false`, because the tool still didn't retrieve them.
  - **Validity:** 6 h. An older confirmation is ignored with an "expired, check again"
    note, and a future timestamp is ignored.
  - **Data wins:** real NOTAM data from a provider makes the confirmation irrelevant.
  - **Clearing:** the app clears the tick on a route change or reset, and after 6 h.
    The confirmation is carried into the print HTML and PDF.

### Changed
- **Parallel fetching:** METAR, TAF, DABS and NOTAM are fetched concurrently
  (`asyncio.gather`). A provider that raises only affects its own section.
- **Static frontend:** `output: "export"`, so the production build is plain files in
  `frontend/out/`.
  - **Web image:** now `nginx-unprivileged:alpine-slim`, about **31 MB instead of 439
    MB**.
  - **nginx config:** `/login` works without a redirect, and unknown paths get a real 404.
    Hashed assets are cached immutably and HTML is no-cache.
  - **Hosting:** the frontend can now go on any static host, e.g. Cloudflare Pages.

### Decided against
- **API image slimming:** tried and skipped. Of the 539 MB, the Ubuntu base is 88 MB,
  Pango and the fonts 83 MB, and the Python environment 235 MB. These are real
  dependencies with no build leftovers, and realistic savings of 20–40 MB weren't worth
  the risk.
- **Faster PDF:** declined by the owner (~3 s is acceptable).

### Verified
- **Tests:** backend 166 passed, plus the Postgres test in CI. New: `test_cache.py` and
  `test_assemble_sources.py` (concurrency, isolated failures, the confirmation's 6 h,
  expiry and future rules). `tsc` and the static `next build` are clean.
- **Integrated browser run** (static build + API):
  - Ticking the NOTAM box sends the confirmation, the section reads "checked manually
    by the pilot", and NOTAM leaves "Not checked".
  - "Refresh live data" sends `refresh=true` and keeps the confirmation.
  - The console has no errors.
- **Docker stack** (deploy agent): healthy. The CI smoke steps pass by hand, and
  `/login` and the 404 page are served correctly.

---

## [0.13.0] — 2026-11-27 — "INCOMPLETE" verdict for missing sources

### Changed
- **New verdict `INCOMPLETE` ("not checked")** for a decision-relevant source that
  couldn't be retrieved (Weather, DABS, NOTAM) and for route parts outside Swiss
  DABS coverage.
  - **Before:** these were flagged CAUTION (0.9.5). Because NOTAM is still a stub
    (P4), every briefing read CAUTION, which teaches pilots to ignore CAUTION.
  - **Ranking:** INFO < OK < **INCOMPLETE** < CAUTION < NO-GO. A briefing with
    gaps can never read GO, and a real finding (e.g. an active DABS area near the
    track, a minima breach, an AFM-table lookup out of range) always wins.
  - **Effect today:** a briefing with no real finding now reads INCOMPLETE, with
    "Not checked: NOTAM — verify manually before flight".
- **PDF:**
  - an indigo INCOMPLETE badge, chips and section stripes, plus a "Not checked:
    …" line beside the verdict chips;
  - the row-level flag word is left out of INCOMPLETE rows. Those rows already say
    "not retrieved" or "⚠ out of coverage", and the wide word cost the one-page
    fit.
- **App:**
  - **Display:** `INCOMPLETE` in the flag type, colours for both themes, an
    indigo verdict badge and sidebar dots, and a translated notice on the
    briefing ("Not checked / Non vérifié / Non verificato: …").
  - **Sidebar:** step severity updated to the new ranking.

### Decisions
- **This deliberately extends the spec's four flags (§5)** with a fifth. The
  owner chose it on 2026-11-27, following the recommendation in
  `docs/HANDOFF.md` §3.2. The verdict stays a transparent rules engine: the
  reason is on each section and in the header. Reverting means setting
  `UNAVAILABLE_SOURCE_FLAG` back to CAUTION; the extra flag can stay unused.

### Tests
- **Updated:** the unavailable-source and out-of-coverage tests now expect
  INCOMPLETE. The coverage tests use an available DABS source, so the flag
  reflects the coverage gap alone.
- **New tests:**
  - a real finding outranks INCOMPLETE (NOTAM missing + a near-track DABS area →
    CAUTION);
  - the flag severity order;
  - the PDF header names what wasn't checked.
- **Totals:** 150 passing locally, plus the Postgres migration test in CI.

---

## [0.12.0] — 2026-11-26 — Nav log as a real column table

### Changed
- **Navigation log is now a column table**, per spec §6.3.
  - **Columns:** Leg · TC · WCA · TH · MH · GS · Dist · ETE · Fuel, with a unit
    row (°T, °, °M, kt, nm, min, USG) and a totals line.
  - **Before:** each leg was a sentence-like row split over two lines.
  - **Formatting:** headings use three digits, as flown (096, not 96), and the
    figures are right-aligned with tabular digits.
- **New `SectionTable` on `BriefingSection`** (`columns`, `units`, `rows`,
  `footer`, validated so every row has as many cells as there are columns).
  - **Who renders it:** the PDF template and the frontend draw the table when a
    section has one. `items` still carry the same content for clients that don't
    render tables.
  - **PDF:** the section heading and column headers repeat if a long nav log
    continues into the next column.
  - **Frontend:** all nine columns fit on a phone (390 px) without sideways
    scrolling. Leg names wrap and figures never do.

### Verified
- **PDF:** the demo is still one page at full type size; the heavy 12-leg route
  is still one page.
- **Browser** (production build, iPad 1024 px and phone 390 px): the table
  renders, the page has no horizontal overflow, and there are no console errors.

### Tests
- **Nav table:** column set, one row per leg, three-digit headings,
  TH = TC + WCA, MH = TH + variation, and totals equal to the sum of the legs.
- **Validation:** ragged rows are rejected.
- **PDF test:** the heavy-route PDF contains the table and all legs.

---

## [0.11.0] — 2026-11-26 — Performance section, no-METAR rows, club procedures at both ends, arm64 CI

### Added
- **Performance section** (it was a "not computed" placeholder before). New pure
  engine `engine/performance.py`.
  - **Density altitude** for each route aerodrome with a METAR. It uses the
    station's own elevation (aviationweather.gov `elev`, now decoded into
    `MetarDecoded.elevation_ft`), QNH and temperature in the ICAO standard
    atmosphere (dry air).
    - **Row content:** each row shows pressure altitude, OAT, ISA deviation and
      elevation.
    - **No METAR:** aerodromes without one say "not computed" and why.
  - **Take-off / landing distance (50 ft)** from AFM charts digitised into the
    aircraft profile. New optional `Aircraft.performance` with `PerformanceTable`:
    a pressure-altitude × OAT grid at a stated weight, validated for shape and
    ascending axes.
    - **Lookup:** bilinear interpolation, **never extrapolated**. Outside the
      table the row says "outside AFM table — compute manually" with **CAUTION**.
    - **Caveat on every figure:** no wind, slope or surface corrections are
      applied.
    - **HB-OJI:** it has no tables yet, so its rows say "no AFM table in profile"
      instead of estimating. `HBOJI.yaml` has a commented, empty template to fill
      from the AFM (spec §11).
- **arm64 in CI:** the Docker job now runs on both `ubuntu-24.04` (amd64) and
  `ubuntu-24.04-arm` (arm64). It builds both images and smoke-tests the stack on
  each, ahead of an Arm host such as Oracle Cloud Ampere.

### Changed
- **Aerodromes without a METAR no longer vanish from the Weather section.**
  - Before, a route aerodrome that issued no METAR (e.g. LSGL) produced no row
    at all if any other station reported.
  - Now it gets an explicit INFO row: "LSGL (dep) METAR: none issued — use the
    nearest reporting station, ATIS/AFIS or webcams".
  - Rows follow route order (dep, dest, altn). This is not a verdict: many Swiss
    aerodromes never issue METARs.
- **Club procedures at both ends of the flight.**
  - `config/club/{ICAO}.yaml` is looked up for the departure *and* the
    destination, so a flight back into Lausanne gets Lausanne's procedures too.
  - Departure and special procedures show for the departure aerodrome, arrival
    and special ones for the destination (all of them on a local flight). The
    rows are labelled with the aerodrome, e.g. "Club procedures (LSGL)".
- The one-page PDF test now asserts full-size type for a typical briefing. The
  demo fits at full size after dropping the clickable links, which matter least
  on paper.

### Tests
- New `tests/test_performance.py`:
  - ISA identities (PA = elevation at 1013.25 hPa, ~27 ft/hPa, DA = PA at ISA
    temperature, ~120 ft/°C rule of thumb);
  - exact and bilinear table lookups, no extrapolation, rejection of malformed
    grids.
- New assembler tests: no-METAR rows and their order; club procedures when
  arriving or with no club config; density altitude and "no AFM table"; a
  synthetic-table distance; outside-table CAUTION.
- Suite: **146 passing** (+1 Postgres test when configured). Engine coverage
  98%.

---

## [0.10.0] — 2026-11-26 — Continuous integration (GitHub Actions)

### Added
- **`.github/workflows/ci.yml`**: runs on every push, on demand (`workflow_dispatch`),
  and weekly (Monday 05:17 UTC on the default branch, so new advisories surface
  without a push).
  - **Backend tests:** the full pytest suite on Ubuntu 24.04, with the
    WeasyPrint libraries and fonts installed. A Postgres 16 service container
    runs the migration tests on a real database.
    - **No silent skips:** `MYEASYVFR_REQUIRE_PDF=1` makes a missing PDF library
      a failure instead of a skip.
    - **Coverage gate:** the run fails if `app/engine` coverage drops below
      **95%** (currently 98%). This enforces the spec's "the deterministic engine
      MUST have high coverage".
  - **Frontend build:** `npm ci`, `tsc --noEmit`, `next build`.
  - **Dependency audit:** `npm audit --audit-level=high` and `pip-audit` on the
    locked Python dependencies.
  - **Docker:** after both test jobs pass, builds both images with
    `docker compose up --build --wait` and smoke-tests the running stack:
    - API health, frontend `/` and `/login`;
    - register → login → `/auth/me`;
    - a PDF briefing rendered inside the container;
    - an API restart, to show migrations are idempotent and data survives.

    The sample PDF is uploaded as a build artifact (7 days), and container logs
    are dumped on failure.
  - Read-only token permissions; superseded runs on the same branch are cancelled.

### Verified
- **Linted:** `actionlint` is clean.
- **Run locally:** the backend job's exact test command (131 passed, 0 skipped,
  coverage 97.98%) and both audit commands (0 vulnerabilities).
- **Run on GitHub:** all four jobs green, about 3.5 minutes per run.
  - **Backend:** 131 passed, 0 skipped, engine coverage 97.98%.
  - **Docker:** images built and smoke test passed (about 2 minutes); sample
    PDF uploaded.
  - **No warnings:** after moving `setup-uv` to v7 (v6 targets the deprecated
    Node 20 runtime).

---

## [0.9.9] — 2026-11-26 — Deployment basics: Docker images, compose, Alembic migrations

`docs/HANDOFF.md` §5 step 5. Spec §3: "Postgres + SQLAlchemy/SQLModel; Alembic
migrations", "Dockerfile for deploy".

### Added
- **Alembic migrations** (`backend/alembic.ini`, `backend/migrations/`).
  - Baseline revision `0001` is the schema exactly as `create_all` built it up to
    0.9.8. It uses plain SQLAlchemy types, so it doesn't depend on SQLModel
    internals.
  - `migrations/env.py` reads `DATABASE_URL` (the same setting as the app) and
    uses batch mode on SQLite.
- **`python -m app.db.migrate`** (`app/db/migrate.py`): one entry point for
  containers and local dev. It **adopts** pre-migration databases (tables but no
  `alembic_version`) by stamping the baseline, then upgrades. This was checked
  on a real 0.9.8 dev database: stamped, both users kept.
- **Schema handling at startup.**
  - Development: the API runs migrations on startup, so a fresh checkout needs
    no extra step.
  - Production: the API never changes the schema. The container entrypoint
    migrates once (several workers would race).
  - `create_all` is gone.
- **`app/db/urls.py`**: one `DATABASE_URL` setting, with the right driver for each
  consumer. The app uses asyncpg/aiosqlite and migrations use psycopg2/sqlite3.
  Plain `postgres://` URLs from hosting providers are accepted.
- **`backend/Dockerfile`**.
  - **Base:** Ubuntu 24.04 LTS, which ships Python 3.12, the Pango/HarfBuzz
    versions WeasyPrint needs, and the Inter and DejaVu fonts.
  - **Dependencies:** installed by `uv sync --frozen` from the lockfile. uv comes
    from Astral's Docker Hub image.
  - **Runtime:** non-root user (uid 10001), `APP_ENV=production` by default, and
    SQLite on the `/data` volume unless `DATABASE_URL` is set.
  - **Health and startup:** HEALTHCHECK on `/healthz`. `docker-entrypoint.sh`
    validates the configuration first (a missing or short `JWT_SECRET` stops it
    before the DB is touched), migrates, then `exec`s uvicorn.
- **`frontend/Dockerfile`**: Next.js standalone server, non-root, with a
  HEALTHCHECK. `NEXT_PUBLIC_API_BASE` is a build argument. `next.config.mjs` only
  switches to `output: "standalone"` when `NEXT_OUTPUT=standalone` (set in the
  image), so local `npm run dev` / `npm start` are unchanged.
- **`docker-compose.yml`** + root **`.env.example`**: Postgres 16, the API and
  the web app, with health-gated startup order. Compose refuses to start without
  `JWT_SECRET` and `POSTGRES_PASSWORD`.
- `.dockerignore` for both images (no tests, venvs, local DBs or `.env` files
  in the images).

### Why Ubuntu rather than python:slim (Debian)
Debian's mirrors were unreachable from the build sandbox, and an untested
Dockerfile wasn't worth shipping. Ubuntu 24.04 is a standard LTS production base
and let both images be built and tested end to end. The only sandbox-specific
change during testing was a base image with the network proxy's CA trusted; the
committed Dockerfiles are what was built, apart from that `FROM` line.

### Verified (built and run with Docker 29 in the sandbox)
- **Images:** the API (539 MB) and web (439 MB) images build.
- **Unconfigured API container:** exits with the `JWT_SECRET` ConfigError.
- **Standalone API container:** migrates, runs as uid 10001 and reports
  `healthy`. Registration works, and `POST /briefing.pdf` renders a 1-page PDF
  with Inter and DejaVu fonts embedded.
- **`docker compose up`:** all three services healthy, and the baseline
  migration runs on Postgres.
  - **Browser:** through the containerized frontend, the briefing generates via
    the API (CAUTION), logging in through `/login` loads saved routes, and the
    console has no errors.
  - **Restart:** after an API restart, no migration re-runs and the user can
    still log in.

### Tests
- New `tests/test_migrations.py`.
  - **Drift guard:** after `upgrade head` the live schema must equal the models,
    so a model change without a migration fails.
  - **Also covered:** downgrade to base, idempotent upgrade, adoption with data
    intact, a single linear head, and URL driver mapping.
  - **On Postgres** when `MYEASYVFR_TEST_POSTGRES_URL` is set (run against
    PostgreSQL 16: passing).
- Suite: **130 passing**, 1 skipped without a Postgres URL.

---

## [0.9.8] — 2026-11-26 — One-page A4 PDF briefing

`docs/HANDOFF.md` §3.7. Before this change the demo briefing printed on **3 pages**
(4 for a long route): one full-width column of sections at roomy sizes, against
the spec's "single-page briefing sheet" (§1, §3).

### Changed
- **New sheet layout** (`render/templates/briefing.html.j2`): two balanced columns
  in protocol order; a colour stripe per section (OK / CAUTION / NOGO / INFO); a
  header with route, verdict badge and a **verdict-driver strip** naming every
  non-INFO section (e.g. `DABS · CAUTION`), so the "why" of the verdict reads at
  a glance; notes flow inline after their value instead of taking their own line.
  INFO row flags are no longer printed (they glued onto thresholds as "infoINFO").
- **Fit-to-page loop** (`render/pdf.py`, `FIT_LEVELS`). The PDF tries
  progressively denser layouts and keeps the first that fits one A4 page. In
  order: full size with clickable resource links → links dropped → type −8% →
  long sections may continue into the next column, with the heading repeated
  via `<thead>` → type −16% → type −25% (6pt body). There is a **5pt floor** on
  every type size. One layout pass costs ~1 s, so the full layout is tried first
  (the common case) and the denser levels are binary-searched.
- **Content is never dropped or truncated to force one page.** If even the
  densest level overflows, every row is kept and the sheet runs onto a second
  page.
- **Disclaimer and page counter moved into the PDF's page margin** (`page 1 / 1`),
  so they appear on every page and cost no body space. The HTML view keeps the
  in-page footer, since not every browser prints page-margin boxes.
- **HTML view** (`/briefing.html`): drawn as an A4 sheet on screen, one column
  on phones. Chromium's own print of it is also one page for the demo.

### Verified
- Demo briefing: 1 page at full size with links (one layout pass, ~1.5 s).
- Heavy briefing: the real 12-leg LSGL→LIRI ForeFlight route, weather at 3
  stations with TAFs, 10 active DABS areas all near the track. 1 page at the
  densest level (~3 s).
- 45 DABS areas: 2 pages, with every area still present.
- `POST /briefing.pdf` through the API returns a 1-page PDF; the HTML view has
  no horizontal overflow at 1280 px or 390 px.

### Tests
- New `tests/test_render.py` (3 tests, skipped without pango/cairo): demo fits
  at full size; the heavy briefing fits one page with every section title, DABS
  area, weather row and the disclaimer present; the extreme case overflows to
  page 2 without losing a row. Suite: **121 passing**.

---

## [0.9.7] — 2026-11-26 — Repo cleanup: fail-closed config, CORS, untracked artifacts, docs

`docs/HANDOFF.md` §3.5 and §3.6.

### Changed
- **The API fails closed outside development** (new `app/settings.py`). Unless
  `APP_ENV` is `development` / `dev` / `local` / `test`, the app is treated as
  production and **refuses to start** without `JWT_SECRET` (≥32 bytes). Before
  this, an unconfigured deployment silently signed tokens with a secret
  published in this repo, so anyone could forge a login for any user. A
  too-short `JWT_SECRET` is rejected in every environment. The error message
  says exactly what to set.
- **CORS is configurable**: `CORS_ORIGINS` (comma-separated). Development keeps
  `*`, so the frontend works from an iPad on the LAN. Production allows **no**
  cross-origin requests unless origins are listed (fine when the frontend is
  served same-origin), and `*` is rejected outside development.
- **`backend/.env.example`** documents every variable. `python-dotenv` (already a
  dependency, previously unused) loads `backend/.env`, and real environment
  variables always win. Local setup: `cp backend/.env.example backend/.env`.
- Startup logs say when development mode is active, and when production has no
  CORS origins configured.
- **Frontend: no saved-routes request when logged out.** It used to call
  `GET /routes` on every page load and swallow the 401, which left an error in
  the browser console.
- Versions aligned with the changelog: backend (`pyproject.toml`, FastAPI app)
  and frontend `package.json` are now **0.9.7**.

### Removed from git (files stay on disk, now ignored)
- `backend/myeasyvfr.db`: the local SQLite dev database. It held only test
  data: 2 users at example.com and test.com, 1 profile, 1 saved route.
- `frontend/tsconfig.tsbuildinfo`: a TypeScript build cache.
- `.gitignore`: added `*.db`, `*.sqlite*`, `*.tsbuildinfo`, `.coverage`,
  `htmlcov/`, and an exception so `.env.example` is tracked while `.env*` stays
  ignored.

### Docs
- **README**: real phase status, `uv sync --extra dev`, `cp .env.example .env`,
  API on **:8001** (what the frontend actually defaults to), `NEXT_PUBLIC_API_BASE`,
  the production variables, and the PDF / demo routes.
- **CLAUDE.md**: status header updated (it was dated 2026-06-14 and said P2–P5 were
  stubbed). It points to `docs/HANDOFF.md` and restates the §11 "no safety data
  from memory" rule.

### Tests
- New `tests/test_settings.py` (7 tests): unset `APP_ENV` means production;
  production requires a secret; short secrets are rejected; dev fallback; CORS
  defaults, parsing and the `*` ban. Two subprocess tests prove `import app.main`
  **fails** in production without a secret and succeeds with one.
- New `tests/conftest.py` pins `APP_ENV=test`, so the suite doesn't depend on
  the caller's shell or `.env`.
- Suite: **118 passing**.
- Checked by hand: uvicorn refuses to start unconfigured; dev mode via `.env`
  serves with CORS `*`; production with `CORS_ORIGINS=http://localhost:3000`
  answers that origin and rejects others (preflight 400). In a headless browser
  against the production frontend build: no `/routes` call or console error
  when logged out, and saved routes load after logging in.

---

## [0.9.6] — 2026-11-26 — Dependency upgrades (security)

Clears every advisory reported by `npm audit` and `pip-audit` (`docs/HANDOFF.md` §3.4).
Both audits now report **0 known vulnerabilities**.

### Frontend
- **Next.js 15.1.6 → 15.5.29** (latest 15.x, security backports; stays on 15 to
  avoid the Next 16 migration). **React / React DOM 19.0.0 → 19.3.1.** Both still
  pinned exactly. Other packages updated within their ranges (Tailwind 4.3.5, etc.).
  This clears a critical Next advisory and high ones in postcss, sharp, nanoid
  and source-map-js.
- **`overrides: { next: { postcss: "^8.5.33" } }`** in `package.json`. Next 15.5
  pins its own postcss 8.4.31, which has build-time advisories. The override
  lifts it to the patched 8.5.x, and the build is clean with it. **Remove the
  override when moving to Next 16.**

### Backend
- **`python-jose` → `PyJWT` (2.15).** python-jose has an advisory with no fixed
  version and is barely maintained. Dropping it also removes `ecdsa`, `rsa` and
  `pyasn1`, which carried open advisories. `auth/core.py` now raises its own
  `TokenError`, so `auth/deps.py` no longer imports a JWT library, keeping auth
  swappable (spec §3). Decoding now requires the `exp` and `sub` claims.
- **`passlib` removed.** The code already called `bcrypt` directly, and passlib
  was only pulling bcrypt in. `bcrypt>=4.2` is now a direct dependency. Existing
  password hashes are unaffected.
- **WeasyPrint 69 → 70**, plus `uv lock --upgrade` of everything else (FastAPI,
  Starlette 1.10, SQLAlchemy 2.1, SQLModel 0.0.50, Pillow 13, uvicorn, …).
- **Dev fallback JWT secret lengthened** to ≥32 bytes, the HS256 minimum PyJWT
  accepts without warning. Existing *dev* tokens become invalid: log in again.
  `JWT_SECRET` must still be set outside development.
- `@app.on_event("startup")` (deprecated in FastAPI) → `lifespan` handler.
- pytest: set `asyncio_default_fixture_loop_scope` (silences a pytest-asyncio
  deprecation).

### Tests and verification
- **New `tests/test_auth.py` (8 tests).** Register, login, `/auth/me`, duplicate
  email, short password; rejects missing, garbage, wrong-secret, expired and
  unknown-user tokens. Written against python-jose *before* the swap and passed
  unchanged after it. Suite: **111 passing, no warnings**.
- Smoke tests: API startup creates the DB via `lifespan`; `POST /briefing.pdf`
  renders on WeasyPrint 70. `next build` and `tsc` are clean. In a headless
  browser against the production build: page load, `.fpl` import with the
  Leaflet route map, briefing render (CAUTION, `lb (kg)`), and logging in through
  `/login` followed by the authenticated saved-routes call all work.

---

## [0.9.5] — 2026-11-26 — Safety cleanup: remove invented club data, verdict guardrail, HB-OJI data restored

Follows the 2026-11-26 assessment (`docs/HANDOFF.md`).

### Removed
- **Invented Lausanne club data from 0.9.4.** `config/club/LSGL.yaml` held sector
  procedures, altitudes and frequencies written from memory without a source,
  against spec §11 ("do not let Claude Code invent these"). Several were clearly
  wrong: a circuit altitude of 1 100 ft QNH, below the 2 041 ft aerodrome.
  `sector_procedures` is now empty, with a commented template for the club to fill.
  The unused `frequencies` and `nearby_aerodromes` keys are gone; frequencies
  have one source of truth in `resources/ch_frequencies.yaml`.
- **Unverified URLs from 0.9.4.** `resources/ch_vfr_links.yaml` is restored to
  its pre-0.9.4 content, with the `CONFIRM:` placeholders back in place.

### Changed
- **Unavailable sources no longer pass silently (spec §9).** Before this change
  a briefing with no weather, DABS or NOTAM could still show an **OK**
  headline, because unavailable sections were flagged INFO and INFO never counts
  in `worst()`. Unavailable Weather, DABS and NOTAM sections, and their "not
  retrieved" rows, are now flagged **CAUTION** (`UNAVAILABLE_SOURCE_FLAG` in
  `assemble/briefing.py`). The verdict stays explainable: the reason is on the
  section and the row. **Consequence:** NOTAM is a stub until P4, so every
  briefing tops out at CAUTION until official NOTAM access is wired.
- **Route briefing (P5)**: when a club config exists but has no procedures, the
  briefing shows a "Club procedures: not on file — brief from the current VAC"
  row. Checklist entries with real URLs become resource links. `CONFIRM:` entries
  show "link not yet configured" instead of the old "→ see note" filler.
- **`CONFIRM:` placeholder URLs are never rendered as links** (`_links()` skips
  them). They used to reach the UI and PDF as broken `href`s.
- An available but empty NOTAM result now reads "none returned" instead of
  "not retrieved".

### Fixed
- **HB-OJI W&B data from 0.8.2 restored.** The 0.8.2 YAML edit was never
  committed: the repo still had the generic placeholders (1450 lb / 87.0 in,
  4-vertex envelope). Re-applied from the 0.8.2 changelog record: empty weight
  1445.5 lb, empty arm 85.9 in, stations 80.5 / 118.1 / 142.8 in, and a 5-vertex
  envelope (forward 83.0 in up to 1950 lb, then 87.0 in at 2325 lb; aft 93.0 in).
  The envelope's light-weight bound (1600 lb) is still a placeholder, because
  0.8.2 did not record it. Ramp weight, zero-fuel weight and taxi fuel are kept
  as YAML comments, because the engine doesn't model them yet and they would be
  silently ignored as fields. Profile stays `verified: false`.

### Tests
- New: unavailable sources cap the verdict at CAUTION; a single missing source
  (NOTAM) still caps it; everything available and good reads OK; "not on file"
  club row; no `CONFIRM:` URL is ever rendered as a link; HB-OJI values pinned
  to the 0.8.2 record.
- Updated: three tests that assumed unavailable means INFO now use an available
  (empty) DABS source or expect CAUTION.
- Suite: **103 passing**.

---

## [0.9.4] — 2026-06-26 — P5: Club procedures + kg display in W&B report

> **Corrected in 0.9.5.** The club procedures, frequencies and "real URLs" listed
> below were written without a source (against spec §11) and have been removed.
> The "Known / pending" note about the HTML report showing only lb was wrong:
> the report renders the assembler's `lb (kg)` strings. Kept as written, for the
> record.

### Added

- **`config/club/LSGL.yaml` — Aéroclub de Lausanne club config (spec P5).**
  Encodes Lausanne (La Blécherette) sector procedures (standard departures, Lake
  Geneva arrival, Payerne CTR transit, CTR altitude limits), key radio frequencies
  (TWR 119.700, Genève Info 126.725), nearby aerodromes, and a per-flight
  checklist (club website, VAC link, Aerogest, avis de vol).  The file is
  config-driven and club-overridable without code changes.

- **Route briefing section now injects club procedures (spec P5).**
  `_route_briefing_section()` in `assemble/briefing.py` loads
  `config/club/{DEPARTURE_ICAO}.yaml` at assembly time.  Sector procedures render
  as labelled INFO rows (phase + description + note); checklist items and club
  admin links (Aerogest, avis de vol) surface only when the URL is confirmed (no
  `CONFIRM:` prefix).  Degrades gracefully if no club config exists for the
  departure aerodrome.

- **W&B report now shows kg alongside lb** (resolves the "units toggle pending"
  item from 0.3.0).  All per-station weight rows and the TOTAL row now display
  `NNN lb (NNN.N kg)` so the briefing is readable in both unit systems without
  requiring a backend flag or a separate units API.  The engine remains canonical
  in lb; `lb_to_kg()` from `engine/units.py` is called at render time.

- **Real URLs replacing CONFIRM placeholders** in `resources/ch_vfr_links.yaml`:
  - GAFOR / LLSIGWX → MeteoSwiss aviation weather page + skybriefing.com
  - Swiss aerodrome webcams → roundshot.com panorama search
  - VAC / approach plates → skybriefing.com/evfr
  - Aerogest → aerogest-reservation.com (generic; club must add their instance URL
    in `config/club/LSGL.yaml`)
  - Lausanne avis de vol → lausanne.ch/aeroport

- **`config_loader.load_club_config(icao)`** — new cached loader for club configs;
  returns an empty dict if no config exists for the given aerodrome.

### Tests
- `test_route_briefing_includes_club_procedures` — verifies sector procedure rows
  are injected into the Route briefing section for LSGL departures.
- `test_wb_section_shows_kg_alongside_lb` — asserts TOTAL row contains both "lb"
  and "kg".
- Suite: **98 passing**.

### Known / pending
- The generated **report HTML** (Jinja2 template) still formats weights in lb
  only; the assembler now emits `lb (kg)` strings so the template change is a
  cosmetic one, deferred to the next iteration.
- Lausanne TWR frequency (119.700 MHz) is seeded in `config/club/LSGL.yaml`;
  confirm against the current VAC before relying on it.
- `CONFIRM:` items in the club YAML (Aerogest club URL, avis de vol page) must be
  filled by the club before those links surface in the briefing.

---

## [0.9.3] — 2026-06-20 — Fuel-range NOGO + DABS proximity-to-track

Two safety-rules-engine additions, both leaning on the per-leg coordinates
threaded through in 0.9.2.

### Added

- **Fuel-range NOGO + fuel-stop hint.** When required block fuel exceeds the
  aircraft's usable fuel, the Fuel section now surfaces an explainable
  `⛽ Range exceeded` NOGO row showing value
  (`Block 48.2 USG > usable 36.0 USG (+12.2 over limit)`), threshold
  (`≤ 36.0 USG`), and a note to plan a fuel stop. `_intermediate_icao_candidates`
  / `_fuel_stop_hint` list mid-route 4-letter ICAO-looking waypoints (e.g.
  `LIMW`) as "possible en-route stop(s) — verify availability/fuel."
  (`engine/fuel.py` already returned NOGO on block > usable; the assembler now
  renders the explainable row.)

- **DABS proximity-to-track flag (brief P3).** Active DABS areas whose centre
  lies within `TRACK_PROXIMITY_NM` (5 nm, named constant) of the planned track
  are escalated to **CAUTION** via the existing `worst()` helper, with the
  computed distance shown in the row note
  (`centre 3.2 nm from track (<= 5 nm) — verify on DABS chart`). New geo helpers
  in `ingest/dabs.py`: spherical cross-track/along-track `_point_to_segment_nm`
  and `min_dist_to_track` over the leg polyline. DABS centre coordinates
  (`clat/clon`) were already parsed, so proximity activates automatically.

### Notes

- Both features reuse the optional `Leg` coordinates added in 0.9.2 (populated on
  EFB import). Manual routes with no leg coords skip track proximity gracefully
  and fall back to point-to-aerodrome distance; never error.
- Fuel-stop detection is honest by design: it cannot confirm an airport has
  avgas, is open, or has capacity, and coordinate-only turn points (no ICAO)
  surface nothing rather than guessing.
- Cross-track uses the standard spherical great-circle formula (accuracy well
  under 0.1 nm at Swiss VFR distances). Backend suite: 96 passing.

---

## [0.9.2] — 2026-06-19 — FPL import: tail-number auto-select + foreign-airspace coverage flag

Two improvements driven by analysing a real ForeFlight export
(`fpls/ForeFlightNew.fpl`, an LSGL→LIRI flight that crosses CH into Italy).

### Added

- **Tail-number auto-select on `.fpl` import.** The Garmin/ForeFlight
  FlightPlan parser now reads `<aircraft-tailnumber>` and threads it through as
  `ImportedRoute.tail_number`; `POST /route/import` returns `tail_number`. The
  frontend normalises the registration (strip dashes/whitespace, uppercase, so
  `HBOJI` ↔ `HB-OJI`) and auto-selects the matching aircraft profile on import.
  No match leaves the current selection unchanged (no error).

- **Foreign-airspace coverage flag (honest "verify manually" state).** DABS is a
  Switzerland-only source, so a route leaving Swiss airspace previously read a
  misleading OK. The assembler's `_foreign_idents(route)` now flags any part of
  the route outside Swiss coverage and escalates the DABS section to **CAUTION**
  (via the existing `worst()` helper — never downgrades an existing CAUTION/NOGO),
  adding a `⚠ Out of DABS coverage` row that lists the offending idents with a
  "verify foreign airspace/NOTAM manually" note.
  - Detection combines two checks: named aerodromes by ICAO prefix (not starting
    `LS`), **and** a Swiss bounding-box test (lat 45.8–47.9, lon 5.9–10.6) on
    every leg endpoint — so coordinate-only turn points that cross the border are
    caught too, not just named airports.

- **Leg coordinates carried through import.** `Leg` gained optional
  `from_lat/from_lon/to_lat/to_lon` (None for manually-typed legs); the importer
  populates them from the paired waypoints. These feed the bounding-box coverage
  check and flow out via `/route/import` automatically.

### Notes

- All model changes are additive/optional; manual (non-import) flows are
  unchanged. No DB migration (these shapes aren't persisted).
- The Swiss bounding box is a coarse rectangle (includes slivers of neighbouring
  countries near the border). It is a *coverage hint* producing a CAUTION to
  verify manually — never a NOGO — so border-region imprecision is acceptable. A
  true CH border polygon would be overkill for this purpose.
- End-to-end verified against `fpls/ForeFlightNew.fpl`: tail number `HBOJI`
  extracted, and coverage flags both Italian airports (LIRI, LIMW, LIMJ, LIRF,
  MMNW4) and cross-border turn points (TP3/TP4/TP5). Backend suite: 85 passing.

---

## [0.9.1] — 2026-06-19 — Additional minima profiles (CH/EASA legal, PPL standard)

### Added

- **`config/minima/ch_vfr_legal.yaml`** — Community minima profile encoding the
  SERA/EASA regulatory VFR minimums for Class E and Class G airspace (above
  1000 ft AGL / 3000 ft AMSL) below FL100 as applied in Switzerland. References
  SERA.5001 and AIP Switzerland ENR 1.2. Uses the 5 km / 1000 ft ceiling floor
  that applies to enroute VFR. Intended as a reference floor, not a personal
  minima — the profile header warns accordingly. Crosswind limit is the
  PA-28-161 Cadet demonstrated value (17 kt, AFM).

- **`config/minima/ppl_standard.yaml`** — Community minima profile for a
  licensed, current PPL(A): 8 km vis / 1200 ft ceiling / 25 kt wind / 15 kt
  crosswind. A practical middle ground between the `student` profile and the bare
  legal floor. Header reminds pilots to adjust thresholds with their instructor
  based on actual experience and currency.

### Notes

- No backend or engine code changes. The config loader already globs
  `config/minima/*.yaml`, so new profiles are picked up automatically and
  appear via `GET /profiles/minima`.
- Three community profiles are now available: `student` (strictest, default),
  `ppl_standard` (licensed/current PPL), `ch_vfr_legal` (regulatory floor only).
- A fourth profile for **Class G below 1000 ft AGL** (1500 m vis, clear of cloud)
  is a sensible future addition for circuit/local-area flights.

---

## [0.9.0] — 2026-06-19 — Multilingual support (EN / FR / IT)

Full i18n layer for the React frontend. Language is persisted to `localStorage`
and switched instantly without a page reload. ~80 UI strings extracted; backend
briefing content (section titles, item labels, disclaimer) remains in English
and is out of scope for this milestone.

### Added

- **`frontend/messages/en.json`** — English baseline (~80 keys).
- **`frontend/messages/fr.json`** — French translation; aviation terms (ICAO
  station IDs, METAR codes, MTOW, TAS, etc.) kept in their international form.
- **`frontend/messages/it.json`** — Italian translation; same convention.
- **`frontend/lib/i18n.tsx`** — `LocaleProvider` + `useT()` React context hook.
  Zero external dependencies. Falls back to English for any missing key. Locale
  stored in `localStorage` under `myeasyvfr_locale`.
- **`frontend/components/LanguageSwitcher.tsx`** — EN / FR / IT toggle in the
  header, styled to match the existing unit (lb/kg) switcher.

### Changed

- **`frontend/app/page.tsx`** — wrapped in `LocaleProvider`; all hardcoded UI
  strings (nav labels, buttons, status messages, sidebar copy) replaced with
  `t()` calls. `STEP_DEFS` now carries `labelKey`/`hintKey` instead of inline
  strings so sidebar labels and step headers translate together.
- **`frontend/components/BriefingView.tsx`** — "Generated …" timestamp, demo
  data warning, and "source unavailable" note translated.
- **`frontend/components/editors/FlightEditor.tsx`** — all card titles, field
  labels, column headers, and button text translated.
- **`frontend/components/editors/LoadFuelEditor.tsx`** — load/fuel-plan labels
  and hints translated; `max {n} {unit}` uses interpolation.
- **`frontend/components/editors/AircraftEditor.tsx`** — profile picker, all
  identity/figures fields, stations table headers, CG envelope section
  translated.
- **`frontend/components/editors/MinimaEditor.tsx`** — threshold field labels
  and hints moved to `labelKey`/`hintKey` references; all card copy translated.

### Decisions

- The login page (`/login`) is left in English. It is a utility page not part
  of the main briefing flow and is not wrapped in `LocaleProvider`.
- Backend-generated strings (section titles, item labels, the disclaimer) are
  out of scope. Translating them would require changes to the Python engine and
  template layer (P-later).
- No URL-based locale routing (no `/fr/…` segments). Locale lives in
  `localStorage` only — appropriate for a single-page tool used on a fixed
  device.

---

## [0.8.2] — 2026-06-19 — HB-OJI real W&B data

Replaced all placeholder weight-and-balance values in the HB-OJI community
profile with confirmed figures from the ForeFlight "Normal" W&B profile
(Aéroclub de Lausanne). No engine or logic changes.

### Changed

- **`config/aircraft/HBOJI.yaml`** — all mass/fuel/station/envelope figures are
  now real values, not PA-28-161 generic references:
  - `empty_weight_lb`: 1445.5 lb (was 1450.0 placeholder)
  - `empty_arm_in`: 85.9 in (was 87.0 placeholder)
  - `mtow_lb`: 2325 lb (confirmed; was already correct)
  - Added `max_ramp_weight_lb: 2332` and `max_zero_fuel_weight_lb: 2037`
  - `fuel_arm_in`: 95.0 in (confirmed); `usable_fuel_usg`: 48 (confirmed)
  - `taxi_fuel_usg`: 1.17 USG (start/taxi/takeoff allowance from ForeFlight)
  - **Stations**: front seats 80.5 in (confirmed); **rear seats confirmed present
    at 118.1 in** (HB-OJI is 4-seat despite Cadet trainer spec — verified by
    user); baggage/cargo station 1 at 142.8 in (confirmed)
  - **CG envelope**: replaced 4-vertex placeholder with the 5-vertex shape
    derived from ForeFlight forward/aft limits:
    - Forward: 83.0 in @ ≤1950 lb, ramping to 87.0 in @ 2325 lb
    - Aft: flat at 93.0 in across full weight range

### Still pending before `verified: true`

- Baggage `max_weight_lb` (200 lb placeholder — confirm from AFM)
- Reserve policy (assumed 30 min VFR day / 4.5 USG @ 9 gph — confirm club SOP)
- Taxi fuel modelling: confirm whether club fuel plan carries a separate taxi row
- Final human check of all values against the current AFM + weighing report

### Notes

- Profile remains `verified: false`; the demo-data banner and flight-use block
  stay active until the above items are resolved.
- Source field updated to record the ForeFlight data origin and date.

---

## [0.8.1] — 2026-06-19 — Free-data link-outs + live DABS wiring

Pass over the free data the briefing can surface (no permissions, no paid
access), tightening the per-step resource links (spec section 5c) and confirming
the live DABS provider path. No engine or verdict changes.

### Added

- **Windy wired as a real weather source** in `backend/app/resources/ch_vfr_links.yaml`
  (the active file; the root `resources/` copy is unused — `config_loader`
  reads `app/resources/`). Deep-links for wind/surface, **wind/temp aloft**
  (850 hPa ≈ FL050), and clouds/radar, plus the webcams map.
- **Route-aware chart/webcam links.** Windy URLs carry `{lat}`/`{lon}`
  placeholders; the assembler (`assemble/briefing.py`) computes a map `centre`
  from the **departure aerodrome** coordinates (`CH_AERODROMES`), falling back
  to central Switzerland `(46.8, 8.2)` for unknown aerodromes, and `_links()`
  substitutes them per-flight. A flight out of Sion centres on Sion, Bern on
  Bern, etc. (demo LSGL flight resolves to `46.545,6.617`).
- **Real aerodrome webcams**: the two verified Lausanne LSGL cams (north/south)
  and the pannable Windy webcams map, replacing the generic placeholders.
- **MeteoSwiss aviation page** as the real GAFOR/LLSIGWX entry point.

### Changed

- **DABS bulletin is now date-aware.** `main.py` already defaulted the real
  `SkyBriefingDabsProvider` in the `/briefing` route (the `StubDabsProvider`
  remains only the assembler's offline/test fallback). Added
  `_dabs_bulletin_for(flight)`: when the ETD falls on tomorrow's local date the
  **tomorrow** bulletin is fetched (briefings are often built the evening
  before), else **today** — with the provider's graceful "verify manually"
  fallback intact.

### Notes / still placeholders (deliberate `CONFIRM:`)

- Login- or club-specific links stay as honest `CONFIRM:` placeholders:
  skybriefing GAFOR/LLSIGWX chart bundle, VAC/approach plates, Aerogest, the
  Lausanne avis de vol, and a generic webcam directory. One invented webcam URL
  (`foeflv.ch`) was dropped after it failed to resolve — no dead links shipped.
- **NOTAM remains correctly stubbed** (`StubSkyBriefingProvider`) pending
  SkyBriefing developer access (P4); it is the only real gap on the free tier.
- All 78 backend tests pass; `ch_vfr_links.yaml` parses cleanly into
  `ResourceLink`s.

---

## [0.8.0] — 2026-06-19 — P3: DABS (airspace restrictions)

### Added

- **Real DABS ingestion** (`backend/app/ingest/dabs.py`), replacing the P3 stub.
  Fetches the public Daily Airspace Bulletin Switzerland PDF and parses its
  tabular restrictions (firings, D-/R-areas, drone/laser warnings, tempo
  R-areas) with pdfplumber. No login, no vision — text parse only, per the
  non-goals.
  - **Public endpoint discovered:** `https://www.skybriefing.com/delegate/dabs?today`
    (and `?tomorrow`), which 302-redirects to `/o/dabs` and returns
    `application/pdf`. No credentials required.
  - **`parse_dabs_pdf(bytes) -> list[DabsArea]`** is a pure function: drops page
    header/footer boilerplate, groups wrapped lines into one record per
    identifier (`W…/…`, `LS-R/D/P/T…`, or a NOTAM number), and extracts validity
    (UTC), lower/upper limits, centre point and covering radius via regex. The
    remainder is kept as `remarks`. Centre point + radius are optional (some
    activations carry none).
  - **`SkyBriefingDabsProvider`** wraps the parser behind the existing
    `DabsProvider` interface. pdfplumber runs in a worker thread
    (`asyncio.to_thread`) to keep the event loop free. On any network/HTTP/parse
    failure it returns `available=False` so the briefing degrades to a clear
    "verify DABS manually" state (spec section 9) — never a fake clear-airspace
    result. `StubDabsProvider` is retained as the offline assembler default.
  - **DMS → decimal** (`463259N`/`0063411E` → signed degrees) and a haversine
    helper for proximity in nautical miles.

- **Route-proximity flags** (spec section 7.2 MVP). `DabsResult.hits_near_route`
  flags any active area whose centre is within (its radius + threshold, default
  10 NM) of a reference point. The assembler resolves the flight's
  dep/dest/alternate aerodromes to coordinates via a compact built-in Swiss ICAO
  table (`CH_AERODROMES`) and raises the DABS section to **CAUTION** when an
  active area is near the route (each near-area row is marked "⚠ … NEAR ROUTE");
  areas elsewhere are listed for awareness as **INFO** without driving the
  verdict. Full track geometry remains a later refinement.

- **DB-injected provider.** `POST /briefing` (and the HTML/PDF variants) now use
  the live `SkyBriefingDabsProvider`; the assembler default stays the offline
  stub so the test suite never touches the network.

### Tests

- **`tests/test_dabs.py`** runs against a committed real-bulletin fixture
  (`tests/fixtures/dabs_sample.pdf`): asserts the record count, structured-field
  extraction, that no page boilerplate leaks into records, DMS sign handling, a
  known haversine distance (LSGL→LSGG ≈ 30 NM), radius/threshold proximity
  filtering, and the stub's unavailable state. Full suite green.

### Notes

- `CH_AERODROMES` is a convenience reference table for proximity hints only —
  not flight data. Unknown ICAOs simply receive no proximity check (areas still
  listed). Verify any coordinate before relying on it.

## [0.7.0] — 2026-06-19 — P2: Accounts, profiles & saved routes

### Added

- **SQLite database** (zero-config; set `DATABASE_URL=postgresql+asyncpg://…` for
  Postgres). Tables: `users`, `aircraft_profiles`, `minima_profiles`,
  `saved_routes`. Created automatically on startup via `SQLModel.metadata.create_all`
  (`backend/app/db/session.py`, `backend/app/db/models.py`). Profile payloads are
  stored as JSON blobs so the engine's Pydantic models stay unchanged.

- **Authentication** (`backend/app/auth/`). Email + password via `bcrypt` (direct,
  no passlib wrapper — passlib 1.7 has a compatibility bug with newer bcrypt).
  JWT access tokens (python-jose, HS256, 7-day default expiry, configurable via
  `JWT_SECRET` and `JWT_EXPIRE_MINUTES` env vars).
  - `POST /auth/register` — creates account, returns token
  - `POST /auth/login` — returns token
  - `GET /auth/me` — returns `{id, email}` for the bearer token holder

- **Aircraft profile CRUD** (`backend/app/routers/profiles.py`):
  - `GET /profiles/aircraft` — community YAML profiles + user's private DB profiles
    (merged, auth optional)
  - `POST /profiles/aircraft` — create a private profile (auth required)
  - `PUT /profiles/aircraft/{id}` — update own profile (auth required)
  - `DELETE /profiles/aircraft/{id}` — delete own profile (auth required)
  - `POST /profiles/aircraft/{id}/fork` — clone any profile into a private copy
    (`forked_from` field set; original never mutated — spec section 5b guardrail)

- **Minima profile CRUD** (`backend/app/routers/profiles.py`):
  - `GET /profiles/minima` — community YAML + user's private profiles
  - `POST /profiles/minima` — create a private minima profile (auth required)

- **Saved routes** (`backend/app/routers/saved_routes.py`):
  - `GET /routes` — list user's saved routes (auth required)
  - `GET /routes/{id}` — load a saved route as a full `FlightRequest` (auth required)
  - `POST /routes` — save a named `FlightRequest` (auth required)
  - `PUT /routes/{id}` — update name or flight payload (auth required)
  - `DELETE /routes/{id}` — delete (auth required)

- **DB-backed profile resolution** in `POST /briefing` and HTML/PDF variants.
  `_resolve_aircraft_profile` in `main.py` tries the YAML community store first,
  then falls back to the DB (private profiles are access-controlled to the token
  owner). Unauthenticated requests can still use community profiles as before.

- **Frontend login/register page** (`frontend/app/login/page.tsx`). Email +
  password form, toggle between sign-in and register modes, error display. Token
  stored in `localStorage`. "Continue without account" link for guest use.

- **Frontend auth layer** (`frontend/lib/auth.ts`). `getStoredUser`, `storeUser`,
  `clearUser`, `getToken`, `authHeaders` utilities. All authenticated API calls
  send `Authorization: Bearer <token>`.

- **User indicator in main header** (`frontend/app/page.tsx`). Logged-in: username
  chip + "Sign out" button. Logged-out: "Sign in" link.

- **Saved routes panel in desktop sidebar** (`frontend/app/page.tsx`). Name input
  + Save button saves the current flight. List of saved routes: click to load
  (restores full `FlightRequest` + regenerates briefing), ✕ to delete (with
  confirm). "Sign in to save routes" prompt for unauthenticated users.

- **New API helpers** (`frontend/lib/api.ts`): `authRegister`, `authLogin`,
  `authMe`, `listSavedRoutes`, `getSavedRoute`, `saveRoute`, `deleteSavedRoute`,
  `forkAircraftProfile`, `getAircraftProfilesAuthed` (passes auth header so
  private profiles appear in the selector when logged in).

### Changed

- Backend now runs on **port 8001** (port 8000 occupied). Updated
  `frontend/.env.local` (`NEXT_PUBLIC_API_BASE`) and the `api.ts` default.

- `main.py` refactored: profile/minima endpoints moved to
  `routers/profiles.py`; new routers included via `app.include_router`.
  `_build` now accepts a `session` and optional `user` dependency for DB
  profile resolution.

### Dependencies added

- Backend: `sqlmodel`, `alembic`, `bcrypt` (direct), `python-jose[cryptography]`,
  `asyncpg`, `psycopg2-binary`, `aiosqlite`, `greenlet`, `python-dotenv`,
  `email-validator`
- Frontend: no new packages (auth uses `fetch` + `localStorage`)

### Decisions

- **SQLite default, Postgres via env var.** Zero-config for local dev; set
  `DATABASE_URL=postgresql+asyncpg://…` for any shared/production deployment.
  Alembic is wired as a dependency but `create_all` is used for the dev fast-path;
  run migrations properly before deploying to Postgres.
- **bcrypt directly, not passlib.** passlib 1.7.4 fails its own wrap-bug detection
  against bcrypt ≥ 4.x (ValueError on startup). Using `bcrypt` directly is simpler
  and avoids the compatibility layer entirely.
- **JSON blob storage for profiles.** Avoids a complex normalized schema for
  aircraft stations + CG envelope vertices. At club scale this is the right
  trade-off; a future migration can normalize if needed.

---

## [0.6.0] — 2026-06-19 — Radio frequencies (route parts, airspaces, clearances)

### Added
- **Radio frequency plan** (`backend/app/models/flight.py` `RadioFrequency`,
  `Route.frequencies`). The pilot lists the frequencies a flight will use, in the
  order they're needed: aerodrome ATIS/GND/TWR, enroute FIS, and the controlling
  unit for any airspace crossed with a clearance (e.g. **Bern TMA**, **Payerne
  CTR**). Each entry carries a `kind` (ATIS/GND/TWR/APP/DEP/INFO/FIS/CTR/TMA/
  EMERGENCY/OTHER), a `leg`/`where` (the route part or airspace it applies to),
  and a clearance/call-up `note`.
- **"Radio & frequencies" briefing section** (`assemble/briefing.py`, after Route
  briefing). Lists the pilot's frequencies; if none are entered, falls back to
  seeded suggestions for the route's aerodromes. The international **guard
  frequency (121.500)** is always appended. Informational only — frequencies
  never feed the GO/NO-GO verdict, and the section's provenance line always
  reminds the pilot to verify against the current VAC/AIP.
- **Club frequency reference** (`backend/app/resources/ch_frequencies.yaml`,
  loaded via `config_loader.load_frequency_reference()`). Club-overridable, same
  pattern as `ch_vfr_links.yaml`. Only the universal guard frequency is
  hard-coded; every other value is a clearly-marked `CONFIRM …` placeholder — we
  do not invent safety-relevant frequencies (spec section 11).
- **Frequency editor UI** (`frontend/components/editors/FlightEditor.tsx`). A
  "Radio frequencies" card on the Flight & route step: add/edit/remove rows
  (name, MHz, type dropdown, where, clearance note). Renders through the existing
  generic section/PDF/HTML paths.

### Notes
- Frequency values in the demo flight and reference file are deliberate,
  clearly-labelled placeholders (spec section 2) — fill from the current VAC.

---

## [0.5.0] — 2026-06-19 — EFB route import (.fpl / .gpx) + route map

### Added
- **Route import from EFB apps** (`backend/app/ingest/route_import/`). Pilots draw
  a route in ForeFlight, SkyDemon, AirNavPro or Garmin Pilot, export it, and drop
  the file into myEasyVFR. Parsers for **Garmin FlightPlan v1 XML (`.fpl`)** — the
  ForeFlight/Garmin Pilot format, UTF-16 with a BOM — and **GPX routes (`.gpx`)**.
  Structured-data parsing only; no OCR/chart vision (spec section 1). Content-based
  format detection with a filename fallback.
- **Derived nav-log geometry** (`route_import/geo.py`, `model.py`). From the
  ordered waypoint coordinates we compute per-leg **true course** (initial
  great-circle bearing), **distance** (haversine, nm), **total distance**, and
  **magnetic variation** at the route midpoint via the **World Magnetic Model**
  (`pygeomag`, bundled coefficients — no network). Mag-var is negated into the
  project's WEST-positive/EAST-negative convention so it drops straight into
  `Route.mag_var_deg`. Anonymous coordinate-only waypoints are relabelled `TP1,
  TP2…`; named fixes and ICAO idents are preserved; first/last `AIRPORT` waypoints
  become departure/destination.
- **`POST /route/import`** (`backend/app/main.py`). Multipart upload → ordered
  waypoints (for the map) + a `route_patch` ready to merge onto the flight form
  (legs, departure, destination, mag-var, cruise altitude). Returns 415 for
  unrecognised files, 422 for malformed ones. TAS, wind, aircraft and load stay
  pilot inputs — the file does not contain them.
- **Import UI + route map** (`frontend/components/editors/FlightEditor.tsx`,
  `components/RouteMap.tsx`). An "Import .fpl / .gpx" button on the Flight & route
  step patches the legs/route fields and renders a **Leaflet map** (OSM base, with
  a **toggleable OpenAIP aeronautical overlay** when `NEXT_PUBLIC_OPENAIP_KEY` is
  set — airspaces/navaids/airfields, on/off button top-right): route polyline,
  aerodrome vs turn-point markers, fit-to-route bounds. Map loads client-side only
  (`next/dynamic`, `ssr:false`). The key is documented in `.env.local`; without it
  the OSM base shows alone and the map still works.
- **`pygeomag>=1.1`** backend dependency; **`leaflet` / `react-leaflet`** frontend
  dependencies.

### Tests
- `backend/tests/test_route_import.py` — parses the real `fpls/ForeFlight.fpl`
  fixture (LSGL→LSZA, 12 waypoints → 11 legs, ~131 nm), GPX round-trip, mag-var
  sign convention, haversine/bearing unit checks, and unsupported-file rejection.

### Notes
- The EFB→file→upload flow (option 1) is the zero-native-code path. A true
  "share straight into myEasyVFR" UX via a thin iOS share-sheet wrapper is scoped
  in **`docs/ios-share-wrapper.md`** (proposed, not built — ~1 week + App Store
  review; reuses `POST /route/import` unchanged).

---

## [0.4.0] — 2026-06-19 — Inline minima overrides + global form reset

### Added
- **Editable VFR minima thresholds** (`frontend/components/editors/MinimaEditor.tsx`).
  The Weather & minima tab now shows all numeric thresholds from the selected
  profile — hard limits (visibility, ceiling, wind, crosswind, gust spread) and
  caution bands — as editable `NumberInput` fields. Each field shows an `↩`
  reset button when overridden; a "Reset to profile" banner button clears all
  overrides at once. Switching to a different minima profile also clears
  overrides. Same UX as the `AircraftEditor` override pattern.
- **`minima_override` on `FlightRequest`**
  (`backend/app/models/flight.py`). A `dict[str, float] | None` where any key
  present replaces the same key in the selected minima profile; absent keys use
  the profile default. The flat keys also update the nested `bands` dict
  (e.g. `visibility_caution_km` merges into `thresholds.bands`) so the
  caution-band logic in the minima engine is correctly applied.
- **`GET /profiles/minima/{id}`** (`backend/app/main.py`). Returns `id`, `name`,
  `visibility`, and the full `thresholds` dict so the frontend can prefill fields
  with the profile's defaults before any override.
- **`MinimaProfileDetail` type** (`frontend/lib/types.ts`) and
  `getMinimaProfileDetail` API helper (`frontend/lib/api.ts`).
- **"Reset defaults" button** in the top-bar (`frontend/app/page.tsx`). Restores
  the entire `FlightRequest` to the example flight (`defaultFlight()`) and
  reloads the aircraft profile detail — a one-click way to undo all manual edits.

### Changed
- `assemble/briefing.py` merges `flight.minima_override` into
  `effective_thresholds` before running the minima engine, then rebuilds a
  temporary `MinimaProfile` via `model_copy`. Follows the same pattern as
  `aircraft_override` (user-level override, profile never mutated).
- `frontend/lib/defaults.ts` includes `minima_override: null` in `defaultFlight`.

---

## [0.3.0] — 2026-06-14 — UI granularity & customization

Driven by club-pilot feedback: more control over every parameter, a navigable
layout instead of one crammed dashboard, and aircraft customization.

### Added
- **Category-navigated UI** (`frontend/components/Sidebar.tsx`, rewritten
  `frontend/app/page.tsx`). Sidebar tabs: Flight & route · Aircraft · Load &
  fuel · Weather & minima · Full briefing. Single/double-column content (was a
  3-column grid), tablet-first. Each editing category surfaces its own briefing
  section(s) inline; sidebar dots show per-category GO/CAUTION/NO-GO.
- **LB/KG units toggle** (`frontend/lib/units.ts`). Global, top-bar. Conversion
  happens at the input boundary; the backend stays canonical in pounds.
- **Full aircraft customization** (`frontend/components/editors/AircraftEditor.tsx`).
  Edit empty weight, arms, MTOW, burn, usable fuel, stations (add/remove) and the
  CG-envelope vertices. Edits are sent as `aircraft_override` and treated as a
  private, **unverified** copy — community profiles are never mutated in place
  (guardrail, spec §5b/§9).
- **Per-station load editor** generated dynamically from the selected aircraft's
  stations (`frontend/components/editors/LoadFuelEditor.tsx`).
- **Granular fuel plan**: override trip / alternate / reserve / extra directly;
  blank fields fall back to computed (nav log) or profile defaults.
- **Backend `aircraft_override` + `fuel_plan`** on `FlightRequest`
  (`backend/app/models/flight.py`), honored in `assemble/briefing.py`; the
  override is wrapped as an unverified `AircraftProfile` in `main.py:_build`.
- **`GET /profiles/aircraft/{id}`** — full aircraft figures for the editor to
  prefill (`backend/app/main.py`).
- **Airport role on weather rows**: `minima.evaluate(..., roles=...)` prefixes
  each row with `dep` / `dest` / `altn` (e.g. `LSGS (dest) visibility`), so the
  pilot sees which aerodrome each value belongs to.
- New tests: fuel-plan override and weather role-label assertions
  (`backend/tests/test_assemble.py`). Suite now 58 tests.

### Changed
- `frontend/components/BriefingView.tsx` refactored to export `SectionCard` and
  `SectionResults` (subset rendering) and to use a 1/2-column grid.
- Leg editor reworked into a fixed-width labelled table — the true-course field
  is no longer clipped (the original complaint).
- README updated with the navigation/units/customization model.

### Removed
- `frontend/components/FlightForm.tsx` (superseded by the category editors).

### Known / pending
- The generated **report** still renders weights in lb (engine is canonical in
  lb, like Gyronimo); the units toggle currently governs input fields only.
  Flipping the report to kg needs the backend to emit numeric values alongside
  formatted strings — not yet done.
- Resource links in `backend/app/resources/ch_vfr_links.yaml` with `CONFIRM:`
  URLs (VAC, approach plates, webcams, GAFOR, LLSIGWX, Aerogest, Lausanne avis
  de vol) await real URLs from the club — config-only, no code change.

---

## [0.2.0] — 2026-06-14 — P1: live weather + polished briefing UI

### Added
- **Weather ingestion** (`backend/app/ingest/weather_avwx.py`):
  `AviationWeatherProvider` over aviationweather.gov, METAR/TAF decode behind a
  swappable `WeatherProvider` protocol. Returns `[]` on failure so the briefing
  degrades to "verify manually" rather than faking data.
- **Minima wired to live weather** — `assemble/briefing.py` feeds decoded METAR/
  TAF into `engine/minima.py`; verdict is a transparent rules engine (value /
  threshold / flag per row), never an LLM (spec §1 non-goal).
- **Next.js frontend** (App Router, React 19, Tailwind v4): input form → live
  briefing for HB-OJI, GO/CAUTION/NO-GO visual language, per-step resource links,
  demo-data banner, print HTML / PDF buttons.
- `GET /briefing/demo[.html]`, profile-listing endpoints, open CORS for dev.

### Fixed
- **False NO-GO from visibility (credibility bug).** aviationweather caps
  visibility at `"6+"` SM, turning Swiss CAVOK (≥10 km, perfect VFR) into a
  ~9.7 km NO-GO. `_parse_visibility_km` now prefers the metric/CAVOK group from
  the raw METAR (CAVOK / 9999 → 10.0 km).
- **WeasyPrint native libs on macOS** — `render/pdf.py:_ensure_macos_lib_path()`
  sets `DYLD_FALLBACK_LIBRARY_PATH` to the Homebrew lib dirs so PDF rendering
  finds pango/cairo; HTML/JSON paths never depend on it.

---

## [0.1.0] — 2026-06-14 — P0: deterministic engine MVP

### Added
- **Layer A engines (pure, no I/O):**
  - `engine/weight_balance.py` — moment table, point-in-polygon CG check
    (ray-casting + on-edge tolerance), MTOW + station-overload flags.
  - `engine/fuel.py` — club fuel table (trip/alt/reserve/min/extra/block),
    `block ≤ usable` → NO-GO.
  - `engine/navlog.py` — wind-triangle per leg (WCA, TH, MH, GS, ETE, fuel).
  - `engine/minima.py` — transparent GO/CAUTION/NO-GO rules with banded flags.
  - `engine/units.py` — kg↔lb, USG→lb at the boundary; math internal in lb/in.
- **Models** (Pydantic v2): aircraft, flight, weather, briefing, account.
- **Assembler** (`assemble/briefing.py`) — 11 sections in club protocol order;
  injected providers so the engine never depends on a source being up.
- **Render** — Jinja2 one-A4-page template + WeasyPrint PDF.
- **FastAPI app** — `POST /briefing[.html|.pdf]`, `/profiles/*`, `/healthz`.
- **Seeded HB-OJI community profile** (`config/aircraft/HBOJI.yaml`) with
  clearly-marked PLACEHOLDER values, `verified: false` → demo banner, blocked
  from any flight-usable state (spec §9/§11).
- Test suite (pytest): W&B unit-conversion + envelope edges, fuel
  (30 min @ 9 gph = 4.5 USG), nav triangle (head/tail/crosswind, mag-var sign),
  minima bands, weather decode, assembler integration.

### Decisions (deliberate deviations from the literal spec — safety-relevant)
- **Nav-log ground-speed sign.** Spec §6.3 gives
  `gs = tas·cos(wca) + ws·cos(wind_dir − tc)`, which *increases* GS in a
  headwind. Since `wind_dir` is the METAR "from" convention, the physically
  correct term is **minus**. Implemented the minus form, documented it in
  `engine/navlog.py`, and pinned it with head/tail/crosswind tests.
- **Mag-var convention.** WEST positive / EAST negative,
  `mh = th + mag_var`; documented in `models/flight.py` and tested. Switzerland
  ≈ −2 (2° E).
