"""baseline schema

The schema exactly as SQLModel.create_all built it up to v0.9.8 (users,
aircraft_profiles, minima_profiles, saved_routes). Databases created that way
are adopted by stamping this revision (see app/db/migrate.py), so this file
must not be edited — schema changes go in new revisions.

Plain SQLAlchemy types on purpose (sa.String for SQLModel's AutoString,
sa.DateTime(timezone=True) for its UTCDateTime), so the migration does not
depend on SQLModel internals.

Revision ID: 0001
Revises: 
Create Date: 2026-11-26 19:22:29.709488
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0001'
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('users',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=True),
    sa.Column('hashed_password', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_email'), ['email'], unique=True)

    op.create_table('aircraft_profiles',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('owner_id', sa.String(), nullable=True),
    sa.Column('visibility', sa.String(), nullable=False),
    sa.Column('verified', sa.Boolean(), nullable=False),
    sa.Column('source', sa.String(), nullable=True),
    sa.Column('forked_from', sa.String(), nullable=True),
    sa.Column('aircraft_json', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('aircraft_profiles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_aircraft_profiles_owner_id'), ['owner_id'], unique=False)

    op.create_table('minima_profiles',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('owner_id', sa.String(), nullable=True),
    sa.Column('visibility', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('thresholds_json', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('minima_profiles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_minima_profiles_owner_id'), ['owner_id'], unique=False)

    op.create_table('saved_routes',
    sa.Column('id', sa.String(), nullable=False),
    sa.Column('owner_id', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('flight_json', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('saved_routes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_saved_routes_owner_id'), ['owner_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('saved_routes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_saved_routes_owner_id'))

    op.drop_table('saved_routes')
    with op.batch_alter_table('minima_profiles', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_minima_profiles_owner_id'))

    op.drop_table('minima_profiles')
    with op.batch_alter_table('aircraft_profiles', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_aircraft_profiles_owner_id'))

    op.drop_table('aircraft_profiles')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_email'))

    op.drop_table('users')
