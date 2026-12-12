"""Admin CLI: manage the users.is_admin column.

    python -m app.admin grant <email>
    python -m app.admin revoke <email>
    python -m app.admin list

Uses the app's DATABASE_URL (a sync driver; the schema must already be migrated:
``python -m app.db.migrate``). grant/revoke write an audit_log row with the
actor "cli". Emails in ADMIN_EMAILS are admins regardless of the column, so
revoke can't remove them; list shows both sources.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

from sqlalchemy import create_engine, func
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session
from sqlmodel import select

from . import settings
from .db.models import AuditLogRow, UserRow
from .db.urls import database_url, to_sync_url

USAGE = "usage: python -m app.admin {grant|revoke} <email> | list"


def _find(session: Session, email: str) -> UserRow | None:
    return session.execute(
        select(UserRow).where(func.lower(UserRow.email) == email.strip().lower())
    ).scalars().first()


def _audit(session: Session, action: str, user: UserRow, was: bool, now: bool) -> None:
    session.add(AuditLogRow(
        actor_id=None, actor_email="cli", action=action, kind="user", key=user.email,
        before_json=f'{{"is_admin": {str(was).lower()}}}',
        after_json=f'{{"is_admin": {str(now).lower()}}}',
    ))


def run(argv: Sequence[str], out=print) -> int:
    if not argv or argv[0] not in ("grant", "revoke", "list") or \
            (argv[0] != "list" and len(argv) != 2) or (argv[0] == "list" and len(argv) != 1):
        out(USAGE)
        return 2
    command = argv[0]
    engine = create_engine(to_sync_url(database_url()))
    try:
        with Session(engine) as session:
            if command == "list":
                return _list(session, out)
            user = _find(session, argv[1])
            if user is None:
                out(f"No user with email {argv[1]!r}. They must register first.")
                return 1
            want = command == "grant"
            if bool(user.is_admin) == want:
                out(f"{user.email} is already {'an admin' if want else 'not an admin'} "
                    "(column); nothing changed.")
            else:
                was, user.is_admin = bool(user.is_admin), want
                session.add(user)
                _audit(session, command, user, was, want)
                session.commit()
                out(f"{'Granted' if want else 'Revoked'} admin: {user.email}")
            if not want and user.email.lower() in settings.admin_emails():
                out(f"Note: {user.email} is still an admin through ADMIN_EMAILS.")
            return 0
    except (OperationalError, ProgrammingError) as exc:
        out(f"Database error ({exc.__class__.__name__}). Has the schema been migrated? "
            "Run: python -m app.db.migrate")
        return 1
    finally:
        engine.dispose()


def _list(session: Session, out) -> int:
    users = session.execute(select(UserRow).order_by(UserRow.email)).scalars().all()
    env = settings.admin_emails()
    seen: set[str] = set()
    rows = []
    for u in users:
        by_env = u.email.lower() in env
        if u.is_admin or by_env:
            sources = [s for s, on in (("column", u.is_admin), ("ADMIN_EMAILS", by_env)) if on]
            rows.append(f"{u.email}\t({', '.join(sources)})")
            seen.add(u.email.lower())
    rows += [f"{e}\t(ADMIN_EMAILS, not registered yet)" for e in sorted(env - seen)]
    out("\n".join(rows) if rows else "No admins.")
    return 0


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
