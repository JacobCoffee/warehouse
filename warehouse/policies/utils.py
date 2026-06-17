# SPDX-License-Identifier: Apache-2.0

import datetime
import typing

from pyramid.httpexceptions import HTTPGone, HTTPNotFound
from sqlalchemy import update

from warehouse.admin.flags import AdminFlagValue
from warehouse.policies.interfaces import IFilteredIndexPolicyService
from warehouse.policies.models import FilteredIndexPolicy
from warehouse.utils import now
from warehouse.utils.cors import _CORS_HEADERS


# Result of resolving a /policy/<id>/ request: a servable ``policy``, or None
# plus the gone status/reason describing why it failed closed.
class PolicyResolution(typing.NamedTuple):
    policy: typing.Any
    gone_status: int | None
    reason: str | None
    detail: str | None


_LAST_SERVED_THROTTLE = datetime.timedelta(hours=1)
_MAX_REASON_LENGTH = 256


def _header_safe(value: str) -> str:
    """Strip CR/LF and bound length so admin text can't inject response headers."""
    return value.replace("\r", " ").replace("\n", " ")[:_MAX_REASON_LENGTH]


def add_policy_surrogate_keys(request, public_id, normalized_name=None):
    """Union Filtered Index View surrogate keys into the response.

    Adds ``policy/{public_id}`` (and ``policy/{public_id}/project/{name}`` for a
    project detail response) without touching ``Surrogate-Control`` — the
    ``origin_cache`` decorator owns the TTL.
    """
    keys = [f"policy/{public_id}"]
    if normalized_name is not None:
        keys.append(f"policy/{public_id}/project/{normalized_name}")

    def callback(request, response):
        existing = set(response.headers.get("Surrogate-Key", "").split())
        response.headers["Surrogate-Key"] = " ".join(sorted(existing | set(keys)))

    request.add_response_callback(callback)


def policy_request_tags(view, policy):
    return [
        f"view:{view}",
        f"policy_id:{policy.public_id}",
        f"org:{policy.organization.normalized_name}",
        f"mode:{policy.mode}",
    ]


def emit_policy_request(request, view, policy, *, normalized_name=None):
    """Record the side effects of serving a policy request once.

    Emits the request metric, updates the ``last_served`` usage signal, and
    unions the policy surrogate keys into the response.
    """
    tags = policy_request_tags(view, policy)
    request.metrics.increment("warehouse.filtered_index.request", tags=tags)
    touch_last_served(request, policy)
    add_policy_surrogate_keys(request, policy.public_id, normalized_name)


def _has_index_policy_entitlement(request, organization) -> bool:
    """Entitlement seam for Filtered Index Views.

    During the beta the admin flag *is* the entitlement, so this always returns
    ``True`` once the flag/per-org checks pass. A subscription or plan check can
    be slotted in here later without touching any caller.
    """
    return True


def organization_index_policies_enabled(request, organization) -> bool:
    """Return whether ``organization`` may use Filtered Index Views.

    "Good standing" here means the organization is active / not suspended — it
    deliberately does NOT consider payment status, so both Community and Company
    organizations qualify during the beta.
    """
    if not request.flags.enabled(AdminFlagValue.FILTERED_INDEX_VIEWS):
        return False
    if not organization.is_active:
        return False
    if not organization.index_policies_enabled:
        return False
    return _has_index_policy_entitlement(request, organization)


def _filter_policy(request):
    """Resolve the Filtered Index View policy for this ``/policy/<id>/`` request.

    Returns a :class:`PolicyResolution`. ``policy`` is set only when the policy
    is servable; otherwise ``gone_status``/``reason``/``detail`` explain why it
    failed closed, so the view can return the right status + headers.
    """
    public_id = (request.matchdict or {}).get("policy_id")
    if public_id is None:
        # Not a policy-scoped route — a normal (canonical) request.
        return PolicyResolution(None, None, None, None)

    if not request.flags.enabled(AdminFlagValue.FILTERED_INDEX_VIEWS):
        return PolicyResolution(None, 404, "feature-unavailable", None)

    service = request.find_service(IFilteredIndexPolicyService, context=None)
    policy = service.get_policy_by_public_id(public_id)
    if policy is None:
        return PolicyResolution(None, 404, "not-found", None)
    if policy.admin_disabled:
        # An admin quarantined this policy; the org cannot override it.
        return PolicyResolution(None, 410, "quarantined", policy.admin_disabled_reason)
    if not policy.is_enabled:
        return PolicyResolution(None, 410, "disabled-by-organization", None)
    if not organization_index_policies_enabled(request, policy.organization):
        return PolicyResolution(None, 410, "disabled-by-organization", None)

    return PolicyResolution(policy, None, None, None)


def policy_gone_response(request, resolution):
    """Build the fail-closed response for an unservable policy request.

    Sets ``X-PyPI-Filtered-Index-Status`` (and, for a quarantine, a reason) so
    an installer can tell *why* the index disappeared, and emits the
    ``rejected`` metric.
    """
    request.metrics.increment(
        "warehouse.filtered_index.rejected", tags=[f"reason:{resolution.reason}"]
    )
    # Tag the negative response with the policy key so re-enabling, editing, or
    # creating the policy purges any cached 404/410.
    public_id = (request.matchdict or {}).get("policy_id")
    if public_id:
        add_policy_surrogate_keys(request, public_id)

    response = (HTTPGone if resolution.gone_status == 410 else HTTPNotFound)(
        headers=_CORS_HEADERS
    )
    response.headers["X-PyPI-Filtered-Index-Status"] = resolution.reason
    if resolution.detail:
        response.headers["X-PyPI-Filtered-Index-Reason"] = _header_safe(
            resolution.detail
        )
    return response


def touch_last_served(request, policy):
    """Record approximate policy usage without triggering a cache purge.

    Uses a Core ``UPDATE`` (so the ORM object isn't marked dirty and the
    ``policy/<id>`` surrogate key isn't purged) and only writes when the stored
    value is stale, to avoid a DB write on every origin request.
    """
    current = now()
    if (
        policy.last_served is not None
        and policy.last_served > current - _LAST_SERVED_THROTTLE
    ):
        return
    request.db.execute(
        update(FilteredIndexPolicy)
        .where(FilteredIndexPolicy.id == policy.id)
        .values(last_served=current)
    )
