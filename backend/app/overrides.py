"""In-process store of admin overrides for the YAML-seeded community documents.

config_loader consults this store before validating a document, so an override
goes through exactly the same models as the YAML it replaces. The store is
filled from the `community_documents` table at startup (main.py lifespan) and
refreshed after every admin write (community_docs.refresh_store).

SINGLE PROCESS ONLY. The store is a plain module-level dict, so a write handled
by one worker is invisible to the others. The API therefore runs exactly one
uvicorn worker (see backend/Dockerfile). Scaling out needs a shared cache or a
version check per request first.

An empty store means "YAML only": unit tests, the demo endpoints and any
DB-less path never load it and keep working unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

KINDS = ("aircraft", "club", "links", "frequencies")


@dataclass(frozen=True)
class Override:
    kind: str
    key: str
    content: dict
    verified: bool = False
    verified_by: str | None = None
    verified_at: datetime | None = None
    verified_source: str | None = None
    updated_by: str = ""
    updated_at: datetime | None = None
    revision: int = 1


_store: dict[tuple[str, str], Override] = {}


def get(kind: str, key: str) -> Override | None:
    return _store.get((kind, key))


def all_overrides() -> list[Override]:
    return sorted(_store.values(), key=lambda o: (o.kind, o.key))


def replace_all(items: list[Override]) -> None:
    """Swap the whole store in one step (readers never see a half-filled store)."""
    global _store
    _store = {(o.kind, o.key): o for o in items}


def clear() -> None:
    replace_all([])
