# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import datetime
import enum
import typing

from uuid import UUID

from sqlalchemy import Enum, ForeignKey, Index, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from warehouse import db
from warehouse.utils.attrs import make_repr
from warehouse.utils.db.types import bool_false, datetime_now

if typing.TYPE_CHECKING:
    from warehouse.accounts.models import User
    from warehouse.organizations.models import Organization, Team


class FilterMode(enum.StrEnum):
    Allowlist = "allowlist"  # Only matched projects/releases are visible.
    Denylist = "denylist"  # Everything is visible except matched projects/releases.


class FilteredIndexPolicy(db.Model):
    __tablename__ = "filtered_index_policies"
    __table_args__ = (
        Index("filtered_index_policies_organization_id_idx", "organization_id"),
        Index("filtered_index_policies_team_id_idx", "team_id"),
        UniqueConstraint("public_id", name="_filtered_index_policies_public_id_uc"),
    )

    __repr__ = make_repr("public_id", "name")

    public_id: Mapped[str] = mapped_column(
        comment="Opaque, DNS-safe identifier used in the policy subdomain",
    )
    name: Mapped[str] = mapped_column(comment="Human-readable policy name")
    normalized_name: Mapped[str] = column_property(func.normalize_pep426_name(name))
    description: Mapped[str | None] = mapped_column(
        comment="Optional human-readable description of the policy"
    )
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", onupdate="CASCADE", ondelete="CASCADE"),
    )
    team_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("teams.id", onupdate="CASCADE", ondelete="CASCADE"),
        comment="Optional team scope (unused in v1, reserved for team-scoped policies)",
    )
    mode: Mapped[FilterMode] = mapped_column(
        Enum(FilterMode, values_callable=lambda x: [e.value for e in x]),
        comment="Whether the policy is an allowlist or a denylist",
    )
    rules: Mapped[list] = mapped_column(
        MutableList.as_mutable(JSONB()),
        server_default=text("'[]'"),
        comment="Ordered list of filter rules applied to the index view",
    )
    is_enabled: Mapped[bool_false] = mapped_column(
        comment="When True (and entitled), the policy index is served"
    )
    admin_disabled: Mapped[bool_false] = mapped_column(
        comment="When True, an admin has quarantined the policy; the org "
        "cannot re-enable it.",
    )
    admin_disabled_reason: Mapped[str | None] = mapped_column(
        comment="Why an admin quarantined the policy (shown to installers)."
    )
    last_served: Mapped[datetime.datetime | None] = mapped_column(
        comment="Approximate last time the policy index served a request "
        "(throttled; coarse usage signal)."
    )
    created: Mapped[datetime_now] = mapped_column(index=True)
    updated: Mapped[datetime.datetime | None] = mapped_column(
        onupdate=func.now(),
        comment="Datetime the policy was last updated",
    )
    created_by_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
    )

    organization: Mapped[Organization] = relationship(
        back_populates="filtered_index_policies",
    )
    team: Mapped[Team | None] = relationship()
    created_by: Mapped[User] = relationship()

    def __acl__(self):
        # Authorization for a policy delegates to its owning organization.
        return self.organization.__acl__()
