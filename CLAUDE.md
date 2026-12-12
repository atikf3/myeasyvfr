# myEasyVFR Brief — Build Handover

> Working name. Rename freely. This document is the spec; hand it to Claude Code as the
> root brief (rename to `CLAUDE.md` if you want it auto-loaded).

> **Implementation status (2026-11-27, v0.18.0).** P0–P3 are built and tested
> (engine, live weather + UI, accounts/profiles/saved routes, DABS), plus EFB
> route import, map and EN/FR/IT. P4 (SkyBriefing) is a stub pending developer
> access; P5 has the wiring but no club content yet. Current state, known issues
> and next steps: **[docs/HANDOFF.md](docs/HANDOFF.md)**. What was built per
> milestone, including the deliberate safety-relevant deviations from the
> literal spec (nav-log GS sign; mag-var convention; `club/LSGL.yaml` instead of
> `club/lausanne.yaml`): **[CHANGELOG.md](CHANGELOG.md)**. Run instructions:
> **[README.md](README.md)**. This spec is unchanged and stays authoritative —
> the changelog records reality against it. Section 11 still applies: never
> fill aircraft or club safety data from memory.

---

## 1. What this is

A lightweight VFR flight-briefing assistant for **student and club pilots in Switzerland**.
Given a flight (date/time, route, aircraft, load), it produces a **single-page briefing sheet**
that mirrors a real club pre-flight protocol: timetable -> nav -> weather -> DABS -> NOTAM ->
route briefing -> weight & balance -> performance -> documents -> flight announcement -> fuel.

It is **decision support**, not a decision-maker. It surfaces structured data and flags;
the PIC decides. See section 9 (guardrails).

### Who it's for
Aéroclub de Lausanne first (internal tool), then other Swiss clubs. PA-28 class aircraft to start.

### Current manual stack we are replacing/wrapping
- **Gyronimo** (iPad) for PA-28 weight & balance, with the club's custom data taken from the AFM.
  We replicate this as a W&B engine plus shareable aircraft profiles (see section 5b).
- **Aerogest** for club management / annonce de vol.
- Lausanne airport site for the avis de vol.
- SkyBriefing / MeteoSwiss for weather, DABS, NOTAM, GAFOR.
We do not replace these; we orchestrate the briefing around them and deep-link out where it helps.

### Explicit non-goals (do NOT build these)
- **No AI/vision reading of charts or images.** All weather is consumed as structured data
  from decoded APIs. The DABS tabular section is parsed as text. No OCR, no chart-vision.
- **No LLM in the GO/NO-GO decision path.** The decision is a transparent rules engine.
  An LLM may, optionally and later, produce a plain-language *explanation* layer on top,
  never the verdict.
- **Not a moving-map / charts competitor.** We do not reimplement ForeFlight/SkyDemon.
  The product is the *briefing wrapper* they don't provide.

---

## 2. Architecture (three data layers + cross-cutting concerns, phased)

```
Layer A - Deterministic engine        (pure functions, zero external data)  <- MVP
  - Weight & Balance
  - Fuel planning
  - Nav log (wind triangle)

Layer B - Public data ingestion       (parse public sources, no permission)
  - METAR / TAF  via aviationweather.gov REST API (free)
  - DABS         via public PDF parse

Layer C - Official Swiss data         (requires SkyBriefing dev access)
  - Official NOTAM, GAFOR, flight-plan filing  via SkyBriefing developer interfaces
  - (later) MeteoSwiss OGD API for native Swiss weather / GAFOR

Cross-cutting:
  - Accounts & profiles (community vs private aircraft/minima profiles)   -> section 5b
  - Per-step resource deep-links (wind barbs, LLSIGWX, GAFOR, webcams)    -> section 5c
  - Polished frontend = the conversion/sales surface                      -> section 3 + 8
```

Build A fully and standalone first. B and C plug into the same `Briefing` assembler behind
interfaces, so the engine never depends on a data source being available.

**Data expectation (important).** This is aimed at pilots: every section must show *real data*
or a clear, honest "verify manually / source unavailable" state. Empty or obviously fake
sections kill credibility. The demo flight (HB-OJI) must therefore use a real community aircraft
profile and live weather, with only narrowly-scoped placeholders clearly labelled as such.

---

## 3. Tech stack (opinionated)

**Backend / engine**
- **Language:** Python 3.12. (Fastest path, best PDF-parsing + HTTP ecosystem, your strongest
  stack. Port hot paths to Go later if ever needed, not now.)
- **API:** FastAPI + Uvicorn, JSON API consumed by the frontend.
- **Validation / models:** Pydantic v2 (also yields clean JSON schemas for inputs/outputs).
- **HTTP client:** httpx (async).
- **PDF parse (DABS):** pdfplumber.
- **Printable briefing:** Jinja2 -> HTML with print CSS; HTML->PDF via WeasyPrint. One A4 page.
- **DB (from accounts phase):** Postgres + SQLAlchemy/SQLModel; Alembic migrations.
- **Auth:** start simple (email + password via a vetted lib, or a managed provider). Keep it
  swappable behind an interface; do not hand-roll crypto.
- **Tests:** pytest. The deterministic engine MUST have high coverage (it's safety-relevant).
- **Packaging:** `uv` for env + deps. Dockerfile for deploy.

**Frontend (this is the sales/conversion vector, treat it as a first-class deliverable)**
- **Stack:** Next.js (React) + TypeScript + Tailwind. Component-based, responsive, tablet-first
  (pilots are on iPads).
- **Bar:** must look credible and modern to a pilot on first load, *even with placeholder
  aircraft data*. Clean typography, clear GO/CAUTION/NOGO visual language, a real briefing
  rendered for the demo flight. When Claude Code builds UI, follow the `frontend-design` skill
  conventions in this environment.
- Do not let frontend polish block the engine: backend P0 and the polished briefing view (P1)
  can proceed in parallel, but the engine's correctness is the gate, not the pixels.

---

## 4. Repository layout

```
vfr-brief/
  backend/
    pyproject.toml
    app/
      main.py                 # FastAPI app, routes
      models/                 # Pydantic + DB models
        flight.py             # FlightRequest, Route, Leg
        aircraft.py           # Aircraft, Station, CGEnvelope, AircraftProfile
        briefing.py           # Briefing, BriefingSection, Flag, ResourceLink
        weather.py            # MetarDecoded, TafDecoded
        account.py            # User, MinimaProfile, ownership/visibility
      engine/                 # Layer A - pure, no I/O
        weight_balance.py
        fuel.py
        navlog.py
        minima.py             # VFR minima + GO/NO-GO rules engine
      ingest/                 # Layer B/C - I/O behind interfaces
        weather_avwx.py       # aviationweather.gov client
        dabs.py               # DABS PDF fetch + parse
        skybriefing.py        # stub until dev access granted
      resources/              # curated per-step deep-links (section 5c)
        ch_vfr_links.yaml
      assemble/
        briefing.py           # orchestrates engine + ingest + resources -> Briefing
      render/
        templates/briefing.html.j2
        pdf.py                # WeasyPrint wrapper
      config/
        aircraft/HBOJI.yaml   # community profile - fill from Lausanne-published AFM (section 11)
        minima/student.yaml   # default student minima profile
        club/lausanne.yaml    # sector procedures, frequencies, Aerogest/avis-de-vol refs
    tests/
      test_weight_balance.py
      test_fuel.py
      test_navlog.py
      test_minima.py
      fixtures/
  frontend/                   # Next.js app (section 3)
    ...
```

---

## 5. Data models (key shapes)

> Numbers are **illustrative placeholders**. Real values come from section 11.

```python
# aircraft.py
class Station(BaseModel):
    name: str            # "front_seats", "rear_seats", "baggage", "fuel"
    arm_in: float        # inches aft of datum - FROM AFM
    max_weight_lb: float | None = None

class CGEnvelope(BaseModel):
    # polygon of (weight_lb, cg_in) vertices defining the certified envelope
    vertices: list[tuple[float, float]]

class Aircraft(BaseModel):
    registration: str            # "HB-OJI"
    type: str                    # "PA-28-161 Cadet"  (Warrior II-based trainer; see section 11)
    empty_weight_lb: float       # FROM WEIGHING REPORT
    empty_arm_in: float          # FROM WEIGHING REPORT
    mtow_lb: float
    fuel_burn_gph: float         # 9.0 for HB-OJI per your note (confirm)
    usable_fuel_usg: float
    fuel_arm_in: float
    stations: list[Station]      # NOTE: a 2-seat Cadet may omit/reduce rear_seats - per AFM
    cg_envelope: CGEnvelope
```

```python
# flight.py
class Leg(BaseModel):
    from_wp: str
    to_wp: str
    true_course_deg: float
    distance_nm: float

class Route(BaseModel):
    departure: str               # ICAO, e.g. "LSGL"
    destination: str
    alternate: str | None        # e.g. "LSGG"
    legs: list[Leg]
    cruise_tas_kt: float
    cruise_altitude_ft: float
    wind_dir_deg: float
    wind_speed_kt: float
    mag_var_deg: float           # E negative / W positive convention - pick one, document it

class FlightRequest(BaseModel):
    etd_local: datetime
    use_utc: bool
    route: Route
    aircraft_profile_id: str
    load_lb: dict[str, float]    # {"front_seats": 350, "rear_seats": 0, "baggage": 33}
    fuel_usg: float
    minima_profile_id: str = "student"
```

```python
# briefing.py
class Flag(str, Enum):
    OK = "OK"; CAUTION = "CAUTION"; NOGO = "NOGO"; INFO = "INFO"

class ResourceLink(BaseModel):
    label: str                   # "LLSIGWX", "Wind/temp aloft", "GAFOR", "LSGL webcam"
    url: str
    kind: str                    # "chart" | "webcam" | "official" | "tool"

class BriefingSection(BaseModel):
    title: str
    flag: Flag
    items: list[dict]            # label/value/note rows
    resources: list[ResourceLink] = []   # per-step deep-links (section 5c)
    source: str | None = None    # provenance + timestamp string
    available: bool = True       # false -> "verify manually" state

class Briefing(BaseModel):
    flight: FlightRequest
    sections: list[BriefingSection]   # ordered per protocol
    overall: Flag
    generated_at: datetime
    disclaimer: str
```

### 5b. Accounts & profiles (community vs private)

The whole point: aircraft data is custom (from each AFM), so profiles are the core asset.

- **Community profiles**: curated, public, read-only baselines for publicly-known aircraft
  (e.g. HB-OJI, whose AFM/checklists Aéroclub de Lausanne publishes openly). Carry a `source`
  attribution and a "community" badge. Anyone can view and use them.
- **User accounts**: a logged-in user gets private settings: personal/student **minima
  profiles**, their **own aircraft profiles** (entered from their AFM), and **saved routes**.
- **Fork/override**: a user can clone a community profile and override values with their own
  AFM data (private copy). Never silently mutate a community profile.

```python
# account.py
class Visibility(str, Enum):
    COMMUNITY = "community"      # public, curated
    PRIVATE   = "private"        # owned by one user

class AircraftProfile(BaseModel):
    id: str
    aircraft: Aircraft
    visibility: Visibility
    owner_id: str | None         # null for community
    source: str | None           # e.g. "AFM HB-OJI, Aéroclub de Lausanne"
    forked_from: str | None      # community profile id if cloned
    verified: bool = False       # true only after a human checks values vs the AFM

class MinimaProfile(BaseModel):
    id: str
    name: str                    # "student", "my personal minima"
    visibility: Visibility
    owner_id: str | None
    thresholds: dict             # consumed by engine/minima.py

class User(BaseModel):
    id: str
    email: str
    # auth fields handled by the auth layer, not stored here in plaintext
```

Guardrail: community aircraft data is still safety-relevant. Mark it clearly with source +
"verify against the current AFM before flight." Community != authoritative.

### 5c. Per-step resource deep-links

Pilots expect to reach the usual data fast. Each `BriefingSection` carries a curated list of
`ResourceLink`s, defined in `resources/ch_vfr_links.yaml` (overridable per club). Suggested
default set (confirm exact current URLs when wiring):

- **Weather:** wind/temp aloft ("wind barbs"), **LLSIGWX** (low-level significant weather chart),
  **GAFOR**, satellite/radar, MeteoSwiss aviation page.
- **Airspace:** DABS chart (page-1 map), the DABS archive.
- **Aerodromes:** Swiss aerodrome **webcams** (dep/dest/alternate), VAC/approach plates entry point.
- **Admin:** Aerogest (annonce de vol), Lausanne avis de vol, flight-plan filing.

These are *links*, not scraped data: cheap to add, high perceived value, zero data-liability.
Keep them config-driven so they survive URL changes without code edits.

---

## 6. Layer A - deterministic engines (build + test first)

### 6.1 Weight & Balance (`engine/weight_balance.py`)
- Inputs: `Aircraft` (from a profile) + load dict (lb) + fuel (USG).
- Convert: kg->lb (x2.20462), USG AvGas->lb (x6.0, make density configurable).
- For each station: `moment = weight * arm`. Total weight, total moment, `CG = sum(moment)/sum(weight)`.
- Check: total weight <= MTOW; point `(weight, CG)` inside `cg_envelope` (point-in-polygon).
- Output: per-station table, totals, CG, `Flag` (NOGO if over MTOW or outside envelope).
- **Unit handling is mandatory** (your inputs mix kg and lb). Convert at the boundary,
  compute internally in lb/in. This mirrors what Gyronimo does today.

### 6.2 Fuel planning (`engine/fuel.py`)
Reproduce the club table exactly. Rows + formulas (burn = `fuel_burn_gph`):
- `trip`      = trip_time_h * burn
- `alternate` = altn_time_h * burn
- `reserve`   = 0.5 * burn            (VFR day 30 min; make duration configurable)
- `minimum`   = trip + alternate + reserve
- `extra`     = user input (>= 0)
- `block`     = minimum + extra
Each row carries (time `HH.MM`, USG). Validate `block <= usable_fuel_usg` -> else NOGO.
Sanity check against your example: 30 min @ 9 gph = 4.5 USG. OK.

### 6.3 Nav log (`engine/navlog.py`)
Standard wind triangle per leg:
- `wca = degrees(asin( ws * sin(radians(wind_dir - tc)) / tas ))`
- `th  = tc + wca`
- `gs  = tas*cos(radians(wca)) + ws*cos(radians(wind_dir - tc))`
- `mh  = th + mag_var`   (document sign convention once, test it)
- `ete_min = distance_nm / gs * 60`   (your GS x T = D x 60, solved for T)
- `leg_fuel_usg = ete_min/60 * burn`
Output: per-leg table (TC, WCA, TH, MH, GS, dist, ETE, fuel) + totals (total time, total fuel).
Totals feed the fuel engine's `trip_time_h`.

### 6.4 Minima / GO-NO-GO rules engine (`engine/minima.py`)
Pure function: `(weather_decoded, dabs_hits, notams, minima_profile) -> list[Flag rows] + overall`.
Thresholds come from a minima profile (so students can be stricter than legal minima):
- visibility >= threshold (km)
- ceiling (lowest BKN/OVC base) >= threshold (ft AGL)
- surface wind / crosswind <= aircraft + personal limit (kt)
- significant phenomena present (FG, TS, ...) -> CAUTION/NOGO
- TAF trend over flight window: improving / stable / deteriorating
- QNH -> INFO (altimeter setting, per relevant stations: Genève/Payerne/Berne)
- DABS: route intersects active R/D/P area or TEMPO CTR/TMA -> flag
- NOTAM relevant to departure / destination / alternate / enroute -> flag
Overall = worst flag across rows. Output is a list of explainable rows, never a black box.

---

## 7. Layer B/C - data ingestion

### 7.1 Weather (`ingest/weather_avwx.py`) - FREE, build early
- Source: `https://aviationweather.gov/api/data/metar?ids=LSGL,LSGG,LSMP,LSZB&format=json`
  and `.../api/data/taf?ids=...&format=json`. Covers Swiss ICAO stations (international OPMET).
- Either consume the decoded JSON directly, or fetch raw and decode. A decoded provider
  (CheckWX / AVWX REST) gives visibility, ceiling, cloud layers, wind, QNH and a
  flight-category (VFR/MVFR/IFR) field that maps onto 6.4 with little work. Keep the provider
  behind a `WeatherProvider` interface so it's swappable.
- Map decoded fields -> the `weather` model fields the minima engine expects.

### 7.2 DABS (`ingest/dabs.py`) - public, build after weather
- DABS is a public PDF: page 1 = map, page 2 = tabular restrictions (R/D/P areas, TEMPO
  CTR/TMA, firing areas). Published daily 16:00 LT for next day; updates 09:00/13:00/16:00 LT.
- Parse the **tabular** section with pdfplumber into structured rows (area id, validity UTC,
  lower/upper limit, location, center point, radius, remarks). No vision needed.
- Reference implementation to study (do not vendor blindly): the open-source `dbrgn/dabs-service`
  parser. Reuse the *approach*, write our own parser against the current PDF layout.
- Geometry check vs route is a later refinement; for MVP, list active areas + let the pilot
  eyeball against the route, and flag any whose center is within N nm of the track.

### 7.3 SkyBriefing official (`ingest/skybriefing.py`) - Layer C, stub for now
- **Your assumption "no API" was wrong.** SkyBriefing publishes web-service interfaces for
  developers (NOTAM from authoritative sources + flight-plan/schedule functions) and explicitly
  invites app developers to request access via `marketing@skybriefing.com`. This is the path
  AirNavPro uses.
- Action (parallel to coding, not blocking): see the outreach email draft. Use your Skyguide
  contact too. Helpdesk: `helpdesk@skybriefing.com`.
- Until granted: keep `skybriefing.py` as an interface with a stub returning "unavailable", so
  the briefing degrades gracefully (uses aviationweather NOTAM substitute or marks NOTAM as
  "check manually"). Do NOT build a browser-extension scraper as the primary path; only revisit
  that if official access is refused.
- (Later) MeteoSwiss is rolling out Open Government Data; individual API queries are slated for
  ~Q2 2026 and may provide native Swiss weather/GAFOR. Wire it as another `WeatherProvider`.

---

## 8. Build phases

- **P0 - Engine MVP (no network).** Implement + test `weight_balance`, `fuel`, `navlog`.
  FastAPI endpoint `POST /briefing` -> deterministic sections + printable HTML/PDF. Uses the
  seeded HB-OJI community profile. Demonstrable immediately; this is the product's spine.
- **P1 - Weather + polished briefing UI (the demo/sales surface).** Add `weather_avwx`, wire into
  `minima.py`, and build the Next.js briefing view: input form -> live briefing for HB-OJI with
  real METAR/TAF and the per-step resource links (section 5c). This is what you show people.
- **P2 - Accounts & profiles.** DB + auth; community vs private aircraft/minima profiles;
  fork/override; saved routes. (See section 5b.)
- **P3 - DABS.** Add `dabs.py`, parse tabular section, airspace section + proximity flags.
- **P4 - Official SkyBriefing.** Once dev access lands: official NOTAM + GAFOR + optional
  flight-plan filing. Swap stubs for the real client.
- **P5 - Club workflow polish.** Encode Lausanne sector procedures/frequencies in
  `club/lausanne.yaml`; render the route-briefing section; link-outs to Aerogest (annonce de vol)
  and the Lausanne avis de vol. (These stay manual actions; we surface the checklist + links.)

Each phase ends green tests + a working briefing.

---

## 9. Guardrails (keep these in the code + UI copy)

- Tool is **decision support**; the PIC is the final authority. Every briefing carries a
  visible disclaimer to that effect.
- The GO/NO-GO verdict is a **transparent rules engine**: each row shows the value, the
  threshold, and the resulting flag. No hidden model output in the decision path.
- Aircraft/airspace/weather data may be incomplete or stale; sources and timestamps are shown
  on every section. When a source is unavailable, the section is marked "verify manually,"
  never silently passed.
- Community aircraft profiles are convenience baselines, not authoritative. Show source +
  "verify against the current AFM before flight." A profile with `verified: false` must be
  blocked from any "usable for flight" state and rendered with a visible "demo data" banner.
- Safety-relevant math (W&B, fuel) must have unit-conversion tests and envelope edge-case tests.

---

## 10. External references

- aviationweather.gov Data API: `https://aviationweather.gov/data/api/`
  (METAR `.../api/data/metar?ids=ICAO&format=json`, TAF `.../api/data/taf?...`).
- DABS info: skybriefing.com -> DABS; community parser `github.com/dbrgn/dabs-service`.
- SkyBriefing developer access: `marketing@skybriefing.com` ; helpdesk `helpdesk@skybriefing.com`.
- MeteoSwiss Open Government Data: meteoswiss.admin.ch -> Open Data (API queries ~Q2 2026).
- Decoded-weather alternatives (swappable providers): CheckWX, AVWX REST.
- HB-OJI AFM / checklists: published by Aéroclub de Lausanne (canonical source for section 11).

---

## 11. What YOU must supply before P0 is correct (do not let Claude Code invent these)

Safety-critical and aircraft-specific. Fill `config/aircraft/HBOJI.yaml` (the seeded community
profile) from the **AFM HB-OJI published by Aéroclub de Lausanne** + the weighing report:

- HB-OJI is a **Piper PA-28-161 Cadet** (the stripped trainer variant of the Warrior II: same
  tapered wing and 160 hp Lycoming O-320). Use the **Cadet/this-airframe AFM**, not a generic
  Warrior II POH.
- **Caveat that affects W&B:** the Cadet is the two-seat trainer trim, so the loading model may
  have **no rear-seat station or a different one**. Take the station list straight from this
  aircraft's AFM/weighing sheet; do not assume Warrior II four-seat arms.
- Empty weight and empty arm - from **HB-OJI's individual weighing report**.
- MTOW.
- Station arms (front seats, rear seats if any, baggage, fuel) - from the **AFM**.
- CG envelope vertices - from the **AFM** (forward/aft limits vs weight).
- Usable fuel (USG) and AvGas density used by the club.
- Confirm fuel burn (you said 9 USG/h) and the reserve duration the club applies.

Also supply for P5: Lausanne sector procedures, altitudes, frequencies, and the exact
Aerogest + avis-de-vol references you use today.

---

## 12. First tasks for Claude Code (ordered)

1. Scaffold the repo (section 4): backend `pyproject.toml` with the section 3 deps, FastAPI
   skeleton, pytest config; empty Next.js app under `frontend/`.
2. Implement `models/aircraft.py`, `models/flight.py`, `models/briefing.py` (incl. `ResourceLink`).
3. Implement `engine/weight_balance.py` + tests (kg/lb + USG->lb conversions, point-in-polygon).
4. Implement `engine/fuel.py` + tests (reproduce the club table; assert 30 min @ 9 gph = 4.5 USG).
5. Implement `engine/navlog.py` + tests (wind triangle; verify a hand-computed leg).
6. Implement `assemble/briefing.py` to compose deterministic sections in protocol order, attach
   per-step `ResourceLink`s from `resources/ch_vfr_links.yaml`.
7. `render/templates/briefing.html.j2` + `render/pdf.py`; `POST /briefing` returns HTML and PDF.
8. Seed `config/aircraft/HBOJI.yaml` as a community profile with clearly-marked PLACEHOLDER
   values until section 11 is filled.
   -> P0 done. Then P1: weather + the polished Next.js briefing view.
