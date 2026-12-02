# SPDX-License-Identifier: Apache-2.0

import uuid

import pytest

from pyramid.httpexceptions import HTTPBadRequest, HTTPNotFound, HTTPSeeOther
from webob.multidict import MultiDict

from warehouse.admin.views import namespaces as views
from warehouse.organizations.models import Namespace, NamespaceGrant, NamespaceStatus

from ....common.db.organizations import (
    NamespaceFactory,
    NamespaceGrantFactory,
    OrganizationFactory,
    OrganizationProjectFactory,
)
from ....common.db.packaging import ProjectFactory


class TestNamespaceList:
    def test_lists_namespaces(self, db_request):
        n1 = NamespaceFactory.create(name="aws-sdk")
        n2 = NamespaceFactory.create(name="boto")
        organization = OrganizationFactory.create(name="amazon")

        result = views.namespace_list(db_request)

        assert set(result["namespaces"]) == {n1, n2}
        assert organization.name in result["organization_names"]
        assert result["prefill_organization_name"] == ""

    def test_prefills_organization_name(self, db_request):
        db_request.GET["organization_name"] = "amazon"

        result = views.namespace_list(db_request)

        assert result["prefill_organization_name"] == "amazon"

    def test_filter_by_name(self, db_request):
        match = NamespaceFactory.create(name="litestar")
        NamespaceFactory.create(name="boto")
        db_request.GET["q"] = "name:lite"

        result = views.namespace_list(db_request)

        assert result["namespaces"] == [match]
        assert result["terms"] == ["name:lite"]

    @pytest.mark.parametrize(
        ("term", "is_open"),
        [("is:open", True), ("is:restricted", False)],
    )
    def test_filter_by_mode(self, db_request, term, is_open):
        match = NamespaceFactory.create(name="aaa", is_open=is_open)
        NamespaceFactory.create(name="bbb", is_open=not is_open)
        db_request.GET["q"] = term

        result = views.namespace_list(db_request)

        assert result["namespaces"] == [match]

    @pytest.mark.parametrize(
        ("term", "is_manual"),
        [("is:manual", True), ("is:billed", False)],
    )
    def test_filter_by_billing(self, db_request, term, is_manual):
        match = NamespaceFactory.create(name="aaa", is_manual=is_manual)
        NamespaceFactory.create(name="bbb", is_manual=not is_manual)
        db_request.GET["q"] = term

        result = views.namespace_list(db_request)

        assert result["namespaces"] == [match]

    def test_free_text(self, db_request):
        match = NamespaceFactory.create(name="litestar")
        NamespaceFactory.create(name="boto")
        db_request.GET["q"] = "litestar"

        result = views.namespace_list(db_request)

        assert result["namespaces"] == [match]

    def test_unknown_is_filter_ignored(self, db_request):
        namespaces = NamespaceFactory.create_batch(2)
        db_request.GET["q"] = "is:bogus"

        result = views.namespace_list(db_request)

        assert set(result["namespaces"]) == set(namespaces)


class TestAddNamespace:
    @pytest.fixture
    def db_request(self, db_request):
        db_request.route_path = lambda *a, **kw: "/admin/namespaces/"
        return db_request

    def test_missing_fields(self, db_request):
        db_request.POST = MultiDict({"name": "", "organization_name": ""})

        with pytest.raises(HTTPBadRequest):
            views.add_namespace(db_request)

    def test_organization_not_found(self, db_request):
        db_request.POST = MultiDict({"name": "aws-sdk", "organization_name": "nope"})

        result = views.add_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert db_request.session.pop_flash("error") == [
            "Organization 'nope' does not exist."
        ]

    def test_success(self, db_request):
        organization = OrganizationFactory.create()
        db_request.POST = MultiDict(
            {
                "name": "aws-sdk",
                "organization_name": organization.name,
                "is_open": "1",
            }
        )

        result = views.add_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        namespace = (
            db_request.db.query(Namespace)
            .filter(Namespace.normalized_name == "aws-sdk")
            .one()
        )
        assert namespace.is_open is True
        grant = (
            db_request.db.query(NamespaceGrant)
            .filter(NamespaceGrant.namespace_id == namespace.id)
            .one()
        )
        assert grant.organization_id == organization.id
        assert grant.is_owner is True

    def test_overlap_rejected(self, db_request):
        organization = OrganizationFactory.create()
        NamespaceFactory.create(name="aws-sdk")
        db_request.POST = MultiDict(
            {"name": "aws-sdk-s3", "organization_name": organization.name}
        )

        result = views.add_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert db_request.session.pop_flash("error")
        # No second namespace was created.
        assert db_request.db.query(Namespace).count() == 1

    def test_redirects_to_safe_next(self, db_request):
        organization = OrganizationFactory.create()
        db_request.POST = MultiDict(
            {
                "name": "aws-sdk",
                "organization_name": organization.name,
                "next": "/admin/organizations/abc/",
            }
        )

        result = views.add_namespace(db_request)

        assert result.headers["Location"] == "/admin/organizations/abc/"

    def test_unsafe_next_falls_back_to_list(self, db_request):
        organization = OrganizationFactory.create()
        db_request.POST = MultiDict(
            {
                "name": "aws-sdk",
                "organization_name": organization.name,
                "next": "https://evil.example.com/",
            }
        )

        result = views.add_namespace(db_request)

        assert result.headers["Location"] == "/admin/namespaces/"


class TestDeleteNamespace:
    @pytest.fixture
    def db_request(self, db_request):
        db_request.route_path = lambda *a, **kw: "/admin/namespaces/"
        return db_request

    def test_missing_id(self, db_request):
        with pytest.raises(HTTPBadRequest):
            views.delete_namespace(db_request)

    def test_not_found(self, db_request):
        db_request.POST = MultiDict({"namespace_id": str(uuid.uuid4())})

        with pytest.raises(HTTPNotFound):
            views.delete_namespace(db_request)

    def test_missing_reason(self, db_request):
        namespace = NamespaceFactory.create(name="aws-sdk")
        db_request.POST = MultiDict({"namespace_id": str(namespace.id)})

        result = views.delete_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert db_request.session.pop_flash("error") == [
            "Provide a reason to release a namespace."
        ]
        # Not deleted without a reason.
        assert db_request.db.query(Namespace).count() == 1

    def test_success(self, db_request):
        namespace = NamespaceFactory.create(name="aws-sdk")
        NamespaceGrantFactory.create(namespace=namespace, is_owner=True)
        db_request.POST = MultiDict(
            {"namespace_id": str(namespace.id), "reason": "spam"}
        )

        result = views.delete_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert (
            db_request.db.query(Namespace).filter(Namespace.id == namespace.id).count()
            == 0
        )


class TestActivateNamespace:
    @pytest.fixture
    def db_request(self, db_request):
        db_request.route_path = lambda *a, **kw: "/admin/namespaces/"
        return db_request

    def test_missing_id(self, db_request):
        with pytest.raises(HTTPBadRequest):
            views.activate_namespace(db_request)

    def test_not_found(self, db_request):
        db_request.POST = MultiDict({"namespace_id": str(uuid.uuid4())})

        with pytest.raises(HTTPNotFound):
            views.activate_namespace(db_request)

    def test_success(self, db_request):
        namespace = NamespaceFactory.create(
            name="aws-sdk", status=NamespaceStatus.PendingBilling
        )
        db_request.POST = MultiDict({"namespace_id": str(namespace.id)})

        result = views.activate_namespace(db_request)

        assert isinstance(result, HTTPSeeOther)
        assert namespace.status == NamespaceStatus.Active
        assert db_request.session.pop_flash("success") == [
            "Activated namespace 'aws-sdk'"
        ]


class TestNamespaceDetail:
    def test_not_found(self, db_request):
        db_request.matchdict = {"namespace_id": str(uuid.uuid4())}

        with pytest.raises(HTTPNotFound):
            views.namespace_detail(db_request)

    def test_bad_page(self, db_request):
        namespace = NamespaceFactory.create(name="aws-sdk")
        db_request.matchdict = {"namespace_id": str(namespace.id)}
        db_request.GET["page"] = "notanint"

        with pytest.raises(HTTPBadRequest):
            views.namespace_detail(db_request)

    def test_covered_projects_paginated(self, db_request):
        namespace = NamespaceFactory.create(name="aws-sdk")
        organization = OrganizationFactory.create()
        NamespaceGrantFactory.create(
            namespace=namespace, organization=organization, is_owner=True
        )
        # Covered + owned by the granting org -> authorized.
        authorized = ProjectFactory.create(name="aws-sdk-s3")
        OrganizationProjectFactory.create(organization=organization, project=authorized)
        # Covered but unowned -> unauthorized (grandfathered).
        ProjectFactory.create(name="aws-sdk-legacy")
        # Not covered (no hyphen boundary / different prefix).
        ProjectFactory.create(name="boto3")

        db_request.matchdict = {"namespace_id": str(namespace.id)}
        result = views.namespace_detail(db_request)

        assert result["namespace"] == namespace
        assert {p.name for p in result["projects"].items} == {
            "aws-sdk-s3",
            "aws-sdk-legacy",
        }
        assert authorized.id in result["authorized_project_ids"]
        assert result["authorized_count"] == 1
        assert result["unauthorized_count"] == 1
