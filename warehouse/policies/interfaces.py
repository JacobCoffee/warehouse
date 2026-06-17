# SPDX-License-Identifier: Apache-2.0

from zope.interface import Interface


class IFilteredIndexPolicyService(Interface):
    def get_policy(policy_id):
        """
        Return the policy for the given internal UUID, or None.
        """

    def get_policy_by_public_id(public_id):
        """
        Return the policy for the given opaque public id, or None.
        """

    def get_policies_for_organization(organization_id):
        """
        Return all policies belonging to the given organization id.
        """

    def create_policy(
        organization_id, name, mode, created_by, *, description, rules, team_id
    ):
        """
        Create and persist a new policy, generating a unique public id.
        """

    def update_policy(policy_id, **changes):
        """
        Update an existing policy's mutable attributes.
        """

    def delete_policy(policy_id):
        """
        Delete the policy with the given id.
        """

    def set_admin_disabled(policy_id, disabled, *, reason):
        """
        Admin quarantine toggle that the owning org cannot override.
        """

    def import_policy(organization_id, created_by, document, *, team_id):
        """
        Validate a policy JSON document and create a policy from it.
        """

    def export_policy(policy_id):
        """
        Return the portable JSON document for the given policy.
        """
