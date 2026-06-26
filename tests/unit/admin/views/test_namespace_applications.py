# SPDX-License-Identifier: Apache-2.0

import uuid

import pytest

from pyramid.httpexceptions import HTTPBadRequest, HTTPNotFound, HTTPSeeOther
from webob.multidict import MultiDict

from warehouse.admin.views import namespace_applications as views
from warehouse.organizations import services as org_services
from warehouse.organizations.models import Namespace, NamespaceApplicationStatus

from ....common.db.organizations import (
    NamespaceApplicationFactory,
    NamespaceFactory,
    OrganizationFactory,
)


class TestNamespaceApplicationList:
    def test_no_query_lists_all(self, db_request):
        apps = NamespaceApplicationFactory.create_batch(2)

        result = views.namespace_application_list(db_request)

        assert set(result["applications"]) == set(apps)
        assert result["query"] == ""

    def test_filter_by_status(self, db_request):
        submitted = NamespaceApplicationFactory.create()
        NamespaceApplicationFactory.create(status=NamespaceApplicationStatus.Approved)
        db_request.GET["q"] = "is:submitted"

        result = views.namespace_application_list(db_request)

        assert result["applications"] == [submitted]
        assert result["terms"] == ["is:submitted"]

    @pytest.mark.parametrize("orgtype", ["Company", "Community"])
    def test_filter_by_type(self, db_request, orgtype):
        match_org = OrganizationFactory.create(orgtype=orgtype)
        other_org = OrganizationFactory.create(
            orgtype="Community" if orgtype == "Company" else "Company"
        )
        match = NamespaceApplicationFactory.create(organization=match_org)
        NamespaceApplicationFactory.create(organization=other_org)
        db_request.GET["q"] = f"type:{orgtype.lower()}"

        result = views.namespace_application_list(db_request)

        assert result["applications"] == [match]

    def test_unknown_is_filter_ignored(self, db_request):
        apps = NamespaceApplicationFactory.create_batch(2)
        db_request.GET["q"] = "is:bogus"

        result = views.namespace_application_list(db_request)

        assert set(result["applications"]) == set(apps)

    def test_unknown_type_filter_ignored(self, db_request):
        apps = NamespaceApplicationFactory.create_batch(2)
        db_request.GET["q"] = "type:zzz"

        result = views.namespace_application_list(db_request)

        assert set(result["applications"]) == set(apps)

    def test_filter_by_name(self, db_request):
        match = NamespaceApplicationFactory.create(name="litestar")
        NamespaceApplicationFactory.create(name="boto")
        db_request.GET["q"] = "name:lite"

        result = views.namespace_application_list(db_request)

        assert result["applications"] == [match]

    def test_filter_by_org(self, db_request):
        organization = OrganizationFactory.create(name="di-labs")
        match = NamespaceApplicationFactory.create(organization=organization)
        NamespaceApplicationFactory.create()
        db_request.GET["q"] = "org:di-labs"

        result = views.namespace_application_list(db_request)

        assert result["applications"] == [match]

    def test_free_text(self, db_request):
        match = NamespaceApplicationFactory.create(name="litestar")
        NamespaceApplicationFactory.create(name="boto")
        db_request.GET["q"] = "litestar"

        result = views.namespace_application_list(db_request)

        assert result["applications"] == [match]


class TestNamespaceApplicationDetail:
    def test_not_found(self, db_request):
        db_request.matchdict = {"namespace_application_id": str(uuid.uuid4())}

        with pytest.raises(HTTPNotFound):
            views.namespace_application_detail(db_request)

    def test_success(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        db_request.matchdict = {"namespace_application_id": str(application.id)}

        result = views.namespace_application_detail(db_request)

        assert result["application"] == application


class TestNamespaceApplicationApprove:
    @pytest.fixture
    def db_request(self, db_request, mocker):
        db_request.route_path = lambda route, **kw: route
        mocker.patch.object(org_services, "send_namespace_request_approved_email")
        return db_request

    def test_missing_id(self, db_request):
        with pytest.raises(HTTPBadRequest):
            views.namespace_application_approve(db_request)

    def test_not_found(self, db_request):
        db_request.POST = MultiDict({"namespace_application_id": str(uuid.uuid4())})

        with pytest.raises(HTTPNotFound):
            views.namespace_application_approve(db_request)

    def test_success(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        db_request.POST = MultiDict(
            {"namespace_application_id": str(application.id), "manual": "1"}
        )

        result = views.namespace_application_approve(db_request)

        assert isinstance(result, HTTPSeeOther)
        namespace = (
            db_request.db.query(Namespace)
            .filter(Namespace.normalized_name == "litestar")
            .one()
        )
        assert namespace.is_manual is True
        assert application.status == NamespaceApplicationStatus.Approved

    def test_overlap_flashes_error(self, db_request):
        NamespaceFactory.create(name="litestar")
        application = NamespaceApplicationFactory.create(name="litestar-plugin")
        db_request.POST = MultiDict({"namespace_application_id": str(application.id)})

        result = views.namespace_application_approve(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert db_request.session.pop_flash("error")

    def test_no_turbo_returns_to_list(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        db_request.POST = MultiDict({"namespace_application_id": str(application.id)})

        result = views.namespace_application_approve(db_request)

        assert result.headers["Location"] == "admin.namespace_application.list"

    def test_turbo_advances_to_next_pending(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        NamespaceApplicationFactory.create(name="cool-org")  # remains pending
        db_request.POST = MultiDict({"namespace_application_id": str(application.id)})
        db_request.GET["turbo"] = "1"

        result = views.namespace_application_approve(db_request)

        assert result.headers["Location"] == "admin.namespace_application.detail"

    def test_turbo_with_no_more_pending(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        db_request.POST = MultiDict({"namespace_application_id": str(application.id)})
        db_request.GET["turbo"] = "1"

        result = views.namespace_application_approve(db_request)

        assert result.headers["Location"] == "admin.namespace_application.list"
        assert "No more namespace requests to review!" in db_request.session.pop_flash(
            "success"
        )


class TestNamespaceApplicationDecline:
    @pytest.fixture
    def db_request(self, db_request, mocker):
        db_request.route_path = lambda route, **kw: route
        mocker.patch.object(org_services, "send_namespace_request_declined_email")
        return db_request

    def test_success(self, db_request):
        application = NamespaceApplicationFactory.create(name="litestar")
        db_request.POST = MultiDict({"namespace_application_id": str(application.id)})

        result = views.namespace_application_decline(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert application.status == NamespaceApplicationStatus.Declined
