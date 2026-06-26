# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import shlex
import typing

from paginate_sqlalchemy import SqlalchemyOrmPage as SQLAlchemyORMPage
from pyramid.httpexceptions import HTTPBadRequest, HTTPNotFound, HTTPSeeOther
from pyramid.view import view_config
from sqlalchemy import select

from warehouse.authnz import Permissions
from warehouse.organizations.interfaces import IOrganizationService
from warehouse.organizations.models import Namespace
from warehouse.organizations.services import NamespaceConflictError
from warehouse.subscriptions.interfaces import IBillingService, ISubscriptionService
from warehouse.subscriptions.services import cancel_namespace_subscription
from warehouse.utils.http import is_safe_url
from warehouse.utils.paginate import paginate_url_factory

if typing.TYPE_CHECKING:
    from pyramid.request import Request


def _redirect(request: Request) -> HTTPSeeOther:
    """Redirect back to ``next`` when safe (e.g. the org detail page that
    posted the form), otherwise to the namespace list."""
    next_url = request.POST.get("next")
    if not next_url or not is_safe_url(url=next_url, host=request.host):
        next_url = request.route_path("admin.namespace.list")
    return HTTPSeeOther(next_url)


@view_config(
    route_name="admin.namespace.list",
    renderer="warehouse.admin:templates/admin/namespaces/list.html",
    permission=Permissions.AdminOrganizationsRead,
    request_method="GET",
    uses_session=True,
)
def namespace_list(request: Request):
    q = request.params.get("q", "")
    terms = shlex.split(q) if q else []

    query = select(Namespace).order_by(Namespace.normalized_name)
    for term in terms:
        # Supported: free text, name:<prefix>, is:<open|restricted|manual|billed>.
        try:
            field, value = term.lower().split(":", 1)
        except ValueError:
            field, value = "", term
        if field == "name":
            query = query.where(Namespace.normalized_name.ilike(f"%{value}%"))
        elif field == "is":
            if value == "open":
                query = query.where(Namespace.is_open.is_(True))
            elif value == "restricted":
                query = query.where(Namespace.is_open.is_(False))
            elif value == "manual":
                query = query.where(Namespace.is_manual.is_(True))
            elif value == "billed":
                query = query.where(Namespace.is_manual.is_(False))
        else:
            query = query.where(Namespace.normalized_name.ilike(f"%{term}%"))

    namespaces = request.db.scalars(query).all()
    organization_service = request.find_service(IOrganizationService, context=None)
    return {
        "namespaces": namespaces,
        "query": q,
        "terms": terms,
        # All org names power the add-form's autocomplete (fuzzy search).
        "organization_names": [
            organization.name
            for organization in organization_service.get_organizations()
        ],
        # Pre-fill the owning-organization field when arriving from an org page.
        "prefill_organization_name": request.params.get("organization_name", ""),
    }


@view_config(
    route_name="admin.namespace.detail",
    renderer="warehouse.admin:templates/admin/namespaces/detail.html",
    permission=Permissions.AdminOrganizationsRead,
    request_method="GET",
    uses_session=True,
)
def namespace_detail(request: Request):
    organization_service = request.find_service(IOrganizationService, context=None)
    namespace = organization_service.get_namespace(request.matchdict["namespace_id"])
    if namespace is None:
        raise HTTPNotFound

    try:
        page_num = int(request.params.get("page", 1))
    except ValueError:
        raise HTTPBadRequest("'page' must be an integer.") from None

    # Paginate the covered projects (a namespace like aws-* can cover thousands).
    projects = SQLAlchemyORMPage(
        organization_service.namespace_covered_projects_query(namespace),
        page=page_num,
        items_per_page=25,
        url_maker=paginate_url_factory(request),
    )
    authorized, unauthorized = organization_service.namespace_coverage_counts(namespace)
    return {
        "namespace": namespace,
        "projects": projects,
        "authorized_project_ids": organization_service.namespace_authorized_project_ids(
            namespace
        ),
        "authorized_count": authorized,
        "unauthorized_count": unauthorized,
    }


@view_config(
    route_name="admin.namespace.add",
    permission=Permissions.AdminOrganizationsWrite,
    request_method="POST",
    uses_session=True,
    require_methods=False,
)
def add_namespace(request: Request):
    name = request.POST.get("name", "").strip()
    organization_name = request.POST.get("organization_name", "").strip()
    is_open = bool(request.POST.get("is_open"))

    if not name or not organization_name:
        raise HTTPBadRequest("Provide both a namespace and an owning organization.")

    organization_service = request.find_service(IOrganizationService, context=None)
    organization = organization_service.get_organization_by_name(organization_name)
    if organization is None:
        request.session.flash(
            f"Organization {organization_name!r} does not exist.", queue="error"
        )
        return _redirect(request)

    try:
        namespace = organization_service.add_namespace(name, is_open=is_open)
    except NamespaceConflictError as exc:
        request.session.flash(str(exc), queue="error")
        return _redirect(request)

    organization_service.add_namespace_grant(
        namespace.id, organization.id, is_owner=True
    )

    request.session.flash(
        f"Reserved namespace {namespace.normalized_name!r} for {organization.name!r}",
        queue="success",
    )
    return _redirect(request)


@view_config(
    route_name="admin.namespace.delete",
    permission=Permissions.AdminOrganizationsWrite,
    request_method="POST",
    uses_session=True,
    require_methods=False,
)
def delete_namespace(request: Request):
    namespace_id = request.POST.get("namespace_id")
    if namespace_id is None:
        raise HTTPBadRequest("Provide a namespace_id to delete.")

    organization_service = request.find_service(IOrganizationService, context=None)
    namespace = organization_service.get_namespace(namespace_id)
    if namespace is None:
        raise HTTPNotFound

    # Releasing a namespace is destructive; require an explicit reason.
    reason = request.POST.get("reason", "").strip()
    if not reason:
        request.session.flash("Provide a reason to release a namespace.", queue="error")
        return _redirect(request)

    normalized_name = namespace.normalized_name
    # Stop billing the owning org before releasing the reservation.
    cancel_namespace_subscription(
        request.find_service(IBillingService, context=None),
        request.find_service(ISubscriptionService, context=None),
        namespace,
    )
    organization_service.delete_namespace(namespace.id)

    request.session.flash(
        f"Released namespace {normalized_name!r}: {reason}", queue="success"
    )
    return _redirect(request)


@view_config(
    route_name="admin.namespace.activate",
    permission=Permissions.AdminOrganizationsWrite,
    request_method="POST",
    uses_session=True,
    require_methods=False,
)
def activate_namespace(request: Request):
    namespace_id = request.POST.get("namespace_id")
    if namespace_id is None:
        raise HTTPBadRequest("Provide a namespace_id to activate.")

    organization_service = request.find_service(IOrganizationService, context=None)
    namespace = organization_service.get_namespace(namespace_id)
    if namespace is None:
        raise HTTPNotFound

    # Manual activation (placeholder for the unified billing page's payment hook).
    organization_service.activate_namespace(namespace.id)
    request.session.flash(
        f"Activated namespace {namespace.normalized_name!r}", queue="success"
    )
    return _redirect(request)
