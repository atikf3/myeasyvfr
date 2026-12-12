"""Load YAML profiles + resource links from app/config and app/resources.

These are the seeded community profiles (spec section 5b). The YAML files are
the seed and the fallback; an admin can override a document in the database
(``community_documents``, edited through /admin). Overrides live in the
in-process store ``overrides`` and are merged here *before* validation, so they
go through exactly the same models and shapes as the YAML. With an empty store
(unit tests, DB-less paths) everything is read from the files.

The public lookup functions keep their signatures and stay ``lru_cache``d; after
an override changes, call :func:`clear_caches`. Single process only: see
``overrides.py``.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from . import overrides
from .models.account import AircraftProfile, MinimaProfile, Visibility
from .models.briefing import ResourceLink
from .models.club import ClubConfig
from .models.flight import RadioFrequency

_HERE = Path(__file__).parent
CONFIG_DIR = _HERE / "config"
RESOURCES_DIR = _HERE / "resources"

_log = logging.getLogger("myeasyvfr.config")

_YAML_GLOB = "*.yaml"

# links/frequencies are single documents keyed "default".
SINGLETON_KEY = "default"
CLUB_KEY_RE = re.compile(r"^[A-Z]{4}$")
# Sections of ch_vfr_links.yaml that the assembler reads (assemble/links.py callers).
LINK_SECTIONS = ("weather", "airspace", "aerodromes", "notam", "admin")
# Keys an admin can never set through the editor on an aircraft document: the
# verification state comes only from the verify endpoint (community_docs.py).
VERIFICATION_KEYS = ("verified", "verified_by", "verified_at", "verified_source")


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ── Files (the seed) ─────────────────────────────────────────────────────────


def _aircraft_files() -> dict[str, Path]:
    """Community aircraft profile id -> YAML file."""
    out: dict[str, Path] = {}
    for path in sorted((CONFIG_DIR / "aircraft").glob(_YAML_GLOB)):
        out[_load_yaml(path)["id"]] = path
    return out


def _file_path(kind: str, key: str) -> Path | None:
    """The YAML file for a document, or None when there is none (e.g. a new club)."""
    if kind == "aircraft":
        return _aircraft_files().get(key)
    if kind == "club":
        path = CONFIG_DIR / "club" / f"{key}.yaml"
        return path if CLUB_KEY_RE.match(key) and path.exists() else None
    if kind == "links" and key == SINGLETON_KEY:
        return RESOURCES_DIR / "ch_vfr_links.yaml"
    if kind == "frequencies" and key == SINGLETON_KEY:
        return RESOURCES_DIR / "ch_frequencies.yaml"
    return None


def file_keys(kind: str) -> list[str]:
    """Keys that have a YAML file, sorted."""
    if kind == "aircraft":
        return sorted(_aircraft_files())
    if kind == "club":
        return sorted(p.stem for p in (CONFIG_DIR / "club").glob(_YAML_GLOB))
    if kind in ("links", "frequencies"):
        return [SINGLETON_KEY]
    return []


def file_text(kind: str, key: str) -> str | None:
    """Raw YAML text of the file version (comments included), or None."""
    path = _file_path(kind, key)
    return path.read_text(encoding="utf-8") if path else None


def file_document(kind: str, key: str) -> dict | None:
    path = _file_path(kind, key)
    return (_load_yaml(path) or {}) if path else None


def repo_path(kind: str, key: str) -> str:
    """Repo-relative path a document is committed at (used by the export)."""
    path = _file_path(kind, key)
    if path:
        return "backend/app/" + path.relative_to(_HERE).as_posix()
    if kind == "club":
        return f"backend/app/config/club/{key}.yaml"
    raise KeyError((kind, key))


# ── Parsing + validation (shared by the loaders and the admin editor) ────────


def _parse_aircraft(data: dict) -> AircraftProfile:
    return AircraftProfile.model_validate(data)


def _parse_links(data: dict | None) -> dict[str, list[ResourceLink]]:
    if data is not None and not isinstance(data, dict):
        raise ValueError("links must be a mapping of section -> list of links")
    out: dict[str, list[ResourceLink]] = {}
    for section, items in (data or {}).items():
        if not isinstance(items, list):
            raise ValueError(f"links.{section} must be a list")  # noqa: TRY004 (ValueError is the public contract)
        out[section] = [ResourceLink.model_validate(item) for item in items]
    return out


def _parse_frequencies(data: dict | None) -> dict:
    if data is not None and not isinstance(data, dict):
        raise ValueError("frequencies must be a mapping (emergency, aerodromes, airspace)")
    data = data or {}

    def _freqs(items: list | None) -> list[RadioFrequency]:
        return [RadioFrequency.model_validate(i) for i in (items or [])]

    return {
        "emergency": _freqs(data.get("emergency")),
        "aerodromes": {
            icao: _freqs(items) for icao, items in (data.get("aerodromes") or {}).items()
        },
        "airspace": _freqs(data.get("airspace")),
    }


def _validate_aircraft_document(key: str, data: dict) -> None:
    asserted = [k for k in VERIFICATION_KEYS if data.get(k) not in (None, False)]
    if asserted:
        raise ValueError(
            f"{', '.join(asserted)} can't be set by editing. Remove it: "
            "verification is recorded only through the Verify action."
        )
    profile = _parse_aircraft({**data, "verified": False})
    if profile.id != key:
        raise ValueError(f"id must stay '{key}' (found '{profile.id}').")
    if profile.visibility != Visibility.COMMUNITY or profile.owner_id is not None:
        raise ValueError("A community profile must keep visibility: community and owner_id: null.")


def _validate_club_document(key: str, data: dict) -> None:
    club = ClubConfig.model_validate(data)
    if club.club.icao_home.upper() != key:
        raise ValueError(f"club.icao_home must be '{key}' (found '{club.club.icao_home}').")


def _validate_links_document(key: str, data: dict) -> None:
    unknown = sorted(set(data) - set(LINK_SECTIONS))
    if unknown:
        raise ValueError(
            f"Unknown link section(s): {', '.join(unknown)}. "
            f"The briefing reads: {', '.join(LINK_SECTIONS)}."
        )
    _parse_links(data)


def _validate_frequencies_document(key: str, data: dict) -> None:
    unknown = sorted(set(data) - {"emergency", "aerodromes", "airspace"})
    if unknown:
        raise ValueError(f"Unknown section(s): {', '.join(unknown)}. Use emergency, aerodromes, airspace.")
    _parse_frequencies(data)


_DOCUMENT_VALIDATORS = {
    "aircraft": _validate_aircraft_document,
    "club": _validate_club_document,
    "links": _validate_links_document,
    "frequencies": _validate_frequencies_document,
}


def validate_document(kind: str, key: str, data: Any) -> None:
    """Raise ValidationError / ValueError unless ``data`` is a valid document.

    Runs the same parsers as the loaders, plus the checks that keep an edit
    pinned to the document it claims to be (id == key, community visibility,
    no self-asserted verification, known link sections).
    """
    if not isinstance(data, dict):
        raise ValueError("The document must be a YAML mapping (key: value pairs).")  # noqa: TRY004 (ValueError is the public contract)
    validator = _DOCUMENT_VALIDATORS.get(kind)
    if validator is None:
        raise KeyError(kind)
    validator(key, data)


def validation_messages(exc: Exception) -> list[dict] | str:
    """Readable error detail for a 422 (Pydantic's error list, or one message)."""
    if isinstance(exc, ValidationError):
        return exc.errors(include_url=False, include_context=False)
    return str(exc)


# ── Effective documents: override on top of file ─────────────────────────────


def effective_document(kind: str, key: str) -> dict | None:
    """Content the app currently uses for a document (override, else file)."""
    ov = overrides.get(kind, key)
    if ov is not None:
        return ov.content
    return file_document(kind, key)


def clear_caches() -> None:
    """Drop the lru_caches so the next lookup re-reads files + overrides."""
    for fn in (load_aircraft_profiles, load_minima_profiles, load_resource_links,
               load_frequency_reference, load_club_config):
        fn.cache_clear()


def _aircraft_from_override(ov: overrides.Override) -> AircraftProfile:
    return _parse_aircraft({
        **ov.content,
        "visibility": "community",
        "owner_id": None,
        "verified": ov.verified,
        "verified_by": ov.verified_by,
        "verified_at": ov.verified_at,
        "verified_source": ov.verified_source,
    })


# ── Public lookups ───────────────────────────────────────────────────────────


@lru_cache
def load_aircraft_profiles() -> dict[str, AircraftProfile]:
    """All aircraft profiles keyed by id (and by registration for convenience)."""
    out: dict[str, AircraftProfile] = {}
    for key, path in _aircraft_files().items():
        profile: AircraftProfile | None = None
        ov = overrides.get("aircraft", key)
        if ov is not None:
            try:
                profile = _aircraft_from_override(ov)
            except (ValidationError, ValueError):
                # Never take the whole briefing down over one bad override: fall
                # back to the file and shout, so it gets fixed or reset.
                _log.exception("Invalid override for aircraft %s; using the YAML file", key)
        if profile is None:
            profile = _parse_aircraft(_load_yaml(path))
        out[profile.id] = profile
        out.setdefault(profile.aircraft.registration, profile)
    return out


@lru_cache
def load_minima_profiles() -> dict[str, MinimaProfile]:
    out: dict[str, MinimaProfile] = {}
    for path in sorted((CONFIG_DIR / "minima").glob(_YAML_GLOB)):
        profile = MinimaProfile.model_validate(_load_yaml(path))
        out[profile.id] = profile
    return out


def _safe_override_parse(kind: str, key: str, parse, file_data):
    """parse(override content) if valid, else parse(file_data) (logged)."""
    ov = overrides.get(kind, key)
    if ov is not None:
        try:
            return parse(ov.content)
        except (ValidationError, ValueError):
            _log.exception("Invalid override for %s %s; using the YAML file", kind, key)
    return parse(file_data)


@lru_cache
def load_resource_links() -> dict[str, list[ResourceLink]]:
    """Per-section resource link groups (spec section 5c)."""
    return _safe_override_parse(
        "links", SINGLETON_KEY, _parse_links, file_document("links", SINGLETON_KEY)
    )


@lru_cache
def load_frequency_reference() -> dict:
    """Common Swiss VFR radio frequencies (spec section 5c, club-overridable).

    Returns a dict with:
      - ``emergency``: list[RadioFrequency] always appended to the Radio section
      - ``aerodromes``: {ICAO -> list[RadioFrequency]} suggestions
      - ``airspace``:  list[RadioFrequency] illustrative crossings
    Frequencies are convenience suggestions only; they never feed the verdict.
    """
    return _safe_override_parse(
        "frequencies", SINGLETON_KEY, _parse_frequencies,
        file_document("frequencies", SINGLETON_KEY),
    )


@lru_cache
def load_club_config(icao: str = "LSGL") -> dict:
    """Load club-specific procedures/frequencies/checklist for a home aerodrome.

    Returns the parsed YAML dict (keys: club, sector_procedures, frequencies,
    nearby_aerodromes, checklist). Returns an empty dict if no config exists.
    """
    key = icao.upper()
    ov = overrides.get("club", key)
    if ov is not None:
        try:
            ClubConfig.model_validate(ov.content)
            return ov.content
        except (ValidationError, ValueError):
            _log.exception("Invalid override for club %s; using the YAML file", key)
    return file_document("club", key) or {}


def get_aircraft_profile(profile_id: str) -> AircraftProfile:
    profiles = load_aircraft_profiles()
    if profile_id not in profiles:
        raise KeyError(f"Unknown aircraft profile: {profile_id!r}")
    return profiles[profile_id]


def get_minima_profile(profile_id: str) -> MinimaProfile:
    profiles = load_minima_profiles()
    if profile_id not in profiles:
        raise KeyError(f"Unknown minima profile: {profile_id!r}")
    return profiles[profile_id]
