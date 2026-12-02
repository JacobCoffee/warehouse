# SPDX-License-Identifier: Apache-2.0

import datetime

from warehouse import tasks
from warehouse.accounts.interfaces import ITokenService, TokenExpired
from warehouse.email import (
    send_namespace_billing_reminder_email,
    send_namespace_released_email,
)
from warehouse.events.tags import EventTag
from warehouse.organizations.models import (
    Namespace,
    NamespaceStatus,
    OrganizationApplication,
    OrganizationApplicationStatus,
    OrganizationInvitation,
    OrganizationInvitationStatus,
    OrganizationStripeSubscription,
)
from warehouse.subscriptions.interfaces import IBillingService, ISubscriptionService
from warehouse.subscriptions.models import StripeSubscriptionStatus
from warehouse.subscriptions.services import cancel_namespace_subscription

CLEANUP_AFTER = datetime.timedelta(days=30)
# Upfront-payment window for an approved namespace before it is released.
NAMESPACE_PENDING_BILLING_GRACE = datetime.timedelta(days=30)
# How long a lapsed (frozen) namespace is held before it is fully released.
NAMESPACE_FROZEN_GRACE = datetime.timedelta(days=90)


@tasks.task(ignore_result=True, acks_late=True)
def update_organization_invitation_status(request):
    invites = (
        request.db.query(OrganizationInvitation)
        .filter(
            OrganizationInvitation.invite_status == OrganizationInvitationStatus.Pending
        )
        .all()
    )
    token_service = request.find_service(ITokenService, name="email")

    for invite in invites:
        try:
            token_service.loads(invite.token)
        except TokenExpired:
            invite.user.record_event(
                tag=EventTag.Account.OrganizationRoleExpireInvite,
                request=request,
                additional={
                    "organization_name": invite.organization.name,
                },
            )
            invite.organization.record_event(
                tag=EventTag.Organization.OrganizationRoleExpireInvite,
                request=request,
                additional={
                    "target_user_id": str(invite.user.id),
                },
            )
            invite.invite_status = OrganizationInvitationStatus.Expired


@tasks.task(ignore_result=True, acks_late=True)
def delete_declined_organization_applications(request):
    organization_applications = (
        request.db.query(OrganizationApplication)
        .filter(
            OrganizationApplication.status == OrganizationApplicationStatus.Declined,
            OrganizationApplication.updated
            < (datetime.datetime.now(datetime.UTC) - CLEANUP_AFTER),
        )
        .all()
    )

    for organization_application in organization_applications:
        request.db.delete(organization_application)


@tasks.task(ignore_result=True, acks_late=True)
def update_organziation_subscription_usage_record(request):
    # Get organizations with a subscription
    organization_subscriptions = request.db.query(OrganizationStripeSubscription).all()

    # Call the Billing API to update the usage record of this subscription item
    for org_subscription in organization_subscriptions:
        if org_subscription.subscription.status != StripeSubscriptionStatus.Canceled:
            billing_service = request.find_service(IBillingService, context=None)
            billing_service.create_or_update_usage_record(
                org_subscription.subscription.subscription_item.subscription_item_id,
                len(org_subscription.organization.users),
            )


@tasks.task(ignore_result=True, acks_late=True)
def send_namespace_billing_reminders(request):
    """
    Remind owners of namespaces awaiting upfront payment that they must pay to
    activate the reservation (else it is released after the grace period).
    """
    namespaces = (
        request.db.query(Namespace)
        .filter(Namespace.status == NamespaceStatus.PendingBilling)
        .all()
    )
    for namespace in namespaces:
        for user, organization_name in namespace.notification_recipients():
            send_namespace_billing_reminder_email(
                request,
                user,
                organization_name=organization_name,
                namespace=namespace.normalized_name,
            )


def _release_namespaces(request, namespaces, *, reason):
    """Delete each namespace and notify the owning organizations' owners."""
    billing_service = request.find_service(IBillingService, context=None)
    subscription_service = request.find_service(ISubscriptionService, context=None)
    for namespace in namespaces:
        normalized_name = namespace.normalized_name
        recipients = namespace.notification_recipients()
        # Tear down any add-on subscription (already canceled for frozen ones)
        # before releasing, so no dangling Stripe subscription remains.
        cancel_namespace_subscription(billing_service, subscription_service, namespace)
        request.db.delete(namespace)
        for user, organization_name in recipients:
            send_namespace_released_email(
                request,
                user,
                organization_name=organization_name,
                namespace=normalized_name,
                reason=reason,
            )


def _release_lapsed_namespaces(request, *, status, grace, reason):
    """Release namespaces stuck in ``status`` past their ``grace`` period."""
    namespaces = (
        request.db.query(Namespace)
        .filter(
            Namespace.status == status,
            Namespace.status_changed < (datetime.datetime.now(datetime.UTC) - grace),
        )
        .all()
    )
    _release_namespaces(request, namespaces, reason=reason)


@tasks.task(ignore_result=True, acks_late=True)
def release_unpaid_namespaces(request):
    """
    Release approved namespaces that were never paid for within the upfront
    payment grace period (still ``pending_billing``).
    """
    _release_lapsed_namespaces(
        request,
        status=NamespaceStatus.PendingBilling,
        grace=NAMESPACE_PENDING_BILLING_GRACE,
        reason="unpaid",
    )


@tasks.task(ignore_result=True, acks_late=True)
def release_frozen_namespaces(request):
    """
    Fully release namespaces that have stayed ``frozen`` (billing lapsed) past
    the freeze grace period.
    """
    _release_lapsed_namespaces(
        request,
        status=NamespaceStatus.Frozen,
        grace=NAMESPACE_FROZEN_GRACE,
        reason="lapsed",
    )
