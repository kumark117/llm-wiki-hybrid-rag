"""Spend ledger for the hard spend cap.

Revision ID: 0002
"""
from alembic import op
from app.db import models

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    models.SpendLedger.__table__.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    models.SpendLedger.__table__.drop(op.get_bind(), checkfirst=True)
