"""Store the Shelly cloud OAuth login (refresh token and current server).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "shelly_oauth",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(200), nullable=False, server_default=""),
        sa.Column("refresh_token", sa.String(4000), nullable=False, server_default=""),
        sa.Column("user_api_url", sa.String(200), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(300), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("shelly_oauth")
