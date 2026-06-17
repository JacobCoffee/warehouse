# SPDX-License-Identifier: Apache-2.0
"""
Add filtered index policies

Revision ID: b1f7e3a9c2d4
Revises: a3b1c4d5e6f7
Create Date: 2026-06-16 00:00:00.000000
"""

import sqlalchemy as sa

from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b1f7e3a9c2d4"
down_revision = "a3b1c4d5e6f7"


def upgrade():
    op.create_table(
        "filtered_index_policies",
        sa.Column(
            "public_id",
            sa.String(),
            nullable=False,
            comment="Opaque, DNS-safe identifier used in the policy subdomain",
        ),
        sa.Column(
            "name", sa.String(), nullable=False, comment="Human-readable policy name"
        ),
        sa.Column(
            "description",
            sa.String(),
            nullable=True,
            comment="Optional human-readable description of the policy",
        ),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column(
            "team_id",
            sa.UUID(),
            nullable=True,
            comment=(
                "Optional team scope (unused in v1, reserved for team-scoped policies)"
            ),
        ),
        sa.Column(
            "mode",
            sa.Enum("allowlist", "denylist", name="filtermode"),
            nullable=False,
            comment="Whether the policy is an allowlist or a denylist",
        ),
        sa.Column(
            "rules",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'"),
            nullable=False,
            comment="Ordered list of filter rules applied to the index view",
        ),
        sa.Column(
            "is_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="When True (and entitled), the policy index is served",
        ),
        sa.Column(
            "admin_disabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment=(
                "When True, an admin has quarantined the policy; the org "
                "cannot re-enable it."
            ),
        ),
        sa.Column(
            "admin_disabled_reason",
            sa.String(),
            nullable=True,
            comment="Why an admin quarantined the policy (shown to installers).",
        ),
        sa.Column(
            "last_served",
            sa.DateTime(),
            nullable=True,
            comment=(
                "Approximate last time the policy index served a request "
                "(throttled; coarse usage signal)."
            ),
        ),
        sa.Column(
            "created",
            sa.DateTime(),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated",
            sa.DateTime(),
            nullable=True,
            comment="Datetime the policy was last updated",
        ),
        sa.Column("created_by_id", sa.UUID(), nullable=False),
        sa.Column(
            "id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"],
            ["teams.id"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="_filtered_index_policies_public_id_uc"),
    )
    op.create_index(
        "filtered_index_policies_organization_id_idx",
        "filtered_index_policies",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "filtered_index_policies_team_id_idx",
        "filtered_index_policies",
        ["team_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_filtered_index_policies_created"),
        "filtered_index_policies",
        ["created"],
        unique=False,
    )
    op.add_column(
        "organizations",
        sa.Column(
            "index_policies_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
            comment="When True, this organization may manage Filtered Index Views.",
        ),
    )
    op.execute("""
        INSERT INTO admin_flags(id, description, enabled, notify)
        VALUES (
            'filtered-index-views',
            'Enable Filtered Index Views for organizations.',
            FALSE,
            FALSE
        )
    """)


def downgrade():
    op.execute("DELETE FROM admin_flags WHERE id = 'filtered-index-views'")
    op.drop_column("organizations", "index_policies_enabled")
    op.drop_index(
        op.f("ix_filtered_index_policies_created"),
        table_name="filtered_index_policies",
    )
    op.drop_index(
        "filtered_index_policies_team_id_idx",
        table_name="filtered_index_policies",
    )
    op.drop_index(
        "filtered_index_policies_organization_id_idx",
        table_name="filtered_index_policies",
    )
    op.drop_table("filtered_index_policies")
    sa.Enum(name="filtermode").drop(op.get_bind())
