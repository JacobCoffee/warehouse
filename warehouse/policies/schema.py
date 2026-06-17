# SPDX-License-Identifier: Apache-2.0

"""Validation + (de)serialization for the Filtered Index Policy JSON document.

The document is the canonical, portable representation of a policy used for
import/export and sharing. It is validated manually (``jsonschema`` is only a
transitive dependency) and intentionally excludes server-owned fields
(``public_id``, ``id``, timestamps, organization binding) so documents are
remixable across organizations.

Projects are expressed as PEP 508 requirements (``name`` with an optional
version specifier, e.g. ``litestar>=2.0,<3``), so a policy reads like a
``requirements.txt``. A separate ``project_name`` rule supports wildcard/prefix
name matching for cases a requirement can't express (e.g. ``internal-*``).
"""

from __future__ import annotations

import re
import typing

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from warehouse.policies.models import FilterMode

SCHEMA_VERSION = 1

_RULE_TYPES = {"requirement", "project_name", "cooldown", "python_version"}
_PATTERN_KINDS = {"prefix", "glob"}
_MAX_COOLDOWN_DAYS = 3650
_PYTHON_VERSION_RE = re.compile(r"^\d+\.\d+$")

if typing.TYPE_CHECKING:
    from warehouse.policies.models import FilteredIndexPolicy


class PolicyValidationError(ValueError):
    """Raised when a policy document fails validation."""


def _validate_requirement_rule(rule: dict) -> dict:
    match = rule.get("match")
    if not isinstance(match, list) or not match:
        raise PolicyValidationError(
            "requirement rule requires a non-empty 'match' list"
        )
    normalized = []
    for entry in match:
        if not isinstance(entry, str) or not entry.strip():
            raise PolicyValidationError("requirement entries must be strings")
        try:
            requirement = Requirement(entry)
        except InvalidRequirement as exc:
            raise PolicyValidationError(
                f"invalid requirement {entry!r}: {exc}"
            ) from None
        if requirement.url is not None:
            raise PolicyValidationError("requirement entries may not include a URL")
        # Markers and extras aren't evaluated by the filter engine, so accepting
        # them would silently mean something other than what the policy says.
        if requirement.marker is not None:
            raise PolicyValidationError(
                "requirement entries may not include environment markers"
            )
        if requirement.extras:
            raise PolicyValidationError("requirement entries may not include extras")
        normalized.append(str(requirement))
    return {"type": "requirement", "match": normalized}


def _validate_project_name_rule(rule: dict) -> dict:
    match = rule.get("match")
    if not isinstance(match, list) or not match:
        raise PolicyValidationError(
            "project_name rule requires a non-empty 'match' list"
        )
    if not all(isinstance(name, str) and name for name in match):
        raise PolicyValidationError("project_name 'match' entries must be strings")
    pattern_kind = rule.get("pattern_kind", "glob")
    if pattern_kind not in _PATTERN_KINDS:
        raise PolicyValidationError(
            f"project_name 'pattern_kind' must be one of {sorted(_PATTERN_KINDS)}"
        )
    return {
        "type": "project_name",
        # Canonicalize so patterns match the canonical names they're tested
        # against (``internal_pkg*`` -> ``internal-pkg*``); ``*`` is preserved.
        "match": [canonicalize_name(name) for name in match],
        "pattern_kind": pattern_kind,
    }


def _validate_cooldown_rule(rule: dict) -> dict:
    days = rule.get("days")
    if not isinstance(days, int) or isinstance(days, bool):
        raise PolicyValidationError("cooldown rule 'days' must be an integer")
    if not 0 <= days <= _MAX_COOLDOWN_DAYS:
        raise PolicyValidationError(
            f"cooldown 'days' must be between 0 and {_MAX_COOLDOWN_DAYS}"
        )
    return {"type": "cooldown", "days": days}


def _validate_python_version_rule(rule: dict) -> dict:
    target = rule.get("target")
    if not isinstance(target, str) or not _PYTHON_VERSION_RE.match(target):
        raise PolicyValidationError(
            "python_version rule 'target' must be a 'X.Y' version string"
        )
    return {"type": "python_version", "target": target}


_RULE_VALIDATORS = {
    "requirement": _validate_requirement_rule,
    "project_name": _validate_project_name_rule,
    "cooldown": _validate_cooldown_rule,
    "python_version": _validate_python_version_rule,
}


def _validate_rule(rule: object) -> dict:
    if not isinstance(rule, dict):
        raise PolicyValidationError("each rule must be an object")
    rule_type = rule.get("type")
    if rule_type not in _RULE_TYPES:
        raise PolicyValidationError(
            f"unknown rule type {rule_type!r}; expected one of {sorted(_RULE_TYPES)}"
        )
    return _RULE_VALIDATORS[rule_type](rule)


def validate_policy_document(document: object) -> dict:
    """Validate a policy document and return a normalized ``dict``.

    The returned dict contains ``name``, ``description``, ``mode``, and
    ``rules`` ready to assign to a :class:`FilteredIndexPolicy`.
    """
    if not isinstance(document, dict):
        raise PolicyValidationError("policy document must be a JSON object")

    if document.get("schema_version") != SCHEMA_VERSION:
        raise PolicyValidationError(
            f"unsupported schema_version; expected {SCHEMA_VERSION}"
        )

    name = document.get("name")
    if not isinstance(name, str) or not name:
        raise PolicyValidationError("policy 'name' is required")

    description = document.get("description")
    if description is not None and not isinstance(description, str):
        raise PolicyValidationError("policy 'description' must be a string")

    mode = document.get("mode")
    try:
        mode = FilterMode(mode)  # type: ignore[arg-type]
    except ValueError:
        raise PolicyValidationError(
            f"policy 'mode' must be one of {[m.value for m in FilterMode]}"
        ) from None

    rules = document.get("rules", [])
    if not isinstance(rules, list):
        raise PolicyValidationError("policy 'rules' must be a list")

    return {
        "name": name,
        "description": description,
        "mode": mode,
        "rules": [_validate_rule(rule) for rule in rules],
    }


def serialize_policy(policy: FilteredIndexPolicy) -> dict:
    """Serialize a policy to its portable JSON document form."""
    return {
        "schema_version": SCHEMA_VERSION,
        "name": policy.name,
        "description": policy.description,
        "mode": policy.mode.value,
        "rules": list(policy.rules),
    }
