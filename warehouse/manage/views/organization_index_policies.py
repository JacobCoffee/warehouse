# SPDX-License-Identifier: Apache-2.0

import json

from pyramid.httpexceptions import HTTPNotFound, HTTPSeeOther
from pyramid.response import Response
from pyramid.view import view_config, view_defaults

from warehouse.authnz import Permissions
from warehouse.events.tags import EventTag
from warehouse.manage.forms import (
    DeleteFilteredIndexPolicyForm,
    FilteredIndexPolicyForm,
    ImportFilteredIndexPolicyForm,
)
from warehouse.organizations.models import Organization
from warehouse.policies.interfaces import IFilteredIndexPolicyService


def _list_redirect(organization, request):
    return HTTPSeeOther(
        request.route_path(
            "manage.organization.index_policies",
            organization_name=organization.normalized_name,
        )
    )


def _ensure_entitled(organization, request):
    if not request.organization_index_policies_enabled(organization):
        request.session.flash(
            "Filtered Index Views are not enabled for this organization.",
            queue="error",
        )
        raise HTTPSeeOther(
            request.route_path(
                "manage.organization.settings",
                organization_name=organization.normalized_name,
            )
        )


@view_defaults(
    route_name="manage.organization.index_policies",
    context=Organization,
    renderer="warehouse:templates/manage/organization/index_policies.html",
    uses_session=True,
    require_active_organization=True,
    require_csrf=True,
    require_methods=False,
    permission=Permissions.OrganizationsIndexPoliciesManage,
    has_translations=True,
    require_reauth=True,
)
class ManageOrganizationIndexPoliciesViews:
    def __init__(self, organization, request):
        self.organization = organization
        self.request = request
        self.policy_service = request.find_service(
            IFilteredIndexPolicyService, context=None
        )
        _ensure_entitled(organization, request)

    def default_response(self, *, create_form=None, import_form=None):
        return {
            "organization": self.organization,
            "policies": self.policy_service.get_policies_for_organization(
                self.organization.id
            ),
            "create_form": create_form
            or FilteredIndexPolicyForm(
                policy_service=self.policy_service,
                organization_id=self.organization.id,
            ),
            "import_form": import_form
            or ImportFilteredIndexPolicyForm(
                policy_service=self.policy_service,
                organization_id=self.organization.id,
            ),
        }

    @view_config(request_method="GET", permission=Permissions.OrganizationsRead)
    def manage_index_policies(self):
        return self.default_response()

    @view_config(
        request_method="POST", request_param=FilteredIndexPolicyForm.__params__
    )
    def create_index_policy(self):
        form = FilteredIndexPolicyForm(
            self.request.POST,
            policy_service=self.policy_service,
            organization_id=self.organization.id,
        )
        if not form.validate():
            return self.default_response(create_form=form)

        document = form.validated_document
        policy = self.policy_service.create_policy(
            self.organization.id,
            document["name"],
            document["mode"],
            self.request.user,
            description=document["description"],
            rules=document["rules"],
        )
        self.organization.record_event(
            tag=EventTag.Organization.IndexPolicyCreate,
            request=self.request,
            additional={
                "policy_name": policy.name,
                "policy_public_id": policy.public_id,
                "created_by_user_id": str(self.request.user.id),
            },
        )
        self.request.session.flash(
            f"Created index policy {policy.name!r}", queue="success"
        )
        return _list_redirect(self.organization, self.request)

    @view_config(
        request_method="POST",
        request_param=ImportFilteredIndexPolicyForm.__params__,
    )
    def import_index_policy(self):
        form = ImportFilteredIndexPolicyForm(
            self.request.POST,
            policy_service=self.policy_service,
            organization_id=self.organization.id,
        )
        if not form.validate():
            return self.default_response(import_form=form)

        policy = self.policy_service.import_policy(
            self.organization.id, self.request.user, form.raw_document
        )
        self.organization.record_event(
            tag=EventTag.Organization.IndexPolicyImport,
            request=self.request,
            additional={
                "policy_name": policy.name,
                "policy_public_id": policy.public_id,
            },
        )
        self.request.session.flash(
            f"Imported index policy {policy.name!r}", queue="success"
        )
        return _list_redirect(self.organization, self.request)


@view_defaults(
    route_name="manage.organization.index_policies.edit",
    context=Organization,
    renderer="warehouse:templates/manage/organization/index_policies/edit.html",
    uses_session=True,
    require_active_organization=True,
    require_csrf=True,
    require_methods=False,
    permission=Permissions.OrganizationsIndexPoliciesManage,
    has_translations=True,
    require_reauth=True,
)
class ManageOrganizationIndexPolicyEditViews:
    def __init__(self, organization, request):
        self.organization = organization
        self.request = request
        self.policy_service = request.find_service(
            IFilteredIndexPolicyService, context=None
        )
        _ensure_entitled(organization, request)
        self.policy = self._get_policy_or_404()

    def _get_policy_or_404(self):
        policy = self.policy_service.get_policy_by_public_id(
            self.request.matchdict["policy_id"]
        )
        if policy is None or policy.organization_id != self.organization.id:
            raise HTTPNotFound
        return policy

    def default_response(self, *, form=None):
        return {
            "organization": self.organization,
            "policy": self.policy,
            "form": form
            or FilteredIndexPolicyForm.from_policy(
                self.policy,
                policy_service=self.policy_service,
                organization_id=self.organization.id,
                policy_id=self.policy.id,
            ),
        }

    @view_config(request_method="GET", permission=Permissions.OrganizationsRead)
    def edit_index_policy(self):
        return self.default_response()

    @view_config(
        request_method="POST", request_param=FilteredIndexPolicyForm.__params__
    )
    def save_index_policy(self):
        form = FilteredIndexPolicyForm(
            self.request.POST,
            policy_service=self.policy_service,
            organization_id=self.organization.id,
            policy_id=self.policy.id,
        )
        if not form.validate():
            return self.default_response(form=form)

        document = form.validated_document
        self.policy_service.update_policy(
            self.policy.id,
            name=document["name"],
            description=document["description"],
            mode=document["mode"],
            rules=document["rules"],
        )
        self.organization.record_event(
            tag=EventTag.Organization.IndexPolicyEdit,
            request=self.request,
            additional={
                "policy_name": self.policy.name,
                "policy_public_id": self.policy.public_id,
            },
        )
        self.request.session.flash("Index policy updated", queue="success")
        return _list_redirect(self.organization, self.request)

    @view_config(request_method="POST", request_param=["confirm_policy_name"])
    def delete_index_policy(self):
        form = DeleteFilteredIndexPolicyForm(
            self.request.POST, policy_name=self.policy.name
        )
        if not form.validate():
            self.request.session.flash(
                "Could not delete policy - names do not match.", queue="error"
            )
            return HTTPSeeOther(self.request.path)

        policy_name = self.policy.name
        self.organization.record_event(
            tag=EventTag.Organization.IndexPolicyDelete,
            request=self.request,
            additional={
                "policy_name": policy_name,
                "deleted_by_user_id": str(self.request.user.id),
            },
        )
        self.policy_service.delete_policy(self.policy.id)
        self.request.session.flash(
            f"Deleted index policy {policy_name!r}", queue="success"
        )
        return _list_redirect(self.organization, self.request)


@view_config(
    route_name="manage.organization.index_policies.export",
    context=Organization,
    request_method="GET",
    uses_session=True,
    require_active_organization=True,
    permission=Permissions.OrganizationsRead,
    has_translations=True,
)
def export_index_policy(organization, request):
    _ensure_entitled(organization, request)
    policy = request.find_service(
        IFilteredIndexPolicyService, context=None
    ).get_policy_by_public_id(request.matchdict["policy_id"])
    if policy is None or policy.organization_id != organization.id:
        raise HTTPNotFound

    document = request.find_service(
        IFilteredIndexPolicyService, context=None
    ).export_policy(policy.id)
    response = Response(
        body=json.dumps(document, indent=2).encode("utf-8"),
        content_type="application/json",
    )
    response.headers["Content-Disposition"] = (
        f'attachment; filename="{policy.normalized_name}-policy.json"'
    )
    return response
