# SPDX-License-Identifier: Apache-2.0

from zope.interface import Interface


class IOrganizationService(Interface):
    def get_organization(organization_id):
        """
        Return the organization object that represents the given organizationid, or None
        if there is no organization for that ID.
        """

    def get_organization_by_name(name):
        """
        Return the organization object corresponding with the given organization name,
        or None if there is no organization with that name.
        """

    def get_organization_application(organization_application_id):
        """
        Return the organization application object that represents the given
        organization_application_id, or None if there is no organization application
        for that ID.
        """

    def get_organization_applications_by_name(name):
        """
        Return any organization application object that represents the given name
        """

    def find_organizationid(name):
        """
        Find the unique organization identifier for the given name or None if there
        is no organization with the given name.
        """

    def get_organizations():
        """
        Return a list of all organization objects, or None if there are none.
        """

    def get_organizations_by_user(user_id):
        """
        Return a list of all organization objects associated with a given user id.
        """

    def approve_organization_application(organization_application_id, request):
        """
        Performs operations necessary to approve an organization
        """

    def decline_organization_application(organization_application_id, request):
        """
        Performs operations necessary to reject approval of an organization
        """

    def add_organization_application(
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
        Accepts a organization object, and attempts to create an organization with those
        attributes.
        """

    def add_catalog_entry(organization_id):
        """
        Adds the organization name to the organization name catalog
        """

    def get_organization_role(organization_role_id):
        """
        Return the org role object that represents the given org role id,
        or None if there is no organization role for that ID.
        """

    def get_organization_role_by_user(organization_id, user_id):
        """
        Gets an organization role for a specified org and user
        """

    def get_organization_roles(organization_id):
        """
        Gets a list of organization roles for a specified org
        """

    def add_organization_role(organization_id, user_id, role_name):
        """
        Adds an organization role for the specified org and user
        """

    def delete_organization_role(organization_role_id):
        """
        Delete an organization role for a specified organization role id
        """

    def get_organization_invite(organization_invite_id):
        """
        Return the org invite object that represents the given org invite id,
        or None if there is no organization invite for that ID.
        """

    def get_organization_invite_by_user(organization_id, user_id):
        """
        Gets an organization invite for a specified org and user
        """

    def get_organization_invites(organization_id):
        """
        Gets a list of organization invites for a specified org
        """

    def get_organization_invites_by_user(user_id):
        """
        Gets a list of organization invites for a specified user
        """

    def add_organization_invite(organization_id, user_id, invite_token):
        """
        Adds an organization invitation for the specified user and org
        """

    def delete_organization_invite(organization_invite_id):
        """
        Delete an organization invite for the specified org invite id
        """

    def delete_organization(organization_id):
        """
        Delete an organization for the specified organization id
        """

    def rename_organization(organization_id, name):
        """
        Performs operations necessary to rename an Organization
        """

    def update_organization(organization_id, **changes):
        """
        Accepts a organization object and attempts to update an organization with those
        attributes
        """

    def get_organization_project(organization_id, project_id):
        """
        Return the organization project object that represents the given
        organization and project or None
        """

    def add_organization_project(organization_id, project_id):
        """
        Adds an association between the specified organization and project
        """

    def delete_organization_project(organization_id, project_id):
        """
        Removes an association between the specified organization and project
        """

    def get_namespace(namespace_id):
        """
        Return the namespace for the given id, or None.
        """

    def get_namespace_by_name(name):
        """
        Return the namespace whose normalized name matches ``name``, or None.
        """

    def find_covering_namespace_application(normalized_name):
        """
        Return a pending namespace application covering ``normalized_name``, or
        None.
        """

    def find_covering_namespace(normalized_name):
        """
        Return the namespace that covers ``normalized_name`` at a
        hyphen-component boundary, or None.
        """

    def namespace_covered_projects_query(namespace):
        """
        Return a paginatable ``select`` of projects covered by the namespace.
        """

    def namespace_authorized_project_ids(namespace):
        """
        Return the set of authorized project ids covered by the namespace.
        """

    def namespace_coverage_counts(namespace):
        """
        Return ``(authorized_count, unauthorized_count)`` for the namespace.
        """

    def add_namespace(name, *, is_open=False, is_manual=False, status=None):
        """
        Reserve a new namespace prefix, rejecting overlaps with existing ones.
        """

    def activate_namespace(namespace_id):
        """
        Mark a namespace active (payment cleared / manual activation).
        """

    def freeze_namespace(namespace_id):
        """
        Mark a namespace frozen (billing lapsed): reserved but not enforced.
        """

    def attach_namespace_subscription(namespace_id, subscription_id):
        """
        Link a namespace to its dedicated add-on Stripe subscription.
        """

    def get_namespace_by_subscription(subscription_id):
        """
        Return the namespace funded by the given Stripe subscription, or None.
        """

    def delete_namespace(namespace_id):
        """
        Delete a namespace and all of its grants.
        """

    def get_namespace_grant(grant_id):
        """
        Return the namespace grant for the given id, or None.
        """

    def add_namespace_grant(namespace_id, organization_id, *, is_owner=False):
        """
        Grant an organization a claim on a namespace.
        """

    def delete_namespace_grant(grant_id):
        """
        Delete a namespace grant, refusing to strand a namespace without an owner.
        """

    def get_organization_namespace_grants(organization_id):
        """
        Return all namespace grants held by the given organization.
        """

    def add_namespace_application(
        name, organization_id, submitted_by, *, is_open=False, message=""
    ):
        """
        Submit a request for an organization to reserve a namespace.
        """

    def get_namespace_application(namespace_application_id):
        """
        Return the namespace application for the given id, or None.
        """

    def get_namespace_applications(*, status=None):
        """
        Return namespace applications, optionally filtered by status.
        """

    def get_organization_namespace_applications(organization_id):
        """
        Return all namespace applications submitted for the given organization.
        """

    def approve_namespace_application(
        namespace_application_id, request, *, is_manual=False
    ):
        """
        Approve a namespace application, creating the namespace + owner grant.
        """

    def decline_namespace_application(namespace_application_id, request):
        """
        Decline a namespace application and notify the submitter.
        """

    def record_tos_engagement(
        organization_id,
        revision,
        engagement,
    ):
        """
        Add a record of end user agreeing to terms of service,
        or being notified of a terms of service change.
        """

    def get_organization_subscription(organization_id, subscription_id):
        """
        Return the organization subscription object that represents the given
        organization subscription id or None
        """

    def add_organization_subscription(organization_id, subscription_id):
        """
        Adds an association between the specified organization and subscription
        """

    def delete_organization_subscription(organization_id, subscription_id):
        """
        Delete association between specified organization and subscription
        """

    def get_organization_stripe_customer(organization_id):
        """
        Return the organization stripe customer object that is
        associated to the given organization id or None
        """

    def add_organization_stripe_customer(organization_id, stripe_customer_id):
        """
        Adds an association between the specified organization and customer
        """

    def get_teams_by_organization(organization_id):
        """
        Return a list of all team objects for the specified organization,
        or None if there are none.
        """

    def get_team(team_id):
        """
        Return a team object for the specified identifier,
        """

    def find_teamid(organization_id, team_name):
        """
        Find the unique team identifier for the given organization and
        team name or None if there is no such team.
        """

    def get_teams_by_user(user_id):
        """
        Return a list of all team objects associated with a given user id.
        """

    def add_team(organization_id, name):
        """
        Attempts to create a team with the specified name in an organization
        """

    def rename_team(team_id, name):
        """
        Performs operations necessary to rename a Team
        """

    def delete_team(team_id):
        """
        Delete team for the specified team id and all associated objects
        """

    def delete_teams_by_organization(organization_id):
        """
        Delete all teams for the specified organization id
        """

    def get_team_role(team_role_id):
        """
        Return the team role object that represents the given team role id,
        """

    def add_team_role(team_id, user_id, role_name):
        """
        Add the team role object to a team for a specified team id and user id
        """

    def delete_team_role(team_role_id):
        """
        Remove the team role for a specified team id and user id
        """

    def get_team_project_role(team_project_role_id):
        """
        Return the team project role object that represents the given team project
        role id.
        """

    def add_team_project_role(team_id, project_id, role_name):
        """
        Adds a team project role for the specified team and project
        """

    def delete_team_project_role(team_project_role_id):
        """
        Delete an team project role for a specified team project role id
        """
