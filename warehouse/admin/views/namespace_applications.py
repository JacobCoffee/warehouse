# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import shlex
import typing

from pyramid.httpexceptions import HTTPBadRequest, HTTPNotFound, HTTPSeeOther
from pyramid.view import view_config
from sqlalchemy import or_, select

from warehouse.admin.views._applications import turbo_redirect
from warehouse.authnz import Permissions
from warehouse.organizations.interfaces import IOrganizationService
from warehouse.organizations.models import (
    NamespaceApplication,
    NamespaceApplicationStatus,
    Organization,
    OrganizationType,
)
from warehouse.organizations.services import NamespaceConflictError

if typing.TYPE_CHECKING:
    from pyramid.request import Request

_DETAIL_ROUTE = "admin.namespace_application.detail"
_LIST_ROUTE = "admin.namespace_application.list"


@view_config(
    route_name=_LIST_ROUTE,
    renderer="warehouse.admin:templates/admin/namespace_applications/list.html",
    permission=Permissions.AdminOrganizationsRead,
    request_method="GET",
    uses_session=True,
)
def namespace_application_list(request: Request):
    q = request.params.get("q", "")
    terms = shlex.split(q) if q else []

    query = (
        select(NamespaceApplication)
        .join(Organization, NamespaceApplication.organization_id == Organization.id)
        .order_by(NamespaceApplication.submitted.desc())
    )
    # Query terms mirror the organization-applications queue (free text plus
    # name, org, is, and type field filters).
    for term in terms:
        try:
            field, value = term.lower().split(":", 1)
        except ValueError:
            field, value = "", term
        if field == "name":
            query = query.where(
                NamespaceApplication.normalized_name.ilike(f"%{value}%")
            )
        elif field in {"org", "organization"}:
            query = query.where(Organization.name.ilike(f"%{value}%"))
        elif field == "type":
            if "company".startswith(value):
                query = query.where(Organization.orgtype == OrganizationType.Company)
            elif "community".startswith(value):
                query = query.where(Organization.orgtype == OrganizationType.Community)
        elif field == "is":
            if value in NamespaceApplicationStatus:
                query = query.where(NamespaceApplication.status == value)
        else:
            query = query.where(
                or_(
                    NamespaceApplication.normalized_name.ilike(f"%{term}%"),
                    Organization.name.ilike(f"%{term}%"),
                )
            )

    applications = request.db.scalars(query).unique().all()
    return {"applications": applications, "query": q, "terms": terms}


@view_config(
    route_name=_DETAIL_ROUTE,
    renderer="warehouse.admin:templates/admin/namespace_applications/detail.html",
    permission=Permissions.AdminOrganizationsRead,
    request_method="GET",
    uses_session=True,
)
def namespace_application_detail(request: Request):
    organization_service = request.find_service(IOrganizationService, context=None)
    application = organization_service.get_namespace_application(
        request.matchdict["namespace_application_id"]
    )
    if application is None:
        raise HTTPNotFound
    return {"application": application}


def _get_application(request: Request):
    organization_service = request.find_service(IOrganizationService, context=None)
    application_id = request.POST.get("namespace_application_id")
    if application_id is None:
        raise HTTPBadRequest("Provide a namespace_application_id.")
    application = organization_service.get_namespace_application(application_id)
    if application is None:
        raise HTTPNotFound
    return organization_service, application


def _post_action_redirect(request: Request, organization_service) -> HTTPSeeOther:
    """Turbo to the next pending request's detail, else back to the queue."""
    pending = organization_service.get_namespace_applications(
        status=NamespaceApplicationStatus.Submitted
    )
    redirect = turbo_redirect(
        request,
        next_item=pending[0] if pending else None,
        detail_route=_DETAIL_ROUTE,
        id_param="namespace_application_id",
        done_route=_LIST_ROUTE,
        done_message="No more namespace requests to review!",
    )
    return redirect or HTTPSeeOther(request.route_path(_LIST_ROUTE))


@view_config(
    route_name="admin.namespace_application.approve",
    permission=Permissions.AdminOrganizationsWrite,
    request_method="POST",
    uses_session=True,
    require_methods=False,
    has_translations=True,
)
def namespace_application_approve(request: Request):
    organization_service, application = _get_application(request)
    # "manual" marks an admin/comped reservation (no billing): e.g. community
    # orgs or out-of-band contracts.
    is_manual = bool(request.POST.get("manual"))
    try:
        namespace = organization_service.approve_namespace_application(
            application.id, request, is_manual=is_manual
        )
    except NamespaceConflictError as exc:
        request.session.flash(str(exc), queue="error")
        return HTTPSeeOther(request.route_path(_LIST_ROUTE))

    request.session.flash(
        f"Approved namespace {namespace.normalized_name!r}", queue="success"
    )
    return _post_action_redirect(request, organization_service)


@view_config(
    route_name="admin.namespace_application.decline",
    permission=Permissions.AdminOrganizationsWrite,
    request_method="POST",
    uses_session=True,
    require_methods=False,
    has_translations=True,
)
def namespace_application_decline(request: Request):
    organization_service, application = _get_application(request)
    organization_service.decline_namespace_application(application.id, request)
    request.session.flash(
        f"Declined request for {application.normalized_name!r}", queue="success"
    )
    return _post_action_redirect(request, organization_service)
