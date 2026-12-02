# SPDX-License-Identifier: Apache-2.0

import stripe

from pyramid.httpexceptions import HTTPBadRequest, HTTPNoContent
from pyramid.view import view_config

from warehouse.email import send_namespace_frozen_email
from warehouse.organizations.interfaces import IOrganizationService
from warehouse.organizations.models import NamespaceStatus
from warehouse.subscriptions.interfaces import IBillingService, ISubscriptionService
from warehouse.subscriptions.models import StripeSubscriptionStatus


def _freeze_lapsed_namespace(request, organization_service, namespace):
    """Freeze an active namespace whose add-on subscription lapsed, and notify
    the owning organizations' owners."""
    if namespace.status != NamespaceStatus.Active:
        return
    organization_service.freeze_namespace(namespace.id)
    for user, organization_name in namespace.notification_recipients():
        send_namespace_frozen_email(
            request,
            user,
            organization_name=organization_name,
            namespace=namespace.normalized_name,
        )


def handle_billing_webhook_event(request, event):
    billing_service = request.find_service(IBillingService, context=None)
    subscription_service = request.find_service(ISubscriptionService, context=None)

    match event["type"]:
        # Occurs when a Checkout Session has been successfully completed.
        case "checkout.session.completed":
            checkout_session = event["data"]["object"]
            metadata = checkout_session["metadata"]
            if not (
                metadata.get("billing_service") == "pypi"
                and metadata.get("domain") == billing_service.domain
            ):
                return
            # A namespace add-on checkout carries the namespace it funds.
            namespace_id = metadata.get("namespace_id")
            # Get expanded checkout session object
            checkout_session = billing_service.get_checkout_session(
                checkout_session["id"],
                # Provide mock_checkout_session used by MockStripeBillingService only.
                mock_checkout_session=checkout_session,
            )
            status = checkout_session["status"]
            customer_id = checkout_session["customer"]["id"]
            billing_email = checkout_session["customer"]["email"]
            subscription_id = checkout_session["subscription"]["id"]
            if status != "complete":
                raise HTTPBadRequest(f"Invalid checkout session status '{status}'")
            if not customer_id:
                raise HTTPBadRequest("Invalid customer ID")
            if not subscription_id:
                raise HTTPBadRequest("Invalid subscription ID")
            if namespace_id:
                organization_service = request.find_service(
                    IOrganizationService, context=None
                )
                namespace = organization_service.get_namespace(namespace_id)
                # Only a still-pending namespace with no add-on yet is activated by
                # payment. This makes replays and duplicate checkouts no-ops, and
                # never revives a frozen/released namespace without a fresh charge.
                if (
                    namespace is not None
                    and namespace.status == NamespaceStatus.PendingBilling
                    and namespace.subscription is None
                ):
                    subscription_items = checkout_session["subscription"]["items"][
                        "data"
                    ]
                    for subscription_item in subscription_items:
                        subscription = subscription_service.add_namespace_subscription(
                            customer_id,
                            subscription_id,
                            subscription_item["id"],
                            billing_email,
                        )
                    organization_service.attach_namespace_subscription(
                        namespace_id, subscription.id
                    )
                    organization_service.activate_namespace(namespace_id)
                elif not subscription_service.find_subscriptionid(subscription_id):
                    # Stripe created a subscription we can't use (namespace already
                    # settled, frozen, or released, or a duplicate checkout): cancel
                    # it so the customer isn't charged for an unusable add-on.
                    billing_service.cancel_subscription(subscription_id)
            elif id := subscription_service.find_subscriptionid(subscription_id):
                # Set subscription status to active.
                subscription_service.update_subscription_status(
                    id, StripeSubscriptionStatus.Active
                )
            else:
                # Get expanded subscription object
                subscription_items = checkout_session["subscription"]["items"]["data"]
                # Activate subscription for customer.
                for subscription_item in subscription_items:
                    subscription_service.add_subscription(
                        customer_id,
                        subscription_id,
                        subscription_item["id"],
                        billing_email,
                    )
        # Occurs whenever a customer's subscription ends.
        case "customer.subscription.deleted":
            subscription = event["data"]["object"]
            status = subscription["status"]
            customer_id = subscription["customer"]
            subscription_id = subscription["id"]
            if not status or not StripeSubscriptionStatus.has_value(status):
                raise HTTPBadRequest(f"Invalid subscription status '{status}'")
            if not customer_id:
                raise HTTPBadRequest("Invalid customer ID")
            if not subscription_id:
                raise HTTPBadRequest("Invalid subscription ID")
            if id := subscription_service.find_subscriptionid(subscription_id):
                # Set subscription status to canceled.
                subscription_service.update_subscription_status(
                    id, StripeSubscriptionStatus.Canceled
                )
                organization_service = request.find_service(
                    IOrganizationService, context=None
                )
                namespace = organization_service.get_namespace_by_subscription(id)
                if namespace is not None:
                    # A namespace add-on lapsed: freeze it (held but unusable).
                    _freeze_lapsed_namespace(request, organization_service, namespace)
        # Occurs whenever a subscription changes e.g. status changes.
        case "customer.subscription.updated":
            subscription = event["data"]["object"]
            status = subscription["status"]
            customer_id = subscription["customer"]
            subscription_id = subscription["id"]
            if not status or not StripeSubscriptionStatus.has_value(status):
                raise HTTPBadRequest(f"Invalid subscription status '{status}'")
            if not customer_id:
                raise HTTPBadRequest("Invalid customer ID")
            if not subscription_id:
                raise HTTPBadRequest("Invalid subscription ID")

            if id := subscription_service.find_subscriptionid(subscription_id):
                # Update subscription status.
                subscription_service.update_subscription_status(id, status)
                if status in (
                    StripeSubscriptionStatus.Unpaid.value,
                    StripeSubscriptionStatus.Canceled.value,
                ):
                    # A namespace add-on whose payment definitively lapsed (Stripe
                    # gave up after dunning): freeze it. ``past_due`` is left alone
                    # so Stripe's retry window is the grace period.
                    organization_service = request.find_service(
                        IOrganizationService, context=None
                    )
                    namespace = organization_service.get_namespace_by_subscription(id)
                    if namespace is not None:
                        _freeze_lapsed_namespace(
                            request, organization_service, namespace
                        )
        # Occurs whenever a customer is deleted.
        case "customer.deleted":
            customer = event["data"]["object"]
            customer_id = customer["id"]
            if not customer_id:
                raise HTTPBadRequest("Invalid customer ID")
            if subscription_service.get_subscriptions_by_customer(customer_id):
                # Delete the customer and all associated subscription data
                subscription_service.delete_customer(customer_id)
        # Occurs whenever a customer is updated.
        case "customer.updated":
            customer = event["data"]["object"]
            customer_id = customer["id"]
            billing_email = customer["email"]
            if not customer_id:
                raise HTTPBadRequest("Invalid customer ID")
            if not billing_email:
                raise HTTPBadRequest("Invalid billing email")
            # Update customer email
            subscription_service.update_customer_email(customer_id, billing_email)


@view_config(
    route_name="api.billing.webhook",
    require_csrf=False,
    require_methods=["POST"],
    uses_session=True,
)
def billing_webhook(request):
    billing_service = request.find_service(IBillingService, context=None)

    try:
        payload = request.body
        sig_header = request.headers.get("Stripe-Signature")
        event = billing_service.webhook_received(payload, sig_header)
    except ValueError:
        raise HTTPBadRequest("Invalid payload")
    except stripe.error.SignatureVerificationError:
        raise HTTPBadRequest("Invalid signature")

    handle_billing_webhook_event(request, event)

    return HTTPNoContent()
