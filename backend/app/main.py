"""FastAPI app for myEasyVFR (spec sections 3, 12.7).

Endpoints:
  GET  /healthz                       liveness + active engine backend
  GET  /auth/register|login|me        authentication (P2)
  GET  /profiles/aircraft[/{id}]      aircraft profiles (community + private)
  GET  /profiles/minima[/{id}]        minima profiles
  POST /profiles/aircraft             create private profile (auth required)
  POST /profiles/aircraft/{id}/fork   fork community profile (auth required)
  PUT  /profiles/aircraft/{id}        update own profile (auth required)
  DELETE /profiles/aircraft/{id}      delete own profile (auth required)
  POST /profiles/minima               create private minima profile (auth required)
  GET  /routes                        saved routes (auth required)
  POST /routes                        save a route (auth required)
  GET  /routes/{id}                   load a saved route (auth required)
  PUT  /routes/{id}                   update saved route (auth required)
  DELETE /routes/{id}                 delete saved route (auth required)
  POST /route/import                  parse EFB .fpl/.gpx route file
  POST /briefing                      FlightRequest -> Briefing (JSON)
  POST /briefing.html                 FlightRequest -> printable HTML
  POST /briefing.pdf                  FlightRequest -> A4 PDF
  GET  /briefing/demo[.html]          seeded HB-OJI demo flight
  /admin/...                          community data editor (admins only; routers/admin.py)

CORS is open for the Next.js dev frontend.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession

from . import observability, settings
from .assemble.briefing import assemble_briefing
from .auth.deps import get_optional_user
from .community_docs import load_store_from_db
from .config_loader import get_aircraft_profile, get_minima_profile
from .db.migrate import upgrade_to_head
from .db.models import AircraftProfileRow, UserRow
from .db.session import get_session
from .demo import demo_flight
from .engine import backend as engine_backend
from .ingest.cache import CachedDabsProvider, CachedWeatherProvider
from .ingest.dabs import DabsProvider, SkyBriefingDabsProvider, UnpublishedDabsProvider
from .ingest.route_import import UnsupportedRouteFile, parse_route_file
from .ingest.weather_avwx import AviationWeatherProvider
from .models.account import AircraftProfile, Visibility
from .models.aircraft import Aircraft
from .models.briefing import Briefing
from .models.flight import FlightRequest
from .render.pdf import PdfUnavailable, render_html, render_pdf
from .routers import admin as admin_router
from .routers import auth as auth_router
from .routers import profiles as profiles_router
from .routers import saved_routes as routes_router
from .routers._responses import NOT_FOUND_FORBIDDEN, unprocessable

_log = logging.getLogger("myeasyvfr")
_CH_TZ = ZoneInfo("Europe/Zurich")
_CORS_ORIGINS = settings.cors_origins()
settings.admin_emails()  # fail at startup if set outside development
# ENGINE_BACKEND: fails on an unknown value; warns (and runs Python) if the
# Rust extension is selected but missing.
engine_backend.configure(reporter=observability.report_engine_divergence)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if settings.is_dev():
        _log.warning(
            "APP_ENV=%s: development mode%s. Not for deployment.",
            settings.app_env(),
            " (using the built-in dev JWT secret)" if not os.getenv("JWT_SECRET") else "",
        )
        # Single dev process: bring the schema up to date in-process so a fresh
        # checkout needs no extra step. Production runs `python -m app.db.migrate`
        # once in the container entrypoint instead (several workers would race).
        await asyncio.to_thread(upgrade_to_head, configure_logging=False)
    elif not _CORS_ORIGINS:
        _log.warning(
            "CORS_ORIGINS is not set: cross-origin browser requests will be refused "
            "(fine if the frontend is served from the same origin)."
        )
    # After migrations: load the admin overrides of the community data (single
    # process, see overrides.py). Falls back to the YAML files if that fails.
    await load_store_from_db()
    yield


_APP_VERSION = "0.18.0"
# Opt-in: a no-op unless SENTRY_DSN is set. Must run before the app is built.
observability.init_sentry(_APP_VERSION)

app = FastAPI(title="myEasyVFR", version=_APP_VERSION, lifespan=_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(profiles_router.router)
app.include_router(routes_router.router)
app.include_router(admin_router.router)




# 404 (unknown profile/minima) and 403 (private profile) come from _build.
_BRIEFING_RESPONSES = NOT_FOUND_FORBIDDEN

# Module-level singletons: the cache (ingest.cache.shared_cache) lives in this
# process; per request we wrap the live providers with the request's `refresh`.
_weather_inner = AviationWeatherProvider()


async def _resolve_aircraft_profile(
    profile_id: str,
    session: AsyncSession,
    user: UserRow | None,
) -> AircraftProfile:
    # 1. Community YAML profiles
    try:
        return get_aircraft_profile(profile_id)
    except KeyError:
        pass
    # 2. DB profiles (private — must be owned by the requesting user)
    row = await session.get(AircraftProfileRow, profile_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"Aircraft profile '{profile_id}' not found")
    if row.visibility == "private" and (not user or row.owner_id != user.id):
        raise HTTPException(status_code=403, detail="Profile is private")
    return AircraftProfile(
        id=row.id,
        aircraft=Aircraft.model_validate(json.loads(row.aircraft_json)),
        visibility=Visibility(row.visibility),
        owner_id=row.owner_id,
        source=row.source,
        forked_from=row.forked_from,
        verified=row.verified,
    )


async def _build(
    flight: FlightRequest,
    session: AsyncSession,
    user: UserRow | None,
    refresh: bool = False,
) -> Briefing:
    aircraft = await _resolve_aircraft_profile(flight.aircraft_profile_id, session, user)

    try:
        minima = get_minima_profile(flight.minima_profile_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if flight.aircraft_override is not None:
        aircraft = AircraftProfile(
            id=f"{aircraft.id}+custom",
            aircraft=flight.aircraft_override,
            visibility=Visibility.PRIVATE,
            owner_id=None,
            source=f"Customized from {aircraft.id} — user-entered, unverified",
            forked_from=aircraft.id,
            verified=False,
        )
    return await assemble_briefing(
        flight, aircraft, minima,
        weather_provider=CachedWeatherProvider(_weather_inner, refresh=refresh),
        dabs_provider=CachedDabsProvider(_dabs_provider_for(flight), refresh=refresh),
    )


def _etd_swiss_date(flight: FlightRequest) -> date:
    """The ETD's calendar date in Swiss local time (DABS days are Swiss days)."""
    etd = flight.etd_local
    if etd.tzinfo is None and flight.use_utc:
        etd = etd.replace(tzinfo=UTC)
    if etd.tzinfo is not None:
        etd = etd.astimezone(_CH_TZ)
    return etd.date()


def _dabs_provider_for(flight: FlightRequest, *, today: date | None = None) -> DabsProvider:
    """DABS provider for the flight date.

    DABS publishes only a 'today' and a 'tomorrow' bulletin, so an ETD two or
    more days ahead has no bulletin yet: say so (INCOMPLETE, "verify manually")
    rather than showing another day's restrictions. The provider also verifies
    the date printed in the bulletin against the ETD date.
    """
    today = today or datetime.now(_CH_TZ).date()
    etd = _etd_swiss_date(flight)
    days = (etd - today).days
    if days >= 2:
        return UnpublishedDabsProvider(etd)
    return SkyBriefingDabsProvider(which="tomorrow" if days == 1 else "today", expected_date=etd)


MAX_ROUTE_UPLOAD_BYTES = 1_000_000  # ~1 MB; real .fpl/.gpx exports are a few KB


async def _read_capped(file: UploadFile, limit: int) -> bytes:
    """Read an upload in chunks, refusing (413) as soon as it exceeds ``limit``."""
    chunks: list[bytes] = []
    total = 0
    while chunk := await file.read(64 * 1024):
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"Route file too large (maximum {limit // 1000} kB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@app.get("/healthz")
async def healthz() -> dict:
    # ``engine``: ENGINE_BACKEND as configured, the backend actually in use, and
    # whether anything fell back to Python (see engine/backend.py).
    return {"status": "ok", "engine": engine_backend.status()}


@app.post(
    "/route/import",
    responses={
        400: {"description": "Empty file"},
        413: {"description": "Route file too large"},
        415: {"description": "Unsupported route file type"},
        422: unprocessable("Validation Error (or route file could not be parsed)"),
    },
)
async def route_import(file: UploadFile) -> dict:
    content = await _read_capped(file, MAX_ROUTE_UPLOAD_BYTES)
    if not content:
        raise HTTPException(status_code=400, detail="Empty file.")
    try:
        # XML parsing is sync + CPU-bound: keep the event loop free.
        imported = await asyncio.to_thread(parse_route_file, content, file.filename)
    except UnsupportedRouteFile as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"Could not parse route file: {exc}"
        ) from exc

    route_patch: dict = {
        "departure": imported.departure,
        "destination": imported.destination,
        "legs": [leg.model_dump() for leg in imported.legs],
    }
    if imported.mag_var_deg is not None:
        route_patch["mag_var_deg"] = imported.mag_var_deg
    if imported.cruise_altitude_ft is not None:
        route_patch["cruise_altitude_ft"] = imported.cruise_altitude_ft

    return {
        "source": imported.source,
        "name": imported.name,
        "waypoints": [wp.model_dump() for wp in imported.waypoints],
        "total_distance_nm": imported.total_distance_nm,
        "mag_var_available": imported.mag_var_deg is not None,
        "tail_number": imported.tail_number,
        "route_patch": route_patch,
    }


@app.post("/briefing", responses=_BRIEFING_RESPONSES)
async def briefing(
    flight: FlightRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    refresh: Annotated[bool, Query()] = False,
) -> Briefing:
    return await _build(flight, session, user, refresh=refresh)


@app.post("/briefing.html", responses=_BRIEFING_RESPONSES)
async def briefing_html(
    flight: FlightRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    checked: Annotated[list[str], Query()] = [],  # noqa: B006 - FastAPI copies Query defaults
    refresh: Annotated[bool, Query()] = False,
) -> Response:
    b = await _build(flight, session, user, refresh=refresh)
    return Response(content=render_html(b, checked), media_type="text/html")


@app.post(
    "/briefing.pdf",
    responses={**_BRIEFING_RESPONSES, 503: {"description": "PDF rendering unavailable"}},
)
async def briefing_pdf(
    flight: FlightRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    user: Annotated[UserRow | None, Depends(get_optional_user)],
    checked: Annotated[list[str], Query()] = [],  # noqa: B006 - FastAPI copies Query defaults
    refresh: Annotated[bool, Query()] = False,
) -> Response:
    b = await _build(flight, session, user, refresh=refresh)
    try:
        pdf = render_pdf(b, checked)
    except PdfUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail=f"PDF rendering unavailable: {exc}. Use /briefing.html instead.",
        ) from exc
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=vfr-briefing.pdf"},
    )


@app.get("/briefing/demo", responses=_BRIEFING_RESPONSES)
async def briefing_demo(
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh: Annotated[bool, Query()] = False,
) -> Briefing:
    return await _build(demo_flight(), session, None, refresh=refresh)


@app.get("/briefing/demo.html", responses=_BRIEFING_RESPONSES)
async def briefing_demo_html(
    session: Annotated[AsyncSession, Depends(get_session)],
    refresh: Annotated[bool, Query()] = False,
) -> Response:
    b = await _build(demo_flight(), session, None, refresh=refresh)
    return Response(content=render_html(b), media_type="text/html")
