# SPDX-License-Identifier: Apache-2.0

import time

from http import HTTPStatus

import pytest

from tests.common.constants import REMOTE_ADDR
from tests.common.db.accounts import UserFactory, UserUniqueLoginFactory
from tests.common.db.ip_addresses import IpAddressFactory
from tests.common.db.organizations import OrganizationFactory, OrganizationRoleFactory
from warehouse.accounts.models import UniqueLoginStatus
from warehouse.admin.flags import AdminFlag, AdminFlagValue
from warehouse.organizations.models import OrganizationRoleType
from warehouse.policies.models import FilteredIndexPolicy
from warehouse.utils.otp import _get_totp


@pytest.fixture
def _enable_index_policies(webtest):
    db_sess = webtest.extra_environ["warehouse.db_session"]
    disable_orgs = db_sess.get(AdminFlag, AdminFlagValue.DISABLE_ORGANIZATIONS.value)
    feature = db_sess.get(AdminFlag, AdminFlagValue.FILTERED_INDEX_VIEWS.value)
    prev = (disable_orgs.enabled, feature.enabled)
    disable_orgs.enabled = False
    feature.enabled = True
    yield
    disable_orgs.enabled, feature.enabled = prev


@pytest.mark.usefixtures("_enable_index_policies")
class TestManageOrganizationIndexPolicies:
    def _login(self, webtest, user):
        ip_address = IpAddressFactory.create(ip_address=REMOTE_ADDR)
        UserUniqueLoginFactory.create(
            user=user, ip_address=ip_address, status=UniqueLoginStatus.CONFIRMED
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

    def _make_org(self):
        owner = UserFactory.create(
            with_verified_primary_email=True,
            with_terms_of_service_agreement=True,
            clear_pwd="password",
        )
        organization = OrganizationFactory.create(
            name="fiv-test", index_policies_enabled=True
        )
        OrganizationRoleFactory.create(
            user=owner,
            organization=organization,
            role_name=OrganizationRoleType.Owner,
        )
        return owner, organization

    def _csrf(self, page):
        return page.html.find("input", {"name": "csrf_token"})["value"]

    def test_list_and_create_and_edit_and_delete(self, webtest):
        owner, organization = self._make_org()
        self._login(webtest, owner)

        base = f"/manage/organization/{organization.normalized_name}/index-policies/"

        # The list page renders (exercises the structured-field templates).
        page = webtest.get(base, status=HTTPStatus.OK)
        assert "Filtered index views" in page.text

        # Create a policy via the structured form.
        webtest.post(
            base,
            {
                "csrf_token": self._csrf(page),
                "name": "my-policy",
                "description": "demo",
                "mode": "denylist",
                "requirements": "demo-blocked<2.0",
                "name_patterns": "internal-*",
                "name_pattern_kind": "glob",
                "cooldown_days": "7",
                "python_version": "3.11",
            },
            status=HTTPStatus.SEE_OTHER,
        )

        db_sess = webtest.extra_environ["warehouse.db_session"]
        policy = (
            db_sess.query(FilteredIndexPolicy)
            .filter(FilteredIndexPolicy.organization_id == organization.id)
            .one()
        )
        assert policy.mode.value == "denylist"
        assert {"type": "cooldown", "days": 7} in policy.rules
        assert {"type": "requirement", "match": ["demo-blocked<2.0"]} in policy.rules

        # The edit page renders and round-trips the structured fields.
        edit_url = f"{base}{policy.public_id}/edit/"
        edit_page = webtest.get(edit_url, status=HTTPStatus.OK)
        assert "my-policy" in edit_page.text

        # Export returns JSON.
        export = webtest.get(f"{base}{policy.public_id}/export/", status=HTTPStatus.OK)
        assert export.content_type == "application/json"
        assert '"schema_version": 1' in export.text

        # Delete it.
        webtest.post(
            edit_url,
            {
                "csrf_token": self._csrf(edit_page),
                "confirm_policy_name": "my-policy",
            },
            status=HTTPStatus.SEE_OTHER,
        )
        assert (
            db_sess.query(FilteredIndexPolicy)
            .filter(FilteredIndexPolicy.organization_id == organization.id)
            .count()
            == 0
        )

    def test_import_policy(self, webtest):
        owner, organization = self._make_org()
        self._login(webtest, owner)
        base = f"/manage/organization/{organization.normalized_name}/index-policies/"
        page = webtest.get(base, status=HTTPStatus.OK)
        document = (
            '{"schema_version": 1, "name": "imported", "mode": "allowlist", '
            '"rules": [{"type": "requirement", "match": ["keepme>=1"]}]}'
        )
        webtest.post(
            base,
            {"csrf_token": self._csrf(page), "policy_document": document},
            status=HTTPStatus.SEE_OTHER,
        )
        db_sess = webtest.extra_environ["warehouse.db_session"]
        policy = (
            db_sess.query(FilteredIndexPolicy)
            .filter(FilteredIndexPolicy.organization_id == organization.id)
            .one()
        )
        assert policy.name == "imported"
        assert policy.mode.value == "allowlist"

    def test_not_entitled_redirects(self, webtest):
        owner = UserFactory.create(
            with_verified_primary_email=True,
            with_terms_of_service_agreement=True,
            clear_pwd="password",
        )
        # Org without index_policies_enabled.
        organization = OrganizationFactory.create(name="no-fiv")
        OrganizationRoleFactory.create(
            user=owner,
            organization=organization,
            role_name=OrganizationRoleType.Owner,
        )
        self._login(webtest, owner)
        webtest.get(
            f"/manage/organization/{organization.normalized_name}/index-policies/",
            status=HTTPStatus.SEE_OTHER,
        )
