# SPDX-License-Identifier: Apache-2.0

import datetime

from types import SimpleNamespace

from pyramid.httpexceptions import HTTPGone, HTTPNotFound

from tests.common.db.policies import FilteredIndexPolicyFactory
from warehouse import policies
from warehouse.cache.origin import key_factory
from warehouse.policies import utils
from warehouse.policies.interfaces import IFilteredIndexPolicyService
from warehouse.policies.models import FilteredIndexPolicy
from warehouse.policies.services import database_filtered_index_policy_factory
from warehouse.policies.utils import PolicyResolution


def _flags(enabled):
    return SimpleNamespace(enabled=lambda flag: enabled)


class TestAddPolicySurrogateKeys:
    def test_index_only(self):
        callbacks = []
        request = SimpleNamespace(add_response_callback=callbacks.append)
        utils.add_policy_surrogate_keys(request, "abc")
        response = SimpleNamespace(headers={})
        callbacks[0](request, response)
        assert response.headers["Surrogate-Key"] == "policy/abc"

    def test_with_normalized_name(self):
        callbacks = []
        request = SimpleNamespace(add_response_callback=callbacks.append)
        utils.add_policy_surrogate_keys(request, "abc", normalized_name="foo")
        response = SimpleNamespace(headers={"Surrogate-Key": "existing/key"})
        callbacks[0](request, response)
        keys = set(response.headers["Surrogate-Key"].split())
        assert keys == {"existing/key", "policy/abc", "policy/abc/project/foo"}


class TestEntitlement:
    def test_has_index_policy_entitlement(self):
        assert utils._has_index_policy_entitlement(SimpleNamespace(), object())

    def test_enabled_flag_off(self):
        request = SimpleNamespace(flags=_flags(False))
        organization = SimpleNamespace(is_active=True, index_policies_enabled=True)
        assert not utils.organization_index_policies_enabled(request, organization)

    def test_enabled_inactive_org(self):
        request = SimpleNamespace(flags=_flags(True))
        organization = SimpleNamespace(is_active=False, index_policies_enabled=True)
        assert not utils.organization_index_policies_enabled(request, organization)

    def test_enabled_org_toggle_off(self):
        request = SimpleNamespace(flags=_flags(True))
        organization = SimpleNamespace(is_active=True, index_policies_enabled=False)
        assert not utils.organization_index_policies_enabled(request, organization)

    def test_enabled_all_pass(self):
        request = SimpleNamespace(flags=_flags(True))
        organization = SimpleNamespace(is_active=True, index_policies_enabled=True)
        assert utils.organization_index_policies_enabled(request, organization)


class TestFilterPolicy:
    def test_not_a_policy_route(self):
        request = SimpleNamespace(matchdict=None)
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(None, None, None, None)

    def test_feature_unavailable(self):
        request = SimpleNamespace(matchdict={"policy_id": "abc"}, flags=_flags(False))
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(None, 404, "feature-unavailable", None)

    def test_not_found(self):
        service = SimpleNamespace(get_policy_by_public_id=lambda pid: None)
        request = SimpleNamespace(
            matchdict={"policy_id": "abc"},
            flags=_flags(True),
            find_service=lambda iface, context: service,
        )
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(None, 404, "not-found", None)

    def test_quarantined(self):
        policy = SimpleNamespace(
            admin_disabled=True, admin_disabled_reason="nope", is_enabled=True
        )
        service = SimpleNamespace(get_policy_by_public_id=lambda pid: policy)
        request = SimpleNamespace(
            matchdict={"policy_id": "abc"},
            flags=_flags(True),
            find_service=lambda iface, context: service,
        )
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(None, 410, "quarantined", "nope")

    def test_disabled_by_organization_toggle(self):
        policy = SimpleNamespace(
            admin_disabled=False, admin_disabled_reason=None, is_enabled=False
        )
        service = SimpleNamespace(get_policy_by_public_id=lambda pid: policy)
        request = SimpleNamespace(
            matchdict={"policy_id": "abc"},
            flags=_flags(True),
            find_service=lambda iface, context: service,
        )
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(
            None, 410, "disabled-by-organization", None
        )

    def test_disabled_by_organization_not_entitled(self):
        organization = SimpleNamespace(is_active=False, index_policies_enabled=True)
        policy = SimpleNamespace(
            admin_disabled=False,
            admin_disabled_reason=None,
            is_enabled=True,
            organization=organization,
        )
        service = SimpleNamespace(get_policy_by_public_id=lambda pid: policy)
        request = SimpleNamespace(
            matchdict={"policy_id": "abc"},
            flags=_flags(True),
            find_service=lambda iface, context: service,
        )
        resolution = utils._filter_policy(request)
        assert resolution == PolicyResolution(
            None, 410, "disabled-by-organization", None
        )

    def test_servable(self):
        organization = SimpleNamespace(is_active=True, index_policies_enabled=True)
        policy = SimpleNamespace(
            admin_disabled=False,
            admin_disabled_reason=None,
            is_enabled=True,
            organization=organization,
        )
        service = SimpleNamespace(get_policy_by_public_id=lambda pid: policy)
        request = SimpleNamespace(
            matchdict={"policy_id": "abc"},
            flags=_flags(True),
            find_service=lambda iface, context: service,
        )
        resolution = utils._filter_policy(request)
        assert resolution.policy is policy
        assert resolution.gone_status is None


class TestPolicyGoneResponse:
    def test_410_with_detail(self, metrics):
        callbacks = []
        request = SimpleNamespace(
            metrics=metrics,
            matchdict={"policy_id": "abc"},
            add_response_callback=callbacks.append,
        )
        resolution = PolicyResolution(None, 410, "quarantined", "bad\r\nreason")
        response = utils.policy_gone_response(request, resolution)
        assert isinstance(response, HTTPGone)
        assert response.headers["X-PyPI-Filtered-Index-Status"] == "quarantined"
        # CR/LF stripped so admin text can't inject response headers.
        assert response.headers["X-PyPI-Filtered-Index-Reason"] == "bad  reason"
        # The negative response is tagged with the policy surrogate key so it can
        # be purged when the policy is re-enabled.
        response.headers["Surrogate-Key"] = ""
        callbacks[0](request, response)
        assert "policy/abc" in response.headers["Surrogate-Key"]
        metrics.increment.assert_called_once_with(
            "warehouse.filtered_index.rejected", tags=["reason:quarantined"]
        )

    def test_404_without_detail(self, metrics):
        request = SimpleNamespace(
            metrics=metrics, matchdict=None, add_response_callback=lambda cb: None
        )
        resolution = PolicyResolution(None, 404, "not-found", None)
        response = utils.policy_gone_response(request, resolution)
        assert isinstance(response, HTTPNotFound)
        assert response.headers["X-PyPI-Filtered-Index-Status"] == "not-found"
        assert "X-PyPI-Filtered-Index-Reason" not in response.headers


class TestTouchLastServed:
    def test_noop_when_recent(self, mocker):
        recent = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        execute = mocker.Mock()
        request = SimpleNamespace(db=SimpleNamespace(execute=execute))
        policy = SimpleNamespace(id="pid", last_served=recent)
        utils.touch_last_served(request, policy)
        execute.assert_not_called()

    def test_writes_when_none(self, mocker):
        execute = mocker.Mock()
        request = SimpleNamespace(db=SimpleNamespace(execute=execute))
        policy = SimpleNamespace(id="pid", last_served=None)
        utils.touch_last_served(request, policy)
        execute.assert_called_once()

    def test_writes_when_stale(self, mocker):
        stale = datetime.datetime(2000, 1, 1)
        execute = mocker.Mock()
        request = SimpleNamespace(db=SimpleNamespace(execute=execute))
        policy = SimpleNamespace(id="pid", last_served=stale)
        utils.touch_last_served(request, policy)
        execute.assert_called_once()

    def test_writes_real(self, db_request):
        policy = FilteredIndexPolicyFactory.create(last_served=None)
        utils.touch_last_served(db_request, policy)
        db_request.db.flush()
        db_request.db.refresh(policy)
        assert policy.last_served is not None


def test_includeme(mocker):
    config = mocker.Mock(
        spec=[
            "register_service_factory",
            "add_request_method",
            "register_origin_cache_keys",
        ]
    )

    policies.includeme(config)

    config.register_service_factory.assert_called_once_with(
        database_filtered_index_policy_factory, IFilteredIndexPolicyService
    )
    assert config.add_request_method.call_args_list == [
        mocker.call(
            utils.organization_index_policies_enabled,
            name="organization_index_policies_enabled",
        ),
        mocker.call(utils._filter_policy, name="filter_policy", reify=True),
    ]
    ((cache_args, cache_kwargs),) = config.register_origin_cache_keys.call_args_list
    assert cache_args == (FilteredIndexPolicy,)
    obj = SimpleNamespace(public_id="abc")
    assert [list(k(obj)) for k in cache_kwargs["purge_keys"]] == [
        list(k(obj)) for k in [key_factory("policy/{obj.public_id}")]
    ]
