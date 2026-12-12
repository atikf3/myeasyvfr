"""Admin editing of the community documents (aircraft, club, links, frequencies).

The YAML files stay the seed. An admin edit is stored as a row in
``community_documents`` that overrides the file for that (kind, key); "reset to
file" deletes the row. Every action also appends a row to ``audit_log``.

Safety rules enforced here (spec section 9 / 11):
  * Only an admin reaches this module (routers/admin.py: require_admin).
  * Any content edit resets ``verified`` to false (and clears who/when/against
    what); so does reset-to-file (the YAML's own ``verified`` applies again).
  * ``verified`` is only ever set by :func:`verify_document`, which requires a
    non-empty source text and records the admin's email and the UTC time.
  * Edits can't assert verification in the content, can't change the profile id
    and can't turn a community profile into a private one.

Revision: the number of audit entries for the document (edit, verify, unverify,
reset). Each mutation writes exactly one, so it only ever grows, even across a
reset (which deletes the row), and a client holding an old revision gets a 409.
The in-process store (overrides.py) is refreshed after every write; single
process only.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import UTC, datetime
from typing import Any

import yaml
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from . import config_loader as cfg
from . import overrides
from .db.models import AuditLogRow, CommunityDocumentRow, UserRow

_log = logging.getLogger("myeasyvfr.admin")

KINDS = overrides.KINDS
DOC_ACTIONS = ("edit", "verify", "unverify", "reset")
AUDIT_ACTIONS = DOC_ACTIONS + ("grant", "revoke")


# ── helpers ──────────────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite hands datetimes back naive; everything stored here is UTC."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _iso(dt: datetime | str | None) -> str | None:
    if dt is None or isinstance(dt, str):
        return dt or None
    return _aware(dt).isoformat()


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _plain(data: Any) -> Any:
    """JSON round-trip: what the database will hold (dates become strings, ...)."""
    return json.loads(_dumps(data))


def to_yaml(content: dict) -> str:
    return yaml.safe_dump(content, sort_keys=False, allow_unicode=True, width=100)


def _strip_verification(kind: str, data: dict) -> dict:
    if kind != "aircraft":
        return data
    return {k: v for k, v in data.items() if k not in cfg.VERIFICATION_KEYS}


def check_kind(kind: str) -> None:
    if kind not in KINDS:
        raise HTTPException(status_code=404, detail=f"Unknown document kind '{kind}'.")


def check_editable_key(kind: str, key: str) -> None:
    """404 unless this document may exist: a file, or (club only) a new ICAO."""
    check_kind(kind)
    if key in cfg.file_keys(kind):
        return
    if kind == "club" and cfg.CLUB_KEY_RE.match(key):
        return
    raise HTTPException(status_code=404, detail=f"Unknown {kind} document '{key}'.")


def _row_to_override(row: CommunityDocumentRow) -> overrides.Override:
    return overrides.Override(
        kind=row.kind, key=row.key, content=row.content,
        verified=row.verified, verified_by=row.verified_by,
        verified_at=_aware(row.verified_at), verified_source=row.verified_source,
        updated_by=row.updated_by, updated_at=_aware(row.updated_at), revision=row.revision,
    )


# ── store lifecycle ──────────────────────────────────────────────────────────


async def refresh_store(session: AsyncSession) -> None:
    """Reload every override row into the in-process store and drop the caches."""
    rows = (await session.execute(select(CommunityDocumentRow))).scalars().all()
    overrides.replace_all([_row_to_override(r) for r in rows])
    cfg.clear_caches()


async def load_store_from_db() -> None:
    """Startup hook: fill the store, or stay on YAML-only if the DB isn't ready."""
    from .db.session import SessionLocal

    try:
        async with SessionLocal() as session:
            await refresh_store(session)
    except Exception:  # noqa: BLE001 - never block startup on the override layer
        _log.exception("Could not load community overrides; serving the YAML files only")
        overrides.clear()
        cfg.clear_caches()
        return
    _log.info("Loaded %d community document override(s)", len(overrides.all_overrides()))


# ── queries ──────────────────────────────────────────────────────────────────


async def _row(session: AsyncSession, kind: str, key: str) -> CommunityDocumentRow | None:
    return (await session.execute(
        select(CommunityDocumentRow).where(
            CommunityDocumentRow.kind == kind, CommunityDocumentRow.key == key)
    )).scalars().first()


async def _revisions(session: AsyncSession) -> dict[tuple[str, str], int]:
    res = await session.execute(
        select(AuditLogRow.kind, AuditLogRow.key, func.count())
        .where(AuditLogRow.action.in_(DOC_ACTIONS), AuditLogRow.kind.in_(KINDS))
        .group_by(AuditLogRow.kind, AuditLogRow.key)
    )
    return {(k, key): n for k, key, n in res.all()}


async def revision_of(session: AsyncSession, kind: str, key: str) -> int:
    return (await session.execute(
        select(func.count()).select_from(AuditLogRow).where(
            AuditLogRow.kind == kind, AuditLogRow.key == key,
            AuditLogRow.action.in_(DOC_ACTIONS))
    )).scalar_one()


def _label(kind: str, key: str, content: dict | None) -> str:
    c = content or {}
    try:
        if kind == "aircraft":
            ac = c.get("aircraft") or {}
            return f"{ac.get('registration', key)} ({ac.get('type', 'aircraft')})"
        if kind == "club":
            return str((c.get("club") or {}).get("name") or key)
    except AttributeError:
        pass
    return {"links": "Resource links", "frequencies": "Radio frequencies"}.get(kind, key)


def _meta(kind: str, key: str, row: CommunityDocumentRow | None, revision: int) -> dict:
    file_data = cfg.file_document(kind, key)
    content = row.content if row else file_data
    meta: dict[str, Any] = {
        "kind": kind,
        "key": key,
        "label": _label(kind, key, content),
        "source": "override" if row else "file",
        "has_file": file_data is not None,
        "revision": revision,
        "verified": None, "verified_by": None, "verified_at": None, "verified_source": None,
        "updated_by": row.updated_by if row else None,
        "updated_at": _iso(row.updated_at) if row else None,
    }
    if kind == "aircraft":
        if row:
            meta.update(verified=row.verified, verified_by=row.verified_by,
                        verified_at=_iso(row.verified_at), verified_source=row.verified_source)
        else:
            meta["verified"] = bool((file_data or {}).get("verified"))
            meta["verified_by"] = (file_data or {}).get("verified_by")
            meta["verified_at"] = _iso((file_data or {}).get("verified_at"))
            meta["verified_source"] = (file_data or {}).get("verified_source")
    return meta


async def list_documents(session: AsyncSession) -> list[dict]:
    rows = {(r.kind, r.key): r for r in
            (await session.execute(select(CommunityDocumentRow))).scalars().all()}
    revs = await _revisions(session)
    out = []
    for kind in KINDS:
        keys = sorted(set(cfg.file_keys(kind)) | {k for (kd, k), _row in rows.items() if kd == kind})
        for key in keys:
            out.append(_meta(kind, key, rows.get((kind, key)), revs.get((kind, key), 0)))
    return out


async def describe_document(session: AsyncSession, kind: str, key: str) -> dict:
    check_kind(kind)
    row = await _row(session, kind, key)
    file_text = cfg.file_text(kind, key)
    if row is None and file_text is None:
        raise HTTPException(status_code=404, detail=f"Unknown {kind} document '{key}'.")
    meta = _meta(kind, key, row, await revision_of(session, kind, key))
    meta["yaml"] = to_yaml(_strip_verification(kind, row.content)) if row else file_text
    meta["file_yaml"] = file_text
    return meta


# ── audit ────────────────────────────────────────────────────────────────────


def _snapshot(kind: str, key: str, row: CommunityDocumentRow | None) -> dict | None:
    if row:
        snap: dict[str, Any] = {"source": "override", "content": row.content}
        if kind == "aircraft":
            snap.update(verified=row.verified, verified_by=row.verified_by,
                        verified_at=_iso(row.verified_at), verified_source=row.verified_source)
        return snap
    data = cfg.file_document(kind, key)
    if data is None:
        return None
    snap = {"source": "file", "content": _plain(_strip_verification(kind, data))}
    if kind == "aircraft":
        snap["verified"] = bool(data.get("verified"))
    return snap


def add_audit(session: AsyncSession, *, actor: UserRow | None, action: str, kind: str,
              key: str, before: Any = None, after: Any = None, note: str | None = None) -> None:
    session.add(AuditLogRow(
        actor_id=actor.id if actor else None,
        actor_email=actor.email if actor else "cli",
        action=action, kind=kind, key=key,
        before_json=_dumps(before) if before is not None else None,
        after_json=_dumps(after) if after is not None else None,
        note=note,
    ))


async def list_audit(session: AsyncSession, kind: str | None, key: str | None,
                     limit: int, detail: bool = False) -> list[dict]:
    q = select(AuditLogRow).order_by(AuditLogRow.id.desc()).limit(limit)
    if kind:
        q = q.where(AuditLogRow.kind == kind)
    if key:
        q = q.where(AuditLogRow.key == key)
    out = []
    for r in (await session.execute(q)).scalars().all():
        item: dict[str, Any] = {
            "id": r.id, "at": _iso(r.at), "actor_id": r.actor_id,
            "actor_email": r.actor_email, "action": r.action,
            "kind": r.kind, "key": r.key, "note": r.note,
        }
        if detail:
            item["before"] = json.loads(r.before_json) if r.before_json else None
            item["after"] = json.loads(r.after_json) if r.after_json else None
        out.append(item)
    return out


# ── mutations ────────────────────────────────────────────────────────────────


def _need_text(value: str | None, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(status_code=422, detail=f"{what} is required (non-empty text).")
    return value.strip()


async def _check_revision(session: AsyncSession, kind: str, key: str,
                          expected: int | None) -> int:
    current = await revision_of(session, kind, key)
    if expected is not None and expected != current:
        raise HTTPException(
            status_code=409,
            detail=(f"This document changed since you opened it (you have revision "
                    f"{expected}, current is {current}). Reload it and re-apply your edit."),
        )
    return current


def parse_yaml_text(text: str) -> dict:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise HTTPException(status_code=422, detail=f"Invalid YAML{where}: {problem}") from exc
    if not isinstance(data, dict):
        raise HTTPException(
            status_code=422, detail="The document must be a YAML mapping (key: value pairs).")
    return data


async def edit_document(session: AsyncSession, actor: UserRow, kind: str, key: str, *,
                        yaml_text: str, note: str | None, expected_revision: int | None) -> dict:
    check_editable_key(kind, key)
    note = _need_text(note, "note (where the data came from)")
    data = parse_yaml_text(yaml_text)
    current = await _check_revision(session, kind, key, expected_revision)
    content = _plain(data)
    try:
        cfg.validate_document(kind, key, content)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=cfg.validation_messages(exc)) from exc
    content = _strip_verification(kind, content)

    row = await _row(session, kind, key)
    before = _snapshot(kind, key, row)
    now = _now()
    if row is None:
        row = CommunityDocumentRow(kind=kind, key=key, content_json=_dumps(content),
                                   updated_by=actor.email, updated_at=now)
    row.content_json = _dumps(content)
    # Safety: an edited document must be re-verified.
    row.verified, row.verified_by, row.verified_at, row.verified_source = False, None, None, None
    row.updated_by, row.updated_at, row.revision = actor.email, now, current + 1
    session.add(row)
    add_audit(session, actor=actor, action="edit", kind=kind, key=key,
              before=before, after=_snapshot(kind, key, row), note=note)
    await session.commit()
    await refresh_store(session)
    return await describe_document(session, kind, key)


async def verify_document(session: AsyncSession, actor: UserRow, kind: str, key: str, *,
                          source: str | None, expected_revision: int | None) -> dict:
    check_kind(kind)
    if kind != "aircraft":
        raise HTTPException(status_code=422, detail="Only aircraft profiles can be verified.")
    check_editable_key(kind, key)
    source = _need_text(source, "source (what the values were checked against)")
    if expected_revision is None:
        raise HTTPException(
            status_code=422,
            detail="expected_revision is required to verify (the revision you reviewed).")
    current = await _check_revision(session, kind, key, expected_revision)

    row = await _row(session, kind, key)
    before = _snapshot(kind, key, row)
    now = _now()
    if row is None:
        # Verifying the file version: it becomes an override that equals the file.
        file_data = cfg.file_document(kind, key) or {}
        row = CommunityDocumentRow(
            kind=kind, key=key,
            content_json=_dumps(_strip_verification(kind, file_data)),
            updated_by=actor.email, updated_at=now)
    row.verified, row.verified_by = True, actor.email
    row.verified_at, row.verified_source = now, source
    row.revision = current + 1
    session.add(row)
    add_audit(session, actor=actor, action="verify", kind=kind, key=key,
              before=before, after=_snapshot(kind, key, row), note=source)
    await session.commit()
    await refresh_store(session)
    return await describe_document(session, kind, key)


async def unverify_document(session: AsyncSession, actor: UserRow, kind: str, key: str, *,
                            note: str | None, expected_revision: int | None) -> dict:
    check_kind(kind)
    if kind != "aircraft":
        raise HTTPException(status_code=422, detail="Only aircraft profiles can be verified.")
    check_editable_key(kind, key)
    current = await _check_revision(session, kind, key, expected_revision)
    row = await _row(session, kind, key)
    if row is None or not row.verified:
        raise HTTPException(status_code=409, detail="This profile is not verified.")
    before = _snapshot(kind, key, row)
    row.verified, row.verified_by, row.verified_at, row.verified_source = False, None, None, None
    row.revision = current + 1
    session.add(row)
    add_audit(session, actor=actor, action="unverify", kind=kind, key=key,
              before=before, after=_snapshot(kind, key, row), note=(note or "").strip() or None)
    await session.commit()
    await refresh_store(session)
    return await describe_document(session, kind, key)


async def reset_document(session: AsyncSession, actor: UserRow, kind: str, key: str, *,
                         note: str | None, expected_revision: int | None) -> dict | None:
    """Delete the override so the YAML file applies again. Returns the document
    description, or None when it only existed as an override (a new club)."""
    check_editable_key(kind, key)
    await _check_revision(session, kind, key, expected_revision)
    row = await _row(session, kind, key)
    if row is None:
        raise HTTPException(status_code=409, detail="Already on the file version: nothing to reset.")
    before = _snapshot(kind, key, row)
    await session.delete(row)
    await session.flush()
    add_audit(session, actor=actor, action="reset", kind=kind, key=key,
              before=before, after=_snapshot(kind, key, None),
              note=(note or "").strip() or None)
    await session.commit()
    await refresh_store(session)
    if cfg.file_text(kind, key) is None:
        return None
    return await describe_document(session, kind, key)


# ── export ───────────────────────────────────────────────────────────────────


async def export_overrides_zip(session: AsyncSession) -> bytes:
    """All overrides as YAML at their repo paths, so they can be committed back."""
    rows = (await session.execute(
        select(CommunityDocumentRow).order_by(CommunityDocumentRow.kind, CommunityDocumentRow.key)
    )).scalars().all()
    revs = await _revisions(session)
    manifest = [
        f"myEasyVFR community data export, {_now().isoformat(timespec='seconds')}",
        "Each file is at the repo path it replaces. YAML comments from the original",
        "files are not kept in the database; merge by hand if you want them.",
        "",
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            path = cfg.repo_path(row.kind, row.key)
            content = dict(row.content)
            header = [(f"# Exported from the admin editor: {row.kind}/{row.key}, "
                       f"revision {revs.get((row.kind, row.key), 0)}, "
                       f"last edited by {row.updated_by} at {_iso(row.updated_at)}")]
            if row.kind == "aircraft":
                content["verified"] = row.verified
                if row.verified:
                    content.update(verified_by=row.verified_by, verified_at=_iso(row.verified_at),
                                   verified_source=row.verified_source)
                    header.append(f"# Verified by {row.verified_by} on "
                                  f"{_iso(row.verified_at)} against: {row.verified_source}")
                else:
                    header.append("# NOT VERIFIED")
            zf.writestr(path, "\n".join(header) + "\n" + to_yaml(content))
            manifest.append(f"{path}  (rev {revs.get((row.kind, row.key), 0)}, "
                            f"{row.updated_by})")
        if not rows:
            manifest.append("No overrides: every document is still the file version.")
        zf.writestr("MANIFEST.txt", "\n".join(manifest) + "\n")
    return buf.getvalue()
