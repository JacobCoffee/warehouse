# SPDX-License-Identifier: Apache-2.0

import json

import pytest
import stripe

from pyramid.httpexceptions import HTTPBadRequest, HTTPNoContent

from warehouse.api import billing
from warehouse.organizations.models import (
    NamespaceStatus,
    NamespaceStripeSubscription,
    OrganizationRoleType,
)
from warehouse.subscriptions.models import StripeSubscriptionStatus

from ...common.db.organizations import (
    NamespaceFactory,
    NamespaceGrantFactory,
    NamespaceStripeSubscriptionFactory,
    OrganizationFactory,
    OrganizationRoleFactory,
    OrganizationStripeCustomerFactory,
    OrganizationStripeSubscriptionFactory,
    UserFactory,
)
from ...common.db.subscriptions import StripeCustomerFactory, StripeSubscriptionFactory


class TestHandleBillingWebhookEvent:
    # checkout.session.completed
    def test_handle_billing_webhook_event_checkout_complete_not_us(
        self, db_request, subscription_service, mocker, billing_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": stripe_customer.customer_id,
                    "status": "complete",
                    "subscription": subscription.subscription_id,
                    # Missing expected metadata tags (billing_service, domain)
                    "metadata": {},
                },
            },
        }

        get_checkout_session = mocker.patch.object(
            billing_service, "get_checkout_session"
        )

        billing.handle_billing_webhook_event(db_request, event)

        # Should have stopped immediately before this call
        get_checkout_session.assert_not_called()

    def test_handle_billing_webhook_event_checkout_complete_update(
        self, db_request, subscription_service, mocker, billing_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": stripe_customer.customer_id,
                    "status": "complete",
                    "subscription": subscription.subscription_id,
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                    },
                },
            },
        }

        checkout_session = {
            "id": "cs_test_12345",
            "customer": {
                "id": stripe_customer.customer_id,
                "email": "good@day.com",
            },
            "status": "complete",
            "subscription": {
                "id": subscription.subscription_id,
                "items": {
                    "data": [{"id": "si_12345"}],
                },
            },
        }

        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_checkout_complete_add(
        self, db_request, subscription_service, mocker, billing_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )

        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": stripe_customer.customer_id,
                    "status": "complete",
                    "subscription": "sub_12345",
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                    },
                },
            },
        }

        checkout_session = {
            "id": "cs_test_12345",
            "customer": {
                "id": stripe_customer.customer_id,
                "email": "good@day.com",
            },
            "status": "complete",
            "subscription": {
                "id": "sub_12345",
                "items": {
                    "data": [{"id": "si_12345"}],
                },
            },
        }

        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_checkout_complete_namespace_add(
        self, db_request, subscription_service, mocker, billing_service
    ):
        namespace = NamespaceFactory.create(
            name="dicore", status=NamespaceStatus.PendingBilling
        )
        stripe_customer = StripeCustomerFactory.create()

        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_ns",
                    "customer": stripe_customer.customer_id,
                    "status": "complete",
                    "subscription": "sub_ns_123",
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                        "namespace_id": str(namespace.id),
                    },
                },
            },
        }
        checkout_session = {
            "id": "cs_test_ns",
            "customer": {"id": stripe_customer.customer_id, "email": "good@day.com"},
            "status": "complete",
            "subscription": {
                "id": "sub_ns_123",
                "items": {"data": [{"id": "si_ns_123"}]},
            },
        }
        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        billing.handle_billing_webhook_event(db_request, event)

        assert namespace.status == NamespaceStatus.Active
        # The relationship cache is stale in-session; assert via the link table.
        link = (
            db_request.db.query(NamespaceStripeSubscription)
            .filter_by(namespace_id=namespace.id)
            .one()
        )
        assert link.subscription.subscription_id == "sub_ns_123"

    def _namespace_checkout_event(self, namespace, stripe_customer, subscription_id):
        return {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_ns",
                    "customer": stripe_customer.customer_id,
                    "status": "complete",
                    "subscription": subscription_id,
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                        "namespace_id": str(namespace.id),
                    },
                },
            },
        }, {
            "id": "cs_test_ns",
            "customer": {"id": stripe_customer.customer_id, "email": "good@day.com"},
            "status": "complete",
            "subscription": {
                "id": subscription_id,
                "items": {"data": [{"id": "si_ns_123"}]},
            },
        }

    def test_handle_billing_webhook_event_checkout_complete_namespace_frozen_replay(
        self, db_request, subscription_service, mocker, billing_service
    ):
        # Replaying the original checkout of a now-frozen namespace must NOT
        # revive it without a fresh charge.
        link = NamespaceStripeSubscriptionFactory.create()
        link.namespace.status = NamespaceStatus.Frozen
        cancel = mocker.patch.object(billing_service, "cancel_subscription")
        event, checkout_session = self._namespace_checkout_event(
            link.namespace,
            link.subscription.customer,
            link.subscription.subscription_id,
        )
        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        billing.handle_billing_webhook_event(db_request, event)

        assert link.namespace.status == NamespaceStatus.Frozen
        cancel.assert_not_called()

    def test_handle_billing_webhook_event_checkout_complete_namespace_duplicate(
        self, db_request, subscription_service, mocker, billing_service
    ):
        # A second checkout (different subscription) for an already-active
        # namespace cancels the duplicate Stripe subscription, no double-charge.
        link = NamespaceStripeSubscriptionFactory.create()
        link.namespace.status = NamespaceStatus.Active
        cancel = mocker.patch.object(billing_service, "cancel_subscription")
        event, checkout_session = self._namespace_checkout_event(
            link.namespace, link.subscription.customer, "sub_duplicate"
        )
        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        billing.handle_billing_webhook_event(db_request, event)

        cancel.assert_called_once_with("sub_duplicate")
        assert link.namespace.status == NamespaceStatus.Active
        assert (
            db_request.db.query(NamespaceStripeSubscription)
            .filter_by(namespace_id=link.namespace.id)
            .count()
            == 1
        )

    def test_handle_billing_webhook_event_checkout_complete_invalid_status(
        self, db_request
    ):
        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": "cus_1234",
                    "status": "invalid_status",
                    "subscription": "sub_12345",
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                    },
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_checkout_complete_invalid_customer(
        self, db_request, mocker, billing_service
    ):
        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": "",
                    "status": "complete",
                    "subscription": "sub_12345",
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                    },
                },
            },
        }

        checkout_session = {
            "id": "cs_test_12345",
            "customer": {
                "id": "",
                "email": "good@day.com",
            },
            "status": "complete",
            "subscription": {
                "id": "sub_12345",
                "items": {
                    "data": [{"id": "si_12345"}],
                },
            },
        }

        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_checkout_complete_invalid_subscription(
        self, db_request, mocker, billing_service
    ):
        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_12345",
                    "customer": "cus_1234",
                    "status": "complete",
                    "subscription": "",
                    "metadata": {
                        "billing_service": "pypi",
                        "domain": "localhost",
                    },
                },
            },
        }

        checkout_session = {
            "id": "cs_test_12345",
            "customer": {
                "id": "cus_1234",
                "email": "good@day.com",
            },
            "status": "complete",
            "subscription": {
                "id": "",
            },
        }

        mocker.patch.object(
            billing_service, "get_checkout_session", return_value=checkout_session
        )

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    # customer.subscription.deleted
    def test_handle_billing_webhook_event_subscription_deleted_update(
        self, db_request, subscription_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_deleted_namespace(
        self, db_request, subscription_service, mocker
    ):
        # A namespace add-on subscription ending freezes the namespace.
        send_email = mocker.patch("warehouse.api.billing.send_namespace_frozen_email")
        organization = OrganizationFactory.create()
        owner = UserFactory.create()
        OrganizationRoleFactory.create(
            organization=organization, user=owner, role_name=OrganizationRoleType.Owner
        )
        namespace = NamespaceFactory.create(
            name="dicore", status=NamespaceStatus.Active
        )
        NamespaceGrantFactory.create(
            namespace=namespace, organization=organization, is_owner=True
        )
        stripe_customer = StripeCustomerFactory.create()
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        NamespaceStripeSubscriptionFactory.create(
            namespace=namespace, subscription=subscription
        )

        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

        assert namespace.status == NamespaceStatus.Frozen
        send_email.assert_called_once_with(
            db_request,
            owner,
            organization_name=organization.name,
            namespace=namespace.normalized_name,
        )

    def test_handle_billing_webhook_event_subscription_deleted_namespace_not_active(
        self, db_request, subscription_service, mocker
    ):
        # Already-frozen namespace: no re-freeze, no email.
        send_email = mocker.patch("warehouse.api.billing.send_namespace_frozen_email")
        namespace = NamespaceFactory.create(
            name="dicore", status=NamespaceStatus.Frozen
        )
        stripe_customer = StripeCustomerFactory.create()
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        NamespaceStripeSubscriptionFactory.create(
            namespace=namespace, subscription=subscription
        )

        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

        assert namespace.status == NamespaceStatus.Frozen
        send_email.assert_not_called()

    def test_handle_billing_webhook_event_subscription_updated_namespace(
        self, db_request, subscription_service
    ):
        # A namespace add-on subscription has no org link; updating its status
        # must not try to record an organization event.
        namespace = NamespaceFactory.create(name="dicore")
        stripe_customer = StripeCustomerFactory.create()
        subscription = StripeSubscriptionFactory.create(
            customer=stripe_customer, status=StripeSubscriptionStatus.Active
        )
        NamespaceStripeSubscriptionFactory.create(
            namespace=namespace, subscription=subscription
        )

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "past_due",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

        assert subscription.status == StripeSubscriptionStatus.PastDue.value
        # past_due is Stripe's retry/grace window, not a freeze.
        assert namespace.status == NamespaceStatus.Active

    def test_handle_billing_webhook_event_subscription_updated_namespace_unpaid(
        self, db_request, subscription_service, mocker
    ):
        # When dunning gives up (unpaid), the namespace add-on is frozen.
        send_email = mocker.patch("warehouse.api.billing.send_namespace_frozen_email")
        organization = OrganizationFactory.create()
        owner = UserFactory.create()
        OrganizationRoleFactory.create(
            organization=organization, user=owner, role_name=OrganizationRoleType.Owner
        )
        namespace = NamespaceFactory.create(
            name="dicore", status=NamespaceStatus.Active
        )
        NamespaceGrantFactory.create(
            namespace=namespace, organization=organization, is_owner=True
        )
        stripe_customer = StripeCustomerFactory.create()
        subscription = StripeSubscriptionFactory.create(
            customer=stripe_customer, status=StripeSubscriptionStatus.Active
        )
        NamespaceStripeSubscriptionFactory.create(
            namespace=namespace, subscription=subscription
        )

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "unpaid",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

        assert namespace.status == NamespaceStatus.Frozen
        send_email.assert_called_once_with(
            db_request,
            owner,
            organization_name=organization.name,
            namespace=namespace.normalized_name,
        )

    def test_handle_billing_webhook_event_subscription_updated_unpaid_no_namespace(
        self, db_request, subscription_service
    ):
        # An unpaid subscription with neither an org nor a namespace link is a
        # no-op (must not crash trying to freeze a nonexistent namespace).
        stripe_customer = StripeCustomerFactory.create()
        subscription = StripeSubscriptionFactory.create(
            customer=stripe_customer, status=StripeSubscriptionStatus.Active
        )

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "unpaid",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

        assert subscription.status == StripeSubscriptionStatus.Unpaid.value

    def test_handle_billing_webhook_event_subscription_deleted(
        self, db_request, subscription_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )

        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": "sub_12345",
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_deleted_invalid_status(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": "cus_1234",
                    "status": "invalid_status",
                    "id": "sub_12345",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_deleted_invalid_customer(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": "",
                    "status": "canceled",
                    "id": "sub_12345",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_deleted_invalid_subscription(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "customer": "cus_1234",
                    "status": "canceled",
                    "id": "",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    # customer.subscription.updated
    def test_handle_billing_webhook_event_subscription_updated_update(
        self, db_request, subscription_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_updated_not_found(
        self, db_request, subscription_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "canceled",
                    "id": "sub_12345",
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_updated_no_change(
        self, db_request
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        assert subscription.status == "active"

        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": stripe_customer.customer_id,
                    "status": "active",
                    "id": subscription.subscription_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_updated_invalid_status(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": "cus_1234",
                    "status": "invalid_status",
                    "id": "sub_12345",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_updated_invalid_customer(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": "",
                    "status": "canceled",
                    "id": "sub_12345",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_subscription_updated_invalid_subscription(
        self, db_request
    ):
        event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "customer": "cus_1234",
                    "status": "canceled",
                    "id": "",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    # customer.deleted
    def test_handle_billing_webhook_event_customer_deleted(
        self, db_request, subscription_service
    ):
        organization = OrganizationFactory.create()
        stripe_customer = StripeCustomerFactory.create()
        OrganizationStripeCustomerFactory.create(
            organization=organization, customer=stripe_customer
        )
        subscription = StripeSubscriptionFactory.create(customer=stripe_customer)
        OrganizationStripeSubscriptionFactory.create(
            organization=organization, subscription=subscription
        )

        event = {
            "type": "customer.deleted",
            "data": {
                "object": {
                    "id": stripe_customer.customer_id,
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_customer_deleted_no_subscriptions(
        self, db_request
    ):
        event = {
            "type": "customer.deleted",
            "data": {
                "object": {
                    "id": "cus_12345",
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_customer_deleted_invalid_customer(
        self, db_request
    ):
        event = {
            "type": "customer.deleted",
            "data": {
                "object": {
                    "id": "",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_unmatched_event(self, db_request):
        event = {
            "type": "your.birthday",
            "data": {
                "object": {
                    "id": "day_1234",
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    # customer.updated
    def test_handle_billing_webhook_event_customer_updated_email(self, db_request):
        event = {
            "type": "customer.updated",
            "data": {
                "object": {
                    "id": "cus_12345",
                    "email": "great@day.com",
                },
            },
        }

        billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_customer_updated_invalid_customer(
        self, db_request
    ):
        event = {
            "type": "customer.updated",
            "data": {
                "object": {
                    "id": "",
                    "email": "good@day.com",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)

    def test_handle_billing_webhook_event_no_billing_email(self, db_request):
        event = {
            "type": "customer.updated",
            "data": {
                "object": {
                    "id": "cus_12345",
                    "email": "",
                },
            },
        }

        with pytest.raises(HTTPBadRequest):
            billing.handle_billing_webhook_event(db_request, event)


class TestBillingWebhook:
    def test_billing_webhook(self, pyramid_request, billing_service, monkeypatch):
        pyramid_request.body = json.dumps({"type": "mock.webhook.payload"})
        pyramid_request.headers = {"Stripe-Signature": "mock-stripe-signature"}

        monkeypatch.setattr(
            billing_service,
            "webhook_received",
            lambda p, s: json.loads(p),
        )

        monkeypatch.setattr(
            billing, "handle_billing_webhook_event", lambda *a, **kw: None
        )

        result = billing.billing_webhook(pyramid_request)

        assert isinstance(result, HTTPNoContent)

    def test_billing_webhook_value_error(
        self, pyramid_request, billing_service, monkeypatch
    ):
        pyramid_request.body = json.dumps({"type": "mock.webhook.payload"})
        pyramid_request.headers = {"Stripe-Signature": "mock-stripe-signature"}

        def webhook_received(payload, sig_header):
            raise ValueError

        monkeypatch.setattr(billing_service, "webhook_received", webhook_received)

        with pytest.raises(HTTPBadRequest):
            billing.billing_webhook(pyramid_request)

    def test_billing_webhook_signature_error(
        self, pyramid_request, billing_service, monkeypatch
    ):
        pyramid_request.body = json.dumps({"type": "mock.webhook.payload"})
        pyramid_request.headers = {"Stripe-Signature": "mock-stripe-signature"}

        def webhook_received(payload, sig_header):
            raise stripe.error.SignatureVerificationError("signature error", sig_header)

        monkeypatch.setattr(billing_service, "webhook_received", webhook_received)

        with pytest.raises(HTTPBadRequest):
            billing.billing_webhook(pyramid_request)
