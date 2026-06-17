# SPDX-License-Identifier: Apache-2.0

from tests.common.db.organizations import OrganizationFactory
from tests.common.db.policies import FilteredIndexPolicyFactory
from warehouse.policies.models import FilterMode


class TestFilterMode:
    def test_values(self):
        assert FilterMode.Allowlist.value == "allowlist"
        assert FilterMode.Denylist.value == "denylist"
        assert FilterMode("allowlist") is FilterMode.Allowlist


class TestFilteredIndexPolicy:
    def test_acl_delegates_to_organization(self, db_request):
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(organization=organization)
        assert policy.__acl__() == organization.__acl__()

    def test_repr(self, db_request):
        policy = FilteredIndexPolicyFactory.create(public_id="abc123", name="My Policy")
        representation = repr(policy)
        assert "abc123" in representation
        assert "My Policy" in representation
