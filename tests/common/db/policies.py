# SPDX-License-Identifier: Apache-2.0

import factory

from warehouse.policies.models import FilteredIndexPolicy, FilterMode

from .accounts import UserFactory
from .base import WarehouseFactory
from .organizations import OrganizationFactory


class FilteredIndexPolicyFactory(WarehouseFactory):
    class Meta:
        model = FilteredIndexPolicy

    id = factory.Faker("uuid4", cast_to=None)
    public_id = factory.Sequence(lambda n: f"pol{n:013d}")
    name = factory.Faker("pystr", max_chars=12)
    description = None
    mode = FilterMode.Denylist
    rules = []
    is_enabled = True
    organization = factory.SubFactory(OrganizationFactory)
    created_by = factory.SubFactory(UserFactory)
