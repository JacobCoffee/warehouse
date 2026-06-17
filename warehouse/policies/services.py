# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import secrets

from packaging.utils import canonicalize_name
from sqlalchemy import select
from sqlalchemy.exc import NoResultFound
from zope.interface import implementer

from warehouse.policies.interfaces import IFilteredIndexPolicyService
from warehouse.policies.models import FilteredIndexPolicy, FilterMode
from warehouse.policies.schema import serialize_policy, validate_policy_document

# Number of attempts to generate a unique ``public_id`` before giving up.
_PUBLIC_ID_ATTEMPTS = 10

# Crockford base32 alphabet (lowercase, excludes ambiguous i/l/o/u).
_PUBLIC_ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"
_PUBLIC_ID_LENGTH = 12


def _generate_public_id() -> str:
    # 12 Crockford-base32 chars (~60 bits): opaque, non-enumerable, URL-safe.
    return "".join(
        secrets.choice(_PUBLIC_ID_ALPHABET) for _ in range(_PUBLIC_ID_LENGTH)
    )


@implementer(IFilteredIndexPolicyService)
class DatabaseFilteredIndexPolicyService:
    def __init__(self, db_session):
        self.db = db_session

    def get_policy(self, policy_id):
        return self.db.get(FilteredIndexPolicy, policy_id)

    def get_policy_by_public_id(self, public_id):
        try:
            return self.db.execute(
                select(FilteredIndexPolicy).where(
                    FilteredIndexPolicy.public_id == public_id
                )
            ).scalar_one()
        except NoResultFound:
            return None

    def get_policies_for_organization(self, organization_id):
        return (
            self.db.execute(
                select(FilteredIndexPolicy)
                .where(FilteredIndexPolicy.organization_id == organization_id)
                .order_by(FilteredIndexPolicy.name)
            )
            .scalars()
            .all()
        )

    def _check_name_available(self, organization_id, name, *, exclude_id=None):
        normalized = canonicalize_name(name)
        for policy in self.get_policies_for_organization(organization_id):
            if policy.id == exclude_id:
                continue
            if policy.normalized_name == normalized:
                raise ValueError(f'Policy name "{name}" has already been used')

    def create_policy(
        self,
        organization_id,
        name,
        mode,
        created_by,
        *,
        description=None,
        rules=None,
        team_id=None,
    ):
        self._check_name_available(organization_id, name)

        # Generate a unique public_id, retrying on the (vanishingly rare) collision.
        # The DB unique constraint is the ultimate backstop against a TOCTOU race.
        public_id = None
        for _ in range(_PUBLIC_ID_ATTEMPTS):
            candidate = _generate_public_id()
            if self.get_policy_by_public_id(candidate) is None:
                public_id = candidate
                break
        if public_id is None:
            raise RuntimeError("Could not allocate a unique policy public_id")

        policy = FilteredIndexPolicy(
            public_id=public_id,
            organization_id=organization_id,
            name=name,
            description=description,
            mode=FilterMode(mode),
            rules=rules or [],
            team_id=team_id,
            created_by=created_by,
        )
        self.db.add(policy)
        return policy

    def update_policy(self, policy_id, **changes):
        policy = self.get_policy(policy_id)
        if "name" in changes:
            self._check_name_available(
                policy.organization_id, changes["name"], exclude_id=policy.id
            )
        if "mode" in changes:
            changes["mode"] = FilterMode(changes["mode"])
        for attr, value in changes.items():
            setattr(policy, attr, value)
        return policy

    def delete_policy(self, policy_id):
        policy = self.get_policy(policy_id)
        self.db.delete(policy)

    def set_admin_disabled(self, policy_id, disabled, *, reason=None):
        """Admin quarantine toggle. The owning org cannot override this."""
        policy = self.get_policy(policy_id)
        policy.admin_disabled = disabled
        policy.admin_disabled_reason = reason if disabled else None
        return policy

    def import_policy(self, organization_id, created_by, document, *, team_id=None):
        validated = validate_policy_document(document)
        return self.create_policy(
            organization_id,
            validated["name"],
            validated["mode"],
            created_by,
            description=validated["description"],
            rules=validated["rules"],
            team_id=team_id,
        )

    def export_policy(self, policy_id):
        return serialize_policy(self.get_policy(policy_id))


def database_filtered_index_policy_factory(context, request):
    return DatabaseFilteredIndexPolicyService(request.db)
