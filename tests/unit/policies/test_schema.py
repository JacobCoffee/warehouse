# SPDX-License-Identifier: Apache-2.0

import pytest

from tests.common.db.policies import FilteredIndexPolicyFactory
from warehouse.policies.models import FilterMode
from warehouse.policies.schema import (
    PolicyValidationError,
    serialize_policy,
    validate_policy_document,
)


def _doc(**overrides):
    document = {
        "schema_version": 1,
        "name": "p",
        "description": None,
        "mode": "denylist",
        "rules": [],
    }
    document.update(overrides)
    return document


class TestValidatePolicyDocument:
    def test_minimal_valid(self):
        result = validate_policy_document(_doc())
        assert result["mode"] == FilterMode.Denylist
        assert result["rules"] == []

    def test_full_valid(self):
        result = validate_policy_document(
            _doc(
                rules=[
                    {"type": "requirement", "match": ["litestar>=2.0,<3", "requests"]},
                    {
                        "type": "project_name",
                        "match": ["Internal-*"],
                        "pattern_kind": "glob",
                    },
                    {"type": "cooldown", "days": 7},
                    {"type": "python_version", "target": "3.11"},
                ],
            )
        )
        # Requirement strings are normalized; name patterns lowercased.
        assert result["rules"][0]["match"][0].startswith("litestar")
        assert result["rules"][1]["match"] == ["internal-*"]

    @pytest.mark.parametrize(
        "document",
        [
            "not-a-dict",
            {"schema_version": 2, "name": "p", "mode": "denylist"},
            {"schema_version": 1, "name": "", "mode": "denylist"},
            {"schema_version": 1, "name": 5, "mode": "denylist"},
            {"schema_version": 1, "name": "p", "description": 5, "mode": "denylist"},
            {"schema_version": 1, "name": "p", "mode": "bogus"},
            {"schema_version": 1, "name": "p", "mode": "denylist", "rules": {}},
        ],
    )
    def test_top_level_invalid(self, document):
        with pytest.raises(PolicyValidationError):
            validate_policy_document(document)

    @pytest.mark.parametrize(
        "rule",
        [
            "not-a-dict",
            {"type": "unknown"},
            {"type": "requirement", "match": []},
            {"type": "requirement", "match": "x"},
            {"type": "requirement", "match": [""]},
            {"type": "requirement", "match": [5]},
            {"type": "requirement", "match": ["not a valid !! requirement"]},
            {"type": "requirement", "match": ["foo @ https://example.com/foo.whl"]},
            {"type": "requirement", "match": ['foo; python_version < "3.11"']},
            {"type": "requirement", "match": ["foo[extra]"]},
            {"type": "project_name", "match": []},
            {"type": "project_name", "match": "x"},
            {"type": "project_name", "match": [""]},
            {"type": "project_name", "match": ["x"], "pattern_kind": "exact"},
            {"type": "cooldown", "days": "7"},
            {"type": "cooldown", "days": True},
            {"type": "cooldown", "days": -1},
            {"type": "cooldown", "days": 99999},
            {"type": "python_version", "target": "3"},
            {"type": "python_version", "target": 3.11},
        ],
    )
    def test_rule_invalid(self, rule):
        with pytest.raises(PolicyValidationError):
            validate_policy_document(_doc(rules=[rule]))

    def test_requirement_normalized(self):
        result = validate_policy_document(
            _doc(rules=[{"type": "requirement", "match": ["Litestar >= 2.0"]}])
        )
        # Requirement() collapses whitespace; case is preserved here but
        # matching is case-insensitive (canonicalized) at filter time.
        assert result["rules"][0]["match"] == ["Litestar>=2.0"]

    def test_project_name_defaults_glob(self):
        result = validate_policy_document(
            _doc(rules=[{"type": "project_name", "match": ["internal-*"]}])
        )
        assert result["rules"][0]["pattern_kind"] == "glob"

    def test_project_name_canonicalized(self):
        # Patterns are canonicalized (``_`` -> ``-``) so they match the
        # canonical names tested against them; the ``*`` wildcard is preserved.
        result = validate_policy_document(
            _doc(
                rules=[
                    {
                        "type": "project_name",
                        "match": ["Internal_Pkg*"],
                        "pattern_kind": "prefix",
                    }
                ]
            )
        )
        assert result["rules"][0]["match"] == ["internal-pkg*"]

    def test_cooldown_boundary_zero_ok(self):
        result = validate_policy_document(_doc(rules=[{"type": "cooldown", "days": 0}]))
        assert result["rules"] == [{"type": "cooldown", "days": 0}]


class TestSerializeRoundTrip:
    def test_round_trip(self, db_request):
        policy = FilteredIndexPolicyFactory.create(
            name="My Policy",
            description="desc",
            mode=FilterMode.Allowlist,
            rules=[
                {"type": "requirement", "match": ["requests>=2"]},
                {"type": "cooldown", "days": 3},
            ],
        )
        document = serialize_policy(policy)
        assert document["schema_version"] == 1
        assert "public_id" not in document
        revalidated = validate_policy_document(document)
        assert revalidated["mode"] == FilterMode.Allowlist
        assert revalidated["rules"] == policy.rules
