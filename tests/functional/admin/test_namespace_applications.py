# SPDX-License-Identifier: Apache-2.0

import time

from http import HTTPStatus

from tests.common.constants import REMOTE_ADDR
from tests.common.db.accounts import UserFactory, UserUniqueLoginFactory
from tests.common.db.ip_addresses import IpAddressFactory
from tests.common.db.organizations import (
    NamespaceApplicationFactory,
    OrganizationFactory,
)
from warehouse.accounts.models import UniqueLoginStatus
from warehouse.organizations.models import Namespace, NamespaceApplicationStatus
from warehouse.utils.otp import _get_totp


class TestApproveNamespaceApplication:
    def _login_admin(self, webtest, user):
        """Log in a superuser with 2FA and a pre-confirmed IP."""
        ip_address = IpAddressFactory.create(ip_address=REMOTE_ADDR)
        UserUniqueLoginFactory.create(
            user=user,
            ip_address=ip_address,
            status=UniqueLoginStatus.CONFIRMED,
        )

        login_page = webtest.get("/account/login/", status=HTTPStatus.OK)
        login_form = login_page.forms["login-form"]
        login_form["username"] = user.username
        login_form["password"] = "password"

        two_factor_page = login_form.submit().follow(status=HTTPStatus.OK)
        two_factor_form = two_factor_page.forms["totp-auth-form"]
        two_factor_form["totp_value"] = (
            _get_totp(user.totp_secret).generate(time.time()).decode()
        )
        two_factor_form.submit().follow(status=HTTPStatus.OK)

    def test_approve_renders_email_and_creates_namespace(self, webtest):
        """
        Approving a namespace request through the real router exercises the
        approval email render (which needs ``has_translations`` on the view) —
        a path that email-mocked unit tests cannot catch. It must 303, not 500.
        """
        admin = UserFactory.create(
            is_superuser=True,
            with_verified_primary_email=True,
            clear_pwd="password",
        )
        self._login_admin(webtest, admin)

        submitter = UserFactory.create(with_verified_primary_email=True)
        organization = OrganizationFactory.create(name="coverage-org")
        application = NamespaceApplicationFactory.create(
            name="litestar", organization=organization, submitted_by=submitter
        )

        detail_page = webtest.get(
            f"/admin/namespace_applications/{application.id}/", status=HTTPStatus.OK
        )
        csrf_token = detail_page.html.find("input", {"name": "csrf_token"})["value"]

        webtest.post(
            "/admin/namespace_applications/approve/",
            {
                "csrf_token": csrf_token,
                "namespace_application_id": str(application.id),
            },
            status=HTTPStatus.SEE_OTHER,
        )

        db_sess = webtest.extra_environ["warehouse.db_session"]
        namespace = (
            db_sess.query(Namespace)
            .filter(Namespace.normalized_name == "litestar")
            .one()
        )
        assert namespace is not None
        db_sess.refresh(application)
        assert application.status == NamespaceApplicationStatus.Approved
