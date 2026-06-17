# SPDX-License-Identifier: Apache-2.0

"""Filter engine for Filtered Index Views.

Given a resolved :class:`~warehouse.policies.models.FilteredIndexPolicy`, decide
which projects appear in the index and which release files are installable.

Projects are matched by PEP 508 requirements (name + optional version
specifier) and/or by wildcard ``project_name`` patterns. ``cooldown`` and
``python_version`` are orthogonal restrictions that always *remove* files
regardless of mode.

Python-version filtering is intentionally *coarse*: it matches the wheel's
python tag (``cp311`` / ``py3`` / ``abi3``) and ``requires-python`` rather than
performing full :mod:`packaging.tags` platform resolution. sdists and files with
unparsable names are kept.
"""

from __future__ import annotations

import datetime
import fnmatch
import re
import typing

from packaging.requirements import Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)

from warehouse.policies.models import FilterMode

if typing.TYPE_CHECKING:
    from warehouse.packaging.models import File
    from warehouse.policies.models import FilteredIndexPolicy

_INTERP_RE = re.compile(r"^([a-z]+)(\d*)$")

# Errors raised by ``parse_wheel_filename`` for a malformed wheel name.
_WHEEL_PARSE_ERRORS = (InvalidWheelFilename, ValueError)


def cooldown_days(policy: FilteredIndexPolicy) -> int | None:
    """Return the cooldown window in days, or None if the policy has no cooldown."""
    for rule in policy.rules:
        if rule.get("type") == "cooldown":
            return rule["days"]
    return None


def python_target(policy: FilteredIndexPolicy) -> str | None:
    """Return the target Python version (``X.Y``), or None if not constrained."""
    for rule in policy.rules:
        if rule.get("type") == "python_version":
            return rule["target"]
    return None


def policy_cutoff(policy, now):
    """Return the cooldown cutoff datetime for ``policy`` given ``now``, or None.

    ``now`` must be a naive UTC datetime to match ``File.upload_time``.
    """
    days = cooldown_days(policy)
    if days is None:
        return None
    return now - datetime.timedelta(days=days)


def _requirements(policy: FilteredIndexPolicy):
    for rule in policy.rules:
        if rule.get("type") == "requirement":
            for entry in rule["match"]:
                yield Requirement(entry)


def _name_patterns(policy: FilteredIndexPolicy):
    for rule in policy.rules:
        if rule.get("type") == "project_name":
            kind = rule.get("pattern_kind", "glob")
            for pattern in rule["match"]:
                yield kind, pattern


def _name_pattern_matches(policy: FilteredIndexPolicy, normalized_name: str) -> bool:
    for kind, pattern in _name_patterns(policy):
        if kind == "prefix" and normalized_name.startswith(pattern):
            return True
        if kind == "glob" and fnmatch.fnmatch(normalized_name, pattern):
            return True
    return False


def _release_matched(policy, normalized_name, version) -> bool:
    """Whether a specific release is named by the policy's project set."""
    if _name_pattern_matches(policy, normalized_name):
        return True
    for req in _requirements(policy):
        if canonicalize_name(req.name) != normalized_name:
            continue
        if not req.specifier or req.specifier.contains(version, prereleases=True):
            return True
    return False


def project_visible(policy: FilteredIndexPolicy, normalized_name: str) -> bool:
    """Return whether a project should appear in the index under the policy.

    A denylist hides a project only when *every* release is excluded — i.e. a
    name pattern matches, or a requirement names it with no version specifier.
    Version-constrained requirements keep the project listed; the excluded
    releases are filtered out of the detail view.
    """
    name_pattern = _name_pattern_matches(policy, normalized_name)
    requirement_named = False
    requirement_unbounded = False
    for req in _requirements(policy):
        if canonicalize_name(req.name) == normalized_name:
            requirement_named = True
            if not req.specifier:
                requirement_unbounded = True

    if policy.mode == FilterMode.Allowlist:
        return name_pattern or requirement_named
    return not (name_pattern or requirement_unbounded)


def filter_index_projects(projects: list[dict], policy: FilteredIndexPolicy) -> list:
    """Filter the simple-index project list (dicts with a ``name`` key)."""
    return [
        project
        for project in projects
        if project_visible(policy, canonicalize_name(project["name"]))
    ]


def _wheel_supports_python(tags, target: str) -> bool:
    target_major, target_minor = target.split(".")
    for tag in tags:
        match = _INTERP_RE.match(tag.interpreter)
        if match is None:
            continue
        digits = match.group(2)
        if not digits:
            continue
        # ``py3`` / ``cp3`` (major only) supports any matching 3.x.
        if digits == target_major:
            return True
        major, minor = digits[0], digits[1:]
        if major != target_major or not minor:
            continue
        if tag.abi == "abi3":
            # Stable ABI wheels are forward-compatible from their minimum.
            if int(minor) <= int(target_minor):
                return True
        elif minor == target_minor:
            return True
    return False


def _python_compatible(file: File, target: str) -> bool:
    requires_python = file.release.requires_python
    if requires_python:
        try:
            if not SpecifierSet(requires_python).contains(target, prereleases=True):
                return False
        except InvalidSpecifier:
            # Malformed metadata: don't hide the file on our account.
            pass

    if file.filename.endswith(".whl"):
        try:
            _, _, _, tags = parse_wheel_filename(file.filename)
        except _WHEEL_PARSE_ERRORS:
            return True
        return _wheel_supports_python(tags, target)

    # sdists and other artifacts carry no tags; keep them.
    return True


def filter_files(policy, files, normalized_name, *, cutoff=None):
    """Return the subset of ``files`` installable under ``policy``.

    A file is kept when its release passes the project/version match for the
    policy mode *and* the orthogonal cooldown / python-version restrictions.
    ``cutoff`` is the precomputed cooldown cutoff datetime (or None).
    """
    target = python_target(policy)
    allowlist = policy.mode == FilterMode.Allowlist
    result = []
    for file in files:
        matched = _release_matched(policy, normalized_name, file.release.version)
        if allowlist and not matched:
            continue
        if not allowlist and matched:
            continue
        if cutoff is not None and file.upload_time > cutoff:
            continue
        if target is not None and not _python_compatible(file, target):
            continue
        result.append(file)
    return result
