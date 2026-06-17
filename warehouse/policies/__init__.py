# SPDX-License-Identifier: Apache-2.0

from warehouse.cache.origin import key_factory
from warehouse.policies.interfaces import IFilteredIndexPolicyService
from warehouse.policies.models import FilteredIndexPolicy
from warehouse.policies.services import database_filtered_index_policy_factory
from warehouse.policies.utils import (
    _filter_policy,
    organization_index_policies_enabled,
)


def includeme(config):
    config.register_service_factory(
        database_filtered_index_policy_factory, IFilteredIndexPolicyService
    )

    # Expose the entitlement check to views and templates.
    config.add_request_method(
        organization_index_policies_enabled,
        name="organization_index_policies_enabled",
    )

    # Resolve the active Filtered Index View policy from the request host.
    config.add_request_method(_filter_policy, name="filter_policy", reify=True)

    # Editing or disabling a policy purges that policy's cached index views.
    config.register_origin_cache_keys(
        FilteredIndexPolicy,
        purge_keys=[key_factory("policy/{obj.public_id}")],
    )
