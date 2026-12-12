"""Turn bad request bodies into 422s instead of 500s.

The CRUD routers take loose ``dict`` bodies; these helpers validate the parts
they use and answer 422 with Pydantic's error list, the same shape FastAPI
uses for its own validation errors.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from ..models.minima_schema import threshold_problems


def validate_or_422[M: BaseModel](model: type[M], data: Any) -> M:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail=exc.errors(include_url=False, include_context=False)
        ) from exc


def require_str(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=422, detail=f"'{key}' is required (non-empty text).")
    return value.strip()


def require_thresholds(body: dict, key: str = "thresholds") -> dict:
    """The minima thresholds in ``body`` (default {}), or a 422 naming each bad key."""
    value = body.get(key, {})
    problems = threshold_problems(value)
    if problems:
        raise HTTPException(
            status_code=422,
            detail=[{"loc": ["body", key, *name.split(".")], "msg": why,
                     "type": "value_error"} for name, why in problems.items()],
        )
    return value
