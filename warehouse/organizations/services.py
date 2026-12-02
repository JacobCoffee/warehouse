# SPDX-License-Identifier: Apache-2.0

import datetime

from packaging.utils import canonicalize_name
from psycopg.errors import UniqueViolation
from sqlalchemy import delete, func, literal, or_, orm, select
from sqlalchemy.exc import NoResultFound
from zope.interface import implementer

from warehouse.accounts.models import TermsOfServiceEngagement, User
from warehouse.email import (
    send_namespace_request_approved_email,
    send_namespace_request_declined_email,
    send_new_organization_approved_email,
    send_new_organization_declined_email,
    send_new_organization_moreinformationneeded_email,
)
from warehouse.events.tags import EventTag
from warehouse.observations.models import ObservationKind
from warehouse.organizations.interfaces import IOrganizationService
from warehouse.organizations.models import (
    Namespace,
    NamespaceApplication,
    NamespaceApplicationStatus,
    NamespaceGrant,
    NamespaceStatus,
    NamespaceStripeSubscription,
    Organization,
    OrganizationApplication,
    OrganizationApplicationStatus,
    OrganizationInvitation,
    OrganizationInvitationStatus,
    OrganizationNameCatalog,
    OrganizationProject,
    OrganizationRole,
    OrganizationRoleType,
    OrganizationStripeCustomer,
    OrganizationStripeSubscription,
    OrganizationTermsOfServiceEngagement,
    OrganizationType,
    Team,
    TeamProjectRole,
    TeamRole,
    covered_by_namespace,
    namespace_covers,
)
from warehouse.subscriptions.models import StripeSubscription, StripeSubscriptionItem

NAME_FIELD = "name"


class NamespaceConflictError(Exception):
    """Raised when a namespace reservation overlaps an existing one, or when a
    grant deletion would strand a namespace without an owner."""


@implementer(IOrganizationService)
class DatabaseOrganizationService:
    def __init__(self, db_session):
        self.db = db_session

    def get_organization(self, organization_id):
        """
        Return the organization object that represents the given organizationid,
        or None if there is no organization for that ID.
        """
        return self.db.get(Organization, organization_id)

    def get_organization_application(self, organization_application_id):
        """
        Return the organization application object that represents the given
        organization_application_id, or None if there is no application for that ID.
        """
        return self.db.get(OrganizationApplication, organization_application_id)

    def get_organization_by_name(self, name):
        """
        Return the organization object corresponding with the given organization name,
        or None if there is no organization with that name.
        """
        organization_id = self.find_organizationid(name)
        return (
            None if organization_id is None else self.get_organization(organization_id)
        )

    def get_organization_applications_by_name(
        self, name, submitted_by=None, undecided=False
    ):
        """
        Return the organization object corresponding with the given organization name,
        or None if there is no organization with that name.
        """
        normalized_name = func.normalize_pep426_name(name)
        query = self.db.query(OrganizationApplication).filter(
            OrganizationApplication.normalized_name == normalized_name
        )
        if submitted_by is not None:
            query = query.filter(OrganizationApplication.submitted_by == submitted_by)
        if undecided is True:
            query = query.filter(
                OrganizationApplication.status
                == (OrganizationApplicationStatus.Submitted)
            )
        return query.order_by(OrganizationApplication.normalized_name).all()

    def find_organizationid(self, name):
        """
        Find the unique organization identifier for the given normalized name or None
        if there is no organization with the given name.
        """
        normalized_name = func.normalize_pep426_name(name)
        try:
            (organization_id,) = (
                self.db.query(OrganizationNameCatalog.organization_id)
                .filter(OrganizationNameCatalog.normalized_name == normalized_name)
                .one()
            )
        except NoResultFound:
            return None

        return organization_id

    def get_organizations(self):
        """
        Return a list of all organization objects, or None if there are none.
        """
        return self.db.scalars(select(Organization).order_by(Organization.name)).all()

    def get_organizations_by_user(self, user_id):
        """
        Return a list of all organization objects associated with a given user id.
        """
        return (
            self.db.query(Organization)
            .join(OrganizationRole, OrganizationRole.organization_id == Organization.id)
            .filter(OrganizationRole.user_id == user_id)
            .order_by(Organization.name)
            .all()
        )

    def add_organization_application(
        self,
        name,
        display_name,
        orgtype,
        link_url,
        description,
        usage,
        membership_size,
        submitted_by,
    ):
        """
        Accepts organization application details, creates an OrganizationApplication
        with those attributes.
        """
        organization_application = OrganizationApplication(
            name=name,
            display_name=display_name,
            orgtype=orgtype,
            link_url=link_url,
            description=description,
            usage=usage,
            membership_size=membership_size,
            submitted_by=submitted_by,
        )
        self.db.add(organization_application)

        return organization_application

    def approve_organization_application(self, organization_application_id, request):
        """
        Performs operations necessary to approve an OrganizationApplication
        """
        organization_application = self.get_organization_application(
            organization_application_id
        )

        organization = Organization(
            name=organization_application.name,
            display_name=organization_application.display_name,
            orgtype=organization_application.orgtype,
            link_url=organization_application.link_url,
            description=organization_application.description,
            is_active=True,
        )
        self.db.add(organization)
        organization.record_event(
            tag=EventTag.Organization.OrganizationCreate,
            request=request,
            additional={
                "created_by_user_id": str(organization_application.submitted_by.id),
                "redact_ip": True,
            },
        )
        self.db.flush()  # generate organization.id # ast-grep-ignore: db-flush

        organization_application.status = OrganizationApplicationStatus.Approved
        organization_application.organization = organization

        self.add_catalog_entry(organization.id)
        organization.record_event(
            tag=EventTag.Organization.CatalogEntryAdd,
            request=request,
            additional={
                "submitted_by_user_id": str(organization_application.submitted_by.id),
                "redact_ip": True,
            },
        )

        self.add_organization_role(
            organization.id,
            organization_application.submitted_by.id,
            OrganizationRoleType.Owner,
        )
        organization.record_event(
            tag=EventTag.Organization.OrganizationRoleAdd,
            request=request,
            additional={
                "submitted_by_user_id": str(organization_application.submitted_by.id),
                "role_name": "Owner",
                "target_user_id": str(organization_application.submitted_by.id),
                "redact_ip": True,
            },
        )
        organization_application.submitted_by.record_event(
            tag=EventTag.Account.OrganizationRoleAdd,
            request=request,
            additional={
                "submitted_by_user_id": str(organization_application.submitted_by.id),
                "organization_name": organization.name,
                "role_name": "Owner",
                "redact_ip": True,
            },
        )
        organization.record_event(
            tag=EventTag.Organization.OrganizationApprove,
            request=request,
            additional={"approved_by_user_id": str(request.user.id)},
        )

        message = request.params.get("message", "")
        send_new_organization_approved_email(
            request,
            organization_application.submitted_by,
            organization_name=organization.name,
            message=message,
        )

        for competing_application in self.get_organization_applications_by_name(
            organization_application.name, undecided=True
        ):
            self.decline_organization_application(competing_application.id, request)

        return organization

    def defer_organization_application(self, organization_application_id, request):
        """
        Performs operations necessary to defer an OrganizationApplication
        """
        organization_application = self.get_organization_application(
            organization_application_id
        )
        organization_application.status = OrganizationApplicationStatus.Deferred

        return organization_application

    def request_more_information(self, organization_application_id, request):
        """
        Performs operations necessary to request more information of an
        OrganizationApplication
        """
        organization_application = self.get_organization_application(
            organization_application_id
        )
        organization_application.status = (
            OrganizationApplicationStatus.MoreInformationNeeded
        )

        message = request.params.get("message", "")

        if not message:
            raise ValueError

        organization_application.record_observation(
            request=request,
            actor=request.user,
            summary="Organization request needs more information",
            kind=ObservationKind.InformationRequest,
            payload={"message": message},
        )
        send_new_organization_moreinformationneeded_email(
            request,
            organization_application.submitted_by,
            organization_name=organization_application.name,
            organization_application_id=organization_application.id,
            message=message,
        )

        return organization_application

    def decline_organization_application(self, organization_application_id, request):
        """
        Performs operations necessary to decline an OrganizationApplication
        """
        organization_application = self.get_organization_application(
            organization_application_id
        )
        organization_application.status = OrganizationApplicationStatus.Declined

        message = request.params.get("message", "")
        send_new_organization_declined_email(
            request,
            organization_application.submitted_by,
            organization_name=organization_application.name,
            message=message,
        )

        return organization_application

    def add_catalog_entry(self, organization_id):
        """
        Adds the organization name to the organization name catalog
        """
        organization = self.get_organization(organization_id)
        catalog_entry = OrganizationNameCatalog(
            normalized_name=organization.normalized_name,
            organization_id=organization.id,
        )

        try:
            # Check if this organization name has already been used
            catalog_entry = (
                self.db.query(OrganizationNameCatalog)
                .filter(
                    OrganizationNameCatalog.normalized_name
                    == organization.normalized_name,
                )
                .one()
            )
            if catalog_entry.organization_id != organization.id:
                raise ValueError(
                    f'Organization name "{organization.normalized_name}" has been used'
                )
        except NoResultFound:
            self.db.add(catalog_entry)

        return catalog_entry

    def get_organization_role(self, organization_role_id):
        """
        Return the org role object that represents the given org role id,
        or None if there is no organization role for that ID.
        """
        return self.db.get(OrganizationRole, organization_role_id)

    def get_organization_role_by_user(self, organization_id, user_id):
        """
        Gets an organization role for a specified org and user
        """
        try:
            organization_role = (
                self.db.query(OrganizationRole)
                .filter(
                    OrganizationRole.organization_id == organization_id,
                    OrganizationRole.user_id == user_id,
                )
                .one()
            )
        except NoResultFound:
            return None

        return organization_role

    def get_organization_roles(self, organization_id):
        """
        Gets a list of organization roles for a specified org
        """
        return (
            self.db.query(OrganizationRole)
            .join(User)
            .filter(OrganizationRole.organization_id == organization_id)
            .all()
        )

    def add_organization_role(self, organization_id, user_id, role_name):
        """
        Adds an organization role for the specified org and user
        """
        role = OrganizationRole(
            organization_id=organization_id,
            user_id=user_id,
            role_name=role_name,
        )

        self.db.add(role)

        return role

    def delete_organization_role(self, organization_role_id):
        """
        Delete an organization role for a specified organization role id
        """
        role = self.get_organization_role(organization_role_id)

        for team_role in self.get_organization_team_roles_by_user(
            role.organization.id, role.user_id
        ):
            self.db.delete(team_role)

        self.db.delete(role)

    def get_organization_invite(self, organization_invite_id):
        """
        Return the org invite object that represents the given org invite id,
        or None if there is no organization invite for that ID.
        """
        return self.db.get(OrganizationInvitation, organization_invite_id)

    def get_organization_invite_by_user(self, organization_id, user_id):
        """
        Gets an organization invite for a specified org and user
        """
        try:
            organization_invite = (
                self.db.query(OrganizationInvitation)
                .filter(
                    OrganizationInvitation.organization_id == organization_id,
                    OrganizationInvitation.user_id == user_id,
                )
                .one()
            )
        except NoResultFound:
            return None

        return organization_invite

    def get_organization_invites(self, organization_id):
        """
        Gets a list of organization invites for a specified org
        """
        return (
            self.db.query(OrganizationInvitation)
            .join(User)
            .filter(OrganizationInvitation.organization_id == organization_id)
            .all()
        )

    def get_organization_invites_by_user(self, user_id):
        """
        Gets a list of organization invites for a specified user
        """
        return (
            self.db.query(OrganizationInvitation)
            .filter(
                OrganizationInvitation.invite_status
                == OrganizationInvitationStatus.Pending,
                OrganizationInvitation.user_id == user_id,
            )
            .all()
        )

    def add_organization_invite(self, organization_id, user_id, invite_token):
        """
        Adds an organization invitation for the specified user and org
        """
        # organization = self.get_organization(organization_id)
        organization_invite = OrganizationInvitation(
            organization_id=organization_id,
            user_id=user_id,
            token=invite_token,
            invite_status=OrganizationInvitationStatus.Pending,
        )

        self.db.add(organization_invite)

        return organization_invite

    def delete_organization_invite(self, organization_invite_id):
        """
        Delete an organization invite for the specified org invite id
        """
        organization_invite = self.get_organization_invite(organization_invite_id)

        self.db.delete(organization_invite)

    def delete_organization(self, organization_id):
        """
        Delete an organization for the specified organization id
        """
        organization = self.get_organization(organization_id)

        # Delete invitations
        self.db.query(OrganizationInvitation).filter_by(
            organization=organization
        ).delete()
        # Null out organization id for all name catalog entries
        self.db.query(OrganizationNameCatalog).filter(
            OrganizationNameCatalog.organization_id == organization_id
        ).update({OrganizationNameCatalog.organization_id: None})
        # Delete projects
        self.db.query(OrganizationProject).filter_by(organization=organization).delete()
        # Delete roles
        self.db.query(OrganizationRole).filter_by(organization=organization).delete()
        # Delete billing data if it exists
        if organization.subscriptions:
            for subscription in organization.subscriptions:
                # Delete subscription items
                self.db.query(StripeSubscriptionItem).filter_by(
                    subscription=subscription
                ).delete()
                # Delete link to organization
                self.db.query(OrganizationStripeSubscription).filter_by(
                    subscription=subscription
                ).delete()
                # Delete customer link to organization
                self.db.query(OrganizationStripeCustomer).filter_by(
                    organization=organization
                ).delete()
                # Delete subscription object
                self.db.query(StripeSubscription).filter(
                    StripeSubscription.id == subscription.id
                ).delete()
        # Release namespaces this organization owns, so they don't linger as
        # ownerless reservations that block everyone (the add-on subscriptions
        # are canceled by the caller). Delegated grants on other orgs' namespaces
        # cascade away when this org is deleted.
        for grant in list(organization.namespace_grants):
            if grant.is_owner:
                self.db.delete(grant.namespace)
        # Delete teams (and related data)
        self.delete_teams_by_organization(organization_id)
        # Delete organization
        self.db.delete(organization)

    def rename_organization(self, organization_id, name):
        """
        Performs operations necessary to rename an Organization
        """
        organization = self.get_organization(organization_id)
        organization.name = name

        try:
            self.db.flush()  # organization.normalized_name  # ast-grep-ignore: db-flush
            self.add_catalog_entry(organization_id)
        except UniqueViolation:
            raise ValueError(f'Organization name "{name}" has been used')

        return organization

    def update_organization(self, organization_id, **changes):
        """
        Accepts a organization object and attempts to update an organization with those
        attributes
        """
        organization = self.get_organization(organization_id)
        for attr, value in changes.items():
            if attr == NAME_FIELD:
                # Call rename function to ensure name catalag entry is added
                self.rename_organization(organization_id, value)
            setattr(organization, attr, value)

        return organization

    def get_organization_project(self, organization_id, project_id):
        """
        Return the organization project object that represents the given
        organization project id or None
        """
        return (
            self.db.query(OrganizationProject)
            .filter(
                OrganizationProject.organization_id == organization_id,
                OrganizationProject.project_id == project_id,
            )
            .first()
        )

    def add_organization_project(self, organization_id, project_id):
        """
        Adds an association between the specified organization and project
        """
        organization_project = OrganizationProject(
            organization_id=organization_id,
            project_id=project_id,
        )

        self.db.add(organization_project)
        self.db.flush()  # generate server ids  # ast-grep-ignore: db-flush

        # Mark Organization as dirty, so purges will happen
        orm.attributes.flag_dirty(organization_project.organization)

        return organization_project

    def delete_organization_project(self, organization_id, project_id):
        """
        Delete association between specified organization and project,
        including team project roles and OIDC publisher associations
        that were scoped to the departing organization.

        """
        organization_project = self.get_organization_project(
            organization_id, project_id
        )

        # Delete team project roles for teams belonging to the departing org.
        self.db.execute(
            delete(TeamProjectRole).where(
                TeamProjectRole.project_id == project_id,
                TeamProjectRole.team_id.in_(
                    select(Team.id).where(Team.organization_id == organization_id)
                ),
            )
        )

        # Delete OIDC publisher associations for this project.
        # TODO: Import here to avoid circular import:
        #  organizations.services -> oidc.models._core -> packaging.models
        #    -> organizations.models -> organizations.services
        #  Figure out circular imports and move to top of module,
        #  or better, cascade https://github.com/pypi/warehouse/issues/19748
        from warehouse.oidc.models._core import OIDCPublisherProjectAssociation  # noqa: PLC0415,I001

        self.db.execute(
            delete(OIDCPublisherProjectAssociation).where(
                OIDCPublisherProjectAssociation.project_id == project_id,
            )
        )

        self.db.delete(organization_project)

    def get_namespace(self, namespace_id):
        """
        Return the namespace for the given id, or None.
        """
        return self.db.get(Namespace, namespace_id)

    def get_namespace_by_name(self, name):
        """
        Return the namespace whose normalized name matches ``name``, or None.
        """
        return self.db.scalars(
            select(Namespace).where(
                Namespace.normalized_name == canonicalize_name(name)
            )
        ).first()

    def find_covering_namespace(self, normalized_name):
        """
        Return the namespace that covers ``normalized_name`` at a
        hyphen-component boundary (``foo`` covers ``foo`` and ``foo-bar`` but
        not ``foobar``), or None. Non-overlap of namespaces guarantees at most
        one match.
        """
        return self.db.scalars(
            select(Namespace).where(
                namespace_covers(Namespace.normalized_name, normalized_name)
            )
        ).first()

    def find_covering_namespace_application(self, normalized_name):
        """
        Return a *pending* namespace application whose prefix would cover
        ``normalized_name`` at a hyphen-component boundary, or None. Used to
        surface "a request is in flight" before any namespace is reserved.
        """
        return self.db.scalars(
            select(NamespaceApplication)
            .where(
                NamespaceApplication.status == NamespaceApplicationStatus.Submitted,
                namespace_covers(NamespaceApplication.normalized_name, normalized_name),
            )
            .order_by(NamespaceApplication.normalized_name)
        ).first()

    def namespace_covered_projects_query(self, namespace):
        """
        Return an ORM ``Query`` of projects covered by the namespace, ordered by
        name. Suitable for pagination (it does not load rows).
        """
        from warehouse.packaging.models import Project  # noqa: PLC0415

        prefix = namespace.normalized_name
        return (
            self.db.query(Project)
            .filter(covered_by_namespace(Project.normalized_name, prefix))
            .order_by(Project.normalized_name)
        )

    def namespace_authorized_project_ids(self, namespace):
        """
        Return the set of project ids that are *authorized* under the namespace
        (owned by an organization holding a grant on it).
        """
        return set(
            self.db.scalars(
                select(OrganizationProject.project_id)
                .join(
                    NamespaceGrant,
                    NamespaceGrant.organization_id
                    == OrganizationProject.organization_id,
                )
                .where(NamespaceGrant.namespace_id == namespace.id)
            ).all()
        )

    def namespace_coverage_counts(self, namespace):
        """
        Return ``(authorized_count, unauthorized_count)`` for the namespace using
        COUNT queries (cheap; does not load project rows).
        """

        covered = self.namespace_covered_projects_query(namespace).subquery()
        total = self.db.scalar(select(func.count()).select_from(covered)) or 0
        authorized = (
            self.db.scalar(
                select(func.count(func.distinct(OrganizationProject.project_id)))
                .join(
                    NamespaceGrant,
                    NamespaceGrant.organization_id
                    == OrganizationProject.organization_id,
                )
                .where(
                    NamespaceGrant.namespace_id == namespace.id,
                    OrganizationProject.project_id.in_(select(covered.c.id)),
                )
            )
            or 0
        )
        return authorized, total - authorized

    def add_namespace(
        self, name, *, is_open=False, is_manual=False, status=NamespaceStatus.Active
    ):
        """
        Reserve a new namespace prefix. Raises ``NamespaceConflictError`` if it
        overlaps any existing namespace (PEP 752: namespaces must not overlap).
        """
        # Serialize namespace creation so two concurrent reservations of
        # overlapping prefixes (e.g. ``foo`` and ``foo-bar``) can't both pass the
        # read-side overlap check and commit. Admin-only path, so contention is nil.
        self.db.execute(select(func.pg_advisory_xact_lock(literal(752))))
        normalized = canonicalize_name(name)
        conflict = self.db.scalars(
            select(Namespace).where(
                or_(
                    # an existing namespace sits at or under the candidate
                    covered_by_namespace(Namespace.normalized_name, normalized),
                    # the candidate sits at or under an existing namespace
                    namespace_covers(Namespace.normalized_name, normalized),
                )
            )
        ).first()
        if conflict is not None:
            raise NamespaceConflictError(
                f"Namespace {name!r} overlaps existing namespace "
                f"{conflict.normalized_name!r}"
            )
        namespace = Namespace(
            name=name, is_open=is_open, is_manual=is_manual, status=status
        )
        self.db.add(namespace)
        self.db.flush()  # generate id + normalized_name  # ast-grep-ignore: db-flush
        return namespace

    def activate_namespace(self, namespace_id):
        """
        Mark a namespace ``active`` (upfront payment cleared, or admin manual
        activation). ``active`` is the only status the PEP 752 gate enforces.
        """
        namespace = self.get_namespace(namespace_id)
        namespace.status = NamespaceStatus.Active
        namespace.status_changed = func.now()
        return namespace

    def freeze_namespace(self, namespace_id):
        """
        Mark a namespace ``frozen`` (billing lapsed): the name stays reserved
        but the gate no longer enforces it, until the release job frees it.
        """
        namespace = self.get_namespace(namespace_id)
        namespace.status = NamespaceStatus.Frozen
        namespace.status_changed = func.now()
        return namespace

    def attach_namespace_subscription(self, namespace_id, subscription_id):
        """
        Link a namespace to the dedicated add-on Stripe subscription that funds
        it (separate from the organization's seat subscription).
        """
        link = NamespaceStripeSubscription(
            namespace_id=namespace_id, subscription_id=subscription_id
        )
        self.db.add(link)
        self.db.flush()  # generate server id  # ast-grep-ignore: db-flush
        return link

    def get_namespace_by_subscription(self, subscription_id):
        """
        Return the namespace funded by the given Stripe subscription (db id), or
        None - used by the billing webhook to drive the namespace lifecycle.
        """
        return self.db.scalars(
            select(Namespace)
            .join(
                NamespaceStripeSubscription,
                NamespaceStripeSubscription.namespace_id == Namespace.id,
            )
            .where(NamespaceStripeSubscription.subscription_id == subscription_id)
        ).first()

    def delete_namespace(self, namespace_id):
        """
        Delete a namespace and (via cascade) all of its grants.
        """
        self.db.delete(self.get_namespace(namespace_id))
        self.db.flush()  # cascade-delete grants now  # ast-grep-ignore: db-flush

    def get_namespace_grant(self, grant_id):
        """
        Return the namespace grant for the given id, or None.
        """
        return self.db.get(NamespaceGrant, grant_id)

    def add_namespace_grant(self, namespace_id, organization_id, *, is_owner=False):
        """
        Grant an organization a claim on a namespace.
        """
        grant = NamespaceGrant(
            namespace_id=namespace_id,
            organization_id=organization_id,
            is_owner=is_owner,
        )
        self.db.add(grant)
        self.db.flush()  # generate server id  # ast-grep-ignore: db-flush
        return grant

    def delete_namespace_grant(self, grant_id):
        """
        Delete a namespace grant. Refuses to delete the last owner grant (which
        would leave the namespace's reserving organization ambiguous); delete
        the namespace itself in that case.
        """
        grant = self.get_namespace_grant(grant_id)
        if grant.is_owner:
            other_owners = self.db.scalar(
                select(func.count())
                .select_from(NamespaceGrant)
                .where(
                    NamespaceGrant.namespace_id == grant.namespace_id,
                    NamespaceGrant.is_owner.is_(True),
                    NamespaceGrant.id != grant.id,
                )
            )
            if not other_owners:
                raise NamespaceConflictError(
                    "Cannot delete the last owner grant; delete the namespace instead."
                )
        self.db.delete(grant)
        self.db.flush()  # expunge from identity map  # ast-grep-ignore: db-flush

    def get_organization_namespace_grants(self, organization_id):
        """
        Return all namespace grants held by the given organization.
        """
        return self.db.scalars(
            select(NamespaceGrant).where(
                NamespaceGrant.organization_id == organization_id
            )
        ).all()

    def add_namespace_application(
        self, name, organization_id, submitted_by, *, is_open=False, message=""
    ):
        """
        Submit a request for an organization to reserve a namespace.
        """
        application = NamespaceApplication(
            name=name,
            organization_id=organization_id,
            submitted_by=submitted_by,
            is_open=is_open,
            message=message,
        )
        self.db.add(application)
        self.db.flush()  # generate server id  # ast-grep-ignore: db-flush
        return application

    def get_namespace_application(self, namespace_application_id):
        """
        Return the namespace application for the given id, or None.
        """
        return self.db.get(NamespaceApplication, namespace_application_id)

    def get_namespace_applications(self, *, status=None):
        """
        Return namespace applications, optionally filtered by status, newest first.
        """
        query = select(NamespaceApplication)
        if status is not None:
            query = query.where(NamespaceApplication.status == status)
        return (
            self.db.scalars(query.order_by(NamespaceApplication.submitted.desc()))
            .unique()
            .all()
        )

    def get_organization_namespace_applications(self, organization_id):
        """
        Return all namespace applications submitted for the given organization.
        """
        return (
            self.db.scalars(
                select(NamespaceApplication)
                .where(NamespaceApplication.organization_id == organization_id)
                .order_by(NamespaceApplication.submitted.desc())
            )
            .unique()
            .all()
        )

    def approve_namespace_application(
        self, namespace_application_id, request, *, is_manual=False
    ):
        """
        Approve a namespace application: create the namespace + owner grant for
        the requesting organization, mark the application approved, and notify
        the submitter. Propagates ``NamespaceConflictError`` on overlap.
        """
        application = self.get_namespace_application(namespace_application_id)

        # Approval != reservation: community orgs and comped reservations activate
        # immediately (free); billable company reservations land in pending_billing
        # and do not enforce until paid.
        if is_manual or application.organization.orgtype == OrganizationType.Community:
            status = NamespaceStatus.Active
        else:
            status = NamespaceStatus.PendingBilling

        namespace = self.add_namespace(
            application.name,
            is_open=application.is_open,
            is_manual=is_manual,
            status=status,
        )
        self.add_namespace_grant(
            namespace.id, application.organization_id, is_owner=True
        )
        application.status = NamespaceApplicationStatus.Approved

        send_namespace_request_approved_email(
            request,
            application.submitted_by,
            organization_name=application.organization.name,
            namespace=namespace.normalized_name,
            message=request.params.get("message", ""),
        )
        return namespace

    def decline_namespace_application(self, namespace_application_id, request):
        """
        Decline a namespace application and notify the submitter.
        """
        application = self.get_namespace_application(namespace_application_id)
        application.status = NamespaceApplicationStatus.Declined

        send_namespace_request_declined_email(
            request,
            application.submitted_by,
            organization_name=application.organization.name,
            namespace=application.normalized_name,
            message=request.params.get("message", ""),
        )
        return application

    def record_tos_engagement(
        self,
        organization_id,
        revision: str,
        engagement: TermsOfServiceEngagement,
    ) -> None:
        """
        Add a record of end user being flashed about, notified of, viewing, or agreeing
        to a terms of service change on behalf of an organization.
        """
        if not isinstance(engagement, TermsOfServiceEngagement):
            raise ValueError(f"{engagement} is not a TermsOfServiceEngagement")
        self.db.add(
            OrganizationTermsOfServiceEngagement(
                organization_id=organization_id,
                revision=revision,
                created=datetime.datetime.now(datetime.UTC),
                engagement=engagement,
            )
        )

    def get_organization_subscription(self, organization_id, subscription_id):
        """
        Return the organization subscription object that represents the given
        organization subscription id or None
        """
        return (
            self.db.query(OrganizationStripeSubscription)
            .filter(
                OrganizationStripeSubscription.organization_id == organization_id,
                OrganizationStripeSubscription.subscription_id == subscription_id,
            )
            .first()
        )

    def add_organization_subscription(self, organization_id, subscription_id):
        """
        Adds an association between the specified organization and subscription
        """
        organization_subscription = OrganizationStripeSubscription(
            organization_id=organization_id,
            subscription_id=subscription_id,
        )

        self.db.add(organization_subscription)

        return organization_subscription

    def delete_organization_subscription(self, organization_id, subscription_id):
        """
        Delete association between specified organization and subscription
        """
        organization_subscription = self.get_organization_subscription(
            organization_id, subscription_id
        )

        self.db.delete(organization_subscription)

    def get_organization_stripe_customer(self, organization_id):
        """
        Return the organization stripe customer object that is
        associated to the given organization id or None
        """
        return (
            self.db.query(OrganizationStripeCustomer)
            .filter(
                OrganizationStripeCustomer.organization_id == organization_id,
            )
            .first()
        )

    def add_organization_stripe_customer(self, organization_id, stripe_customer_id):
        """
        Adds an association between the specified organization and customer
        """
        organization_stripe_customer = OrganizationStripeCustomer(
            organization_id=organization_id,
            stripe_customer_id=stripe_customer_id,
        )

        self.db.add(organization_stripe_customer)

        return organization_stripe_customer

    def get_teams_by_organization(self, organization_id):
        """
        Return a list of all team objects for the specified organization,
        or None if there are none.
        """
        return (
            self.db.execute(select(Team).where(Team.organization_id == organization_id))
            .scalars()
            .all()
        )

    def get_team(self, team_id):
        """
        Return a team object for the specified identifier,
        """
        return self.db.get(Team, team_id)

    def find_teamid(self, organization_id, team_name):
        """
        Find the unique team identifier for the given organization and
        team name or None if there is no such team.
        """
        normalized_name = func.normalize_team_name(team_name)
        try:
            (team_id,) = (
                self.db.query(Team.id)
                .filter(
                    Team.organization_id == organization_id,
                    Team.normalized_name == normalized_name,
                )
                .one()
            )
        except NoResultFound:
            return None

        return team_id

    def get_teams_by_user(self, user_id):
        """
        Return a list of all team objects associated with a given user id.
        """
        return (
            self.db.query(Team)
            .join(TeamRole, TeamRole.team_id == Team.id)
            .filter(TeamRole.user_id == user_id)
            .order_by(Team.name)
            .all()
        )

    def get_organization_team_roles_by_user(self, organization_id, user_id):
        return (
            self.db.query(TeamRole)
            .join(Team, Team.id == TeamRole.team_id)
            .filter(
                TeamRole.user_id == user_id, Team.organization_id == organization_id
            )
            .all()
        )

    def add_team(self, organization_id, name):
        """
        Attempts to create a team with the specified name in an organization
        """
        team = Team(
            name=name,
            organization_id=organization_id,
        )
        self.db.add(team)

        return team

    def rename_team(self, team_id, name):
        """
        Performs operations necessary to rename a Team
        """
        team = self.get_team(team_id)

        team.name = name

        return team

    def delete_team(self, team_id):
        """
        Delete team for the specified team id and all associated objects
        """
        team = self.get_team(team_id)
        # Delete team members
        self.db.execute(delete(TeamRole).filter_by(team=team))
        # Delete projects
        self.db.execute(delete(TeamProjectRole).filter_by(team=team))
        # Delete team
        self.db.execute(delete(Team).where(Team.id == team_id))

    def delete_teams_by_organization(self, organization_id):
        """
        Delete all teams for the specified organization id
        """
        teams = self.get_teams_by_organization(organization_id)
        for team in teams:
            self.delete_team(team.id)

    def get_team_role(self, team_role_id):
        """
        Return the team role object that represents the given team role id,
        """
        return self.db.get(TeamRole, team_role_id)

    def get_team_roles(self, team_id):
        """
        Gets a list of organization roles for a specified org
        """
        return (
            self.db.query(TeamRole).join(User).filter(TeamRole.team_id == team_id).all()
        )

    def add_team_role(self, team_id, user_id, role_name):
        """
        Add the team role object to a team for a specified team id and user id
        """
        member = TeamRole(
            team_id=team_id,
            user_id=user_id,
            role_name=role_name,
        )

        self.db.add(member)

        return member

    def delete_team_role(self, team_role_id):
        """
        Remove the team role for a specified team id and user id
        """
        member = self.get_team_role(team_role_id)

        self.db.delete(member)

    def get_team_project_role(self, team_project_role_id):
        """
        Return the team project role object that
        represents the given team project role id,
        """
        return self.db.get(TeamProjectRole, team_project_role_id)

    def add_team_project_role(self, team_id, project_id, role_name):
        """
        Adds a team project role for the specified team and project
        """
        team_project_role = TeamProjectRole(
            team_id=team_id,
            project_id=project_id,
            role_name=role_name,
        )

        self.db.add(team_project_role)

        return team_project_role

    def delete_team_project_role(self, team_project_role_id):
        """
        Remove a team project role for a specified team project role id
        """
        team_project_role = self.get_team_project_role(team_project_role_id)

        self.db.delete(team_project_role)


def database_organization_factory(context, request):
    return DatabaseOrganizationService(request.db)
