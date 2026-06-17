# SPDX-License-Identifier: Apache-2.0

import pytest

from zope.interface.verify import verifyClass

from tests.common.db.accounts import UserFactory
from tests.common.db.organizations import OrganizationFactory
from tests.common.db.policies import FilteredIndexPolicyFactory
from warehouse.policies import services
from warehouse.policies.interfaces import IFilteredIndexPolicyService
from warehouse.policies.models import FilterMode
from warehouse.policies.services import (
    DatabaseFilteredIndexPolicyService,
    database_filtered_index_policy_factory,
)


def _document(**overrides):
    document = {
        "schema_version": 1,
        "name": "Imported",
        "description": "desc",
        "mode": "denylist",
        "rules": [{"type": "cooldown", "days": 3}],
    }
    document.update(overrides)
    return document


class TestDatabaseFilteredIndexPolicyService:
    def test_verify_service(self):
        assert verifyClass(
            IFilteredIndexPolicyService, DatabaseFilteredIndexPolicyService
        )

    def test_factory(self, db_request):
        service = database_filtered_index_policy_factory(None, db_request)
        assert isinstance(service, DatabaseFilteredIndexPolicyService)
        assert service.db is db_request.db

    def test_get_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create()
        assert service.get_policy(policy.id) == policy

    def test_get_policy_by_public_id_hit(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create()
        assert service.get_policy_by_public_id(policy.public_id) == policy

    def test_get_policy_by_public_id_miss(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        assert service.get_policy_by_public_id("does-not-exist") is None

    def test_get_policies_for_organization(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        other = OrganizationFactory.create()
        a = FilteredIndexPolicyFactory.create(organization=organization, name="aaa")
        b = FilteredIndexPolicyFactory.create(organization=organization, name="bbb")
        FilteredIndexPolicyFactory.create(organization=other, name="ccc")
        assert service.get_policies_for_organization(organization.id) == [a, b]

    def test_create_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        policy = service.create_policy(
            organization.id,
            "My Policy",
            "allowlist",
            user,
            description="desc",
            rules=[{"type": "cooldown", "days": 1}],
        )
        db_request.db.flush()
        assert policy.organization_id == organization.id
        assert policy.name == "My Policy"
        assert policy.mode == FilterMode.Allowlist
        assert policy.description == "desc"
        assert policy.rules == [{"type": "cooldown", "days": 1}]
        assert policy.created_by == user
        assert len(policy.public_id) == services._PUBLIC_ID_LENGTH

    def test_create_policy_default_rules(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        policy = service.create_policy(organization.id, "Empty", "denylist", user)
        db_request.db.flush()
        assert policy.rules == []

    def test_create_policy_public_id_retry(self, db_request, mocker):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        existing = FilteredIndexPolicyFactory.create()
        # First candidate collides, second is unique.
        mocker.patch.object(
            services,
            "_generate_public_id",
            side_effect=[existing.public_id, "uniquecandid"],
        )
        policy = service.create_policy(organization.id, "Retry", "denylist", user)
        db_request.db.flush()
        assert policy.public_id == "uniquecandid"

    def test_create_policy_public_id_exhausted(self, db_request, mocker):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        existing = FilteredIndexPolicyFactory.create()
        mocker.patch.object(
            services, "_generate_public_id", return_value=existing.public_id
        )
        with pytest.raises(RuntimeError):
            service.create_policy(organization.id, "Boom", "denylist", user)

    def test_check_name_available_collision(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        FilteredIndexPolicyFactory.create(organization=organization, name="Dupe")
        with pytest.raises(ValueError, match="already been used"):
            service.create_policy(organization.id, "dupe", "denylist", user)

    def test_check_name_available_across_orgs_ok(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        org_a = OrganizationFactory.create()
        org_b = OrganizationFactory.create()
        user = UserFactory.create()
        FilteredIndexPolicyFactory.create(organization=org_a, name="Shared")
        # Same name in a different org is fine.
        policy = service.create_policy(org_b.id, "Shared", "denylist", user)
        db_request.db.flush()
        assert policy.name == "Shared"

    def test_check_name_available_exclude_id(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create(name="Keep")
        # Updating the policy without changing its (normalized) name is fine.
        updated = service.update_policy(policy.id, name="keep", description="new")
        assert updated.description == "new"

    def test_check_name_available_skips_non_matching(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        # A same-org policy with a different name must not block creation.
        FilteredIndexPolicyFactory.create(organization=organization, name="Other")
        policy = service.create_policy(organization.id, "Fresh", "denylist", user)
        db_request.db.flush()
        assert policy.name == "Fresh"

    def test_update_policy_without_name_or_mode(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create(description="old")
        updated = service.update_policy(policy.id, description="new")
        assert updated.description == "new"

    def test_update_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create(name="Old", mode=FilterMode.Denylist)
        updated = service.update_policy(
            policy.id, name="New", mode="allowlist", description="d"
        )
        assert updated.name == "New"
        assert updated.mode == FilterMode.Allowlist
        assert updated.description == "d"

    def test_update_policy_name_collision(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        FilteredIndexPolicyFactory.create(organization=organization, name="Taken")
        policy = FilteredIndexPolicyFactory.create(
            organization=organization, name="Mine"
        )
        with pytest.raises(ValueError, match="already been used"):
            service.update_policy(policy.id, name="Taken")

    def test_delete_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create()
        policy_id = policy.id
        service.delete_policy(policy_id)
        db_request.db.flush()
        assert service.get_policy(policy_id) is None

    def test_set_admin_disabled_enable(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create()
        service.set_admin_disabled(policy.id, True, reason="bad")
        assert policy.admin_disabled is True
        assert policy.admin_disabled_reason == "bad"

    def test_set_admin_disabled_release(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create(
            admin_disabled=True, admin_disabled_reason="bad"
        )
        service.set_admin_disabled(policy.id, False, reason="ignored")
        assert policy.admin_disabled is False
        assert policy.admin_disabled_reason is None

    def test_import_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        organization = OrganizationFactory.create()
        user = UserFactory.create()
        policy = service.import_policy(organization.id, user, _document())
        db_request.db.flush()
        assert policy.name == "Imported"
        assert policy.mode == FilterMode.Denylist
        assert policy.rules == [{"type": "cooldown", "days": 3}]

    def test_export_policy(self, db_request):
        service = DatabaseFilteredIndexPolicyService(db_request.db)
        policy = FilteredIndexPolicyFactory.create(
            name="Exp",
            description="d",
            mode=FilterMode.Allowlist,
            rules=[{"type": "cooldown", "days": 2}],
        )
        document = service.export_policy(policy.id)
        assert document["name"] == "Exp"
        assert document["mode"] == "allowlist"
        assert document["rules"] == [{"type": "cooldown", "days": 2}]


def test_generate_public_id():
    public_id = services._generate_public_id()
    assert len(public_id) == services._PUBLIC_ID_LENGTH
    assert set(public_id) <= set(services._PUBLIC_ID_ALPHABET)
