"""Shared OpenAPI ``responses`` dicts (documentation only, no runtime effect)."""

from __future__ import annotations

from typing import Any

NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Not found"}}
FORBIDDEN: dict[int | str, dict[str, Any]] = {403: {"description": "Forbidden"}}
NOT_FOUND_FORBIDDEN: dict[int | str, dict[str, Any]] = {**NOT_FOUND, **FORBIDDEN}

# Keeps FastAPI's own 422 body schema while documenting a handler-raised 422.
_VALIDATION_SCHEMA = {
    "content": {
        "application/json": {
            "schema": {"$ref": "#/components/schemas/HTTPValidationError"}
        }
    }
}


def unprocessable(description: str) -> dict[str, Any]:
    """Response entry for a handler-raised 422; use as ``422: unprocessable(...)``."""
    return {"description": description, **_VALIDATION_SCHEMA}
