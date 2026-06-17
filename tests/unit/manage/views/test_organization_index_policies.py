# SPDX-License-Identifier: Apache-2.0

import json

import pytest

from pyramid.httpexceptions import HTTPNotFound, HTTPSeeOther
from webob.multidict import MultiDict

from tests.common.db.accounts import UserFactory
from tests.common.db.organizations import OrganizationFactory
from tests.common.db.policies import FilteredIndexPolicyFactory
from warehouse.manage.views import organization_index_policies as views
from warehouse.policies.models import FilterMode
from warehouse.policies.services import DatabaseFilteredIndexPolicyService


def _setup(db_request, mocker, *, entitled=True):
    """Wire a db_request with a real policy service + a session/user."""
    service = DatabaseFilteredIndexPolicyService(db_request.db)
    db_request.find_service = lambda iface, context=None: service
    db_request.organization_index_policies_enabled = lambda org: entitled
    db_request.session = mocker.Mock()
    db_request.user = UserFactory.create()
    return service


class TestEnsureEntitled:
    def test_redirects_when_not_entitled(self, db_request, mocker):
        _setup(db_request, mocker, entitled=False)
        organization = OrganizationFactory.create()
        db_request.route_path = lambda *a, **kw: "/settings"
        with pytest.raises(HTTPSeeOther):
            views._ensure_entitled(organization, db_request)
        assert db_request.session.flash.called


class TestManageOrganizationIndexPoliciesViews:
    def test_list(self, db_request, mocker):
        service = _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(organization=organization)
        db_request.method = "GET"
        view = views.ManageOrganizationIndexPoliciesViews(organization, db_request)
        result = view.manage_index_policies()
        assert result["organization"] == organization
        assert list(result["policies"]) == [policy]
        assert result["create_form"] is not None
        assert result["import_form"] is not None
        assert service.get_policy(policy.id) == policy

    def test_create_valid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.method = "POST"
        db_request.route_path = lambda *a, **kw: "/list"
        db_request.POST = MultiDict(
            {
                "name": "My Policy",
                "description": "",
                "mode": "denylist",
                "requirements": "requests",
                "name_patterns": "",
                "name_pattern_kind": "glob",
                "python_version": "",
            }
        )
        view = views.ManageOrganizationIndexPoliciesViews(organization, db_request)
        result = view.create_index_policy()
        assert isinstance(result, HTTPSeeOther)
        policies = DatabaseFilteredIndexPolicyService(
            db_request.db
        ).get_policies_for_organization(organization.id)
        assert [p.name for p in policies] == ["My Policy"]

    def test_create_invalid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.method = "POST"
        db_request.POST = MultiDict(
            {
                "name": "",  # required -> invalid
                "mode": "denylist",
                "requirements": "",
                "name_patterns": "",
                "name_pattern_kind": "glob",
                "python_version": "",
            }
        )
        view = views.ManageOrganizationIndexPoliciesViews(organization, db_request)
        result = view.create_index_policy()
        assert "create_form" in result
        assert result["create_form"].errors

    def test_import_valid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.method = "POST"
        db_request.route_path = lambda *a, **kw: "/list"
        document = json.dumps(
            {
                "schema_version": 1,
                "name": "Imported",
                "description": None,
                "mode": "denylist",
                "rules": [{"type": "cooldown", "days": 3}],
            }
        )
        db_request.POST = MultiDict({"policy_document": document})
        view = views.ManageOrganizationIndexPoliciesViews(organization, db_request)
        result = view.import_index_policy()
        assert isinstance(result, HTTPSeeOther)
        policies = DatabaseFilteredIndexPolicyService(
            db_request.db
        ).get_policies_for_organization(organization.id)
        assert [p.name for p in policies] == ["Imported"]

    def test_import_invalid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.method = "POST"
        db_request.POST = MultiDict({"policy_document": "not json"})
        view = views.ManageOrganizationIndexPoliciesViews(organization, db_request)
        result = view.import_index_policy()
        assert "import_form" in result
        assert result["import_form"].errors


class TestManageOrganizationIndexPolicyEditViews:
    def test_get_policy_or_404(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        other_org = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(organization=other_org)
        db_request.matchdict = {"policy_id": policy.public_id}
        with pytest.raises(HTTPNotFound):
            views.ManageOrganizationIndexPolicyEditViews(organization, db_request)

    def test_get_policy_or_404_unknown(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.matchdict = {"policy_id": "nope"}
        with pytest.raises(HTTPNotFound):
            views.ManageOrganizationIndexPolicyEditViews(organization, db_request)

    def test_edit(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(
            organization=organization,
            mode=FilterMode.Denylist,
            rules=[{"type": "requirement", "match": ["requests"]}],
        )
        db_request.matchdict = {"policy_id": policy.public_id}
        db_request.method = "GET"
        view = views.ManageOrganizationIndexPolicyEditViews(organization, db_request)
        result = view.edit_index_policy()
        assert result["policy"] == policy
        assert result["form"] is not None

    def test_save_valid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(
            organization=organization, name="Old"
        )
        db_request.matchdict = {"policy_id": policy.public_id}
        db_request.method = "POST"
        db_request.route_path = lambda *a, **kw: "/list"
        db_request.POST = MultiDict(
            {
                "name": "New Name",
                "description": "updated",
                "mode": "allowlist",
                "requirements": "requests>=2",
                "name_patterns": "",
                "name_pattern_kind": "glob",
                "python_version": "",
            }
        )
        view = views.ManageOrganizationIndexPolicyEditViews(organization, db_request)
        result = view.save_index_policy()
        assert isinstance(result, HTTPSeeOther)
        db_request.db.refresh(policy)
        assert policy.name == "New Name"
        assert policy.mode == FilterMode.Allowlist

    def test_save_invalid(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(organization=organization)
        db_request.matchdict = {"policy_id": policy.public_id}
        db_request.method = "POST"
        db_request.POST = MultiDict(
            {
                "name": "",
                "mode": "denylist",
                "requirements": "",
                "name_patterns": "",
                "name_pattern_kind": "glob",
                "python_version": "",
            }
        )
        view = views.ManageOrganizationIndexPolicyEditViews(organization, db_request)
        result = view.save_index_policy()
        assert "form" in result
        assert result["form"].errors

    def test_delete_match(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(
            organization=organization, name="ToDelete"
        )
        policy_id = policy.id
        db_request.matchdict = {"policy_id": policy.public_id}
        db_request.method = "POST"
        db_request.route_path = lambda *a, **kw: "/list"
        db_request.POST = MultiDict({"confirm_policy_name": "ToDelete"})
        view = views.ManageOrganizationIndexPolicyEditViews(organization, db_request)
        result = view.delete_index_policy()
        assert isinstance(result, HTTPSeeOther)
        db_request.db.flush()
        assert db_request.db.get(type(policy), policy_id) is None

    def test_delete_mismatch(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(
            organization=organization, name="Keep"
        )
        db_request.matchdict = {"policy_id": policy.public_id}
        db_request.method = "POST"
        db_request.path = "/edit"
        db_request.POST = MultiDict({"confirm_policy_name": "Wrong"})
        view = views.ManageOrganizationIndexPolicyEditViews(organization, db_request)
        result = view.delete_index_policy()
        assert isinstance(result, HTTPSeeOther)
        assert db_request.session.flash.called
        # Not deleted.
        assert (
            DatabaseFilteredIndexPolicyService(db_request.db).get_policy(policy.id)
            is not None
        )


class TestExportIndexPolicy:
    def test_export(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(
            organization=organization,
            name="Exported",
            mode=FilterMode.Denylist,
            rules=[{"type": "cooldown", "days": 5}],
        )
        db_request.matchdict = {"policy_id": policy.public_id}
        response = views.export_index_policy(organization, db_request)
        assert response.content_type == "application/json"
        body = json.loads(response.body)
        assert body["name"] == "Exported"
        assert body["rules"] == [{"type": "cooldown", "days": 5}]
        assert "attachment" in response.headers["Content-Disposition"]

    def test_export_404_wrong_org(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        other = OrganizationFactory.create()
        policy = FilteredIndexPolicyFactory.create(organization=other)
        db_request.matchdict = {"policy_id": policy.public_id}
        with pytest.raises(HTTPNotFound):
            views.export_index_policy(organization, db_request)

    def test_export_404_unknown(self, db_request, mocker):
        _setup(db_request, mocker)
        organization = OrganizationFactory.create()
        db_request.matchdict = {"policy_id": "nope"}
        with pytest.raises(HTTPNotFound):
            views.export_index_policy(organization, db_request)
