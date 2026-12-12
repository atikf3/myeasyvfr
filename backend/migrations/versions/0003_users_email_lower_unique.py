"""case-insensitive unique index on users.email

Emails are now normalised to lower case at register/login; this index makes the
database enforce it (Alice@x.com and alice@x.com can no longer both register).
Existing rows are not rewritten: lookups compare lower(email).

If the table already holds two accounts whose emails differ only by case, the
migration stops with a clear message: resolve them by hand (merge or delete one
account), then re-run.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27 14:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0003'
down_revision: str | Sequence[str] | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    dupes = bind.execute(sa.text(
        "SELECT lower(email) FROM users WHERE email IS NOT NULL "
        "GROUP BY lower(email) HAVING count(*) > 1"
    )).scalars().all()
    if dupes:
        raise RuntimeError(
            "Cannot add the case-insensitive unique index on users.email: these "
            f"emails exist more than once differing only by case: {sorted(dupes)}. "
            "Merge or delete the duplicate accounts, then re-run the migration."
        )
    op.create_index('ix_users_email_lower', 'users', [sa.text('lower(email)')], unique=True)


def downgrade() -> None:
    op.drop_index('ix_users_email_lower', table_name='users')
