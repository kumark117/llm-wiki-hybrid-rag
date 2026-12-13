"""Initial schema: all tables and the immutability triggers.

Revision ID: 0001
"""
from alembic import op
from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.triggers import install_triggers

revision = "0001"
down_revision = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind)
    install_triggers(bind)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
