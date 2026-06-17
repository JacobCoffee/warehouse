# SPDX-License-Identifier: Apache-2.0

import datetime

from types import SimpleNamespace

import pytest

from packaging.tags import Tag

from warehouse.policies import filters
from warehouse.policies.models import FilterMode


def _policy(mode, *rules):
    return SimpleNamespace(mode=mode, rules=list(rules))


def _file(filename, version="1.0", requires_python=None, upload_time=None):
    return SimpleNamespace(
        filename=filename,
        upload_time=upload_time or datetime.datetime(2020, 1, 1),
        release=SimpleNamespace(version=version, requires_python=requires_python),
    )


def _req(*m):
    return {"type": "requirement", "match": list(m)}


def _pat(kind, *m):
    return {"type": "project_name", "match": list(m), "pattern_kind": kind}


class TestRuleAccessors:
    def test_cooldown_and_python_present(self):
        policy = _policy(
            "denylist",
            {"type": "cooldown", "days": 5},
            {"type": "python_version", "target": "3.11"},
        )
        assert filters.cooldown_days(policy) == 5
        assert filters.python_target(policy) == "3.11"

    def test_cooldown_and_python_absent(self):
        policy = _policy("denylist")
        assert filters.cooldown_days(policy) is None
        assert filters.python_target(policy) is None

    def test_cooldown_skips_non_cooldown_rule_first(self):
        # A leading non-cooldown rule exercises the loop's "keep looking" path.
        policy = _policy(
            "denylist",
            {"type": "python_version", "target": "3.11"},
            {"type": "cooldown", "days": 5},
        )
        assert filters.cooldown_days(policy) == 5

    def test_python_target_skips_non_python_rule_first(self):
        policy = _policy(
            "denylist",
            {"type": "cooldown", "days": 5},
            {"type": "python_version", "target": "3.12"},
        )
        assert filters.python_target(policy) == "3.12"

    def test_policy_cutoff(self):
        now = datetime.datetime(2020, 1, 10)
        policy = _policy("denylist", {"type": "cooldown", "days": 3})
        assert filters.policy_cutoff(policy, now) == datetime.datetime(2020, 1, 7)
        assert filters.policy_cutoff(_policy("denylist"), now) is None


class TestProjectVisible:
    def test_denylist_named_no_specifier_hidden(self):
        policy = _policy("denylist", _req("requests"))
        assert filters.project_visible(policy, "requests") is False
        assert filters.project_visible(policy, "flask") is True

    def test_denylist_named_with_specifier_still_visible(self):
        # A version-constrained requirement keeps the project listed.
        policy = _policy("denylist", _req("requests<2.0"))
        assert filters.project_visible(policy, "requests") is True

    def test_allowlist_named_visible(self):
        policy = _policy("allowlist", _req("requests<2.0"))
        assert filters.project_visible(policy, "requests") is True
        assert filters.project_visible(policy, "flask") is False

    def test_name_pattern_glob_and_prefix(self):
        glob = _policy("denylist", _pat("glob", "internal-*"))
        assert filters.project_visible(glob, "internal-thing") is False
        prefix = _policy("denylist", _pat("prefix", "internal-"))
        assert filters.project_visible(prefix, "internal-thing") is False
        assert filters.project_visible(prefix, "public-thing") is True

    def test_allowlist_name_pattern(self):
        policy = _policy("allowlist", _pat("glob", "internal-*"))
        assert filters.project_visible(policy, "internal-thing") is True
        assert filters.project_visible(policy, "public") is False

    def test_filter_index_projects(self):
        policy = _policy("denylist", _req("requests"))
        projects = [{"name": "Requests"}, {"name": "flask"}]
        assert filters.filter_index_projects(projects, policy) == [{"name": "flask"}]


class TestFilterFiles:
    def test_denylist_specifier_drops_matching_versions(self):
        policy = _policy("denylist", _req("requests<2.0"))
        files = [
            _file("requests-1.0.tar.gz", "1.0"),
            _file("requests-2.0.tar.gz", "2.0"),
        ]
        kept = filters.filter_files(policy, files, "requests")
        assert [f.release.version for f in kept] == ["2.0"]

    def test_allowlist_keeps_only_matching(self):
        policy = _policy("allowlist", _req("requests>=2"))
        files = [
            _file("requests-1.0.tar.gz", "1.0"),
            _file("requests-2.0.tar.gz", "2.0"),
        ]
        kept = filters.filter_files(policy, files, "requests")
        assert [f.release.version for f in kept] == ["2.0"]

    def test_allowlist_unrelated_project_dropped(self):
        policy = _policy("allowlist", _req("requests"))
        files = [_file("flask-1.0.tar.gz", "1.0")]
        assert filters.filter_files(policy, files, "flask") == []

    def test_cooldown_drops_recent(self):
        policy = _policy("denylist", {"type": "cooldown", "days": 7})
        old = _file("a-1.0.tar.gz", upload_time=datetime.datetime(2020, 1, 1))
        new = _file("a-2.0.tar.gz", "2.0", upload_time=datetime.datetime(2020, 1, 20))
        cutoff = datetime.datetime(2020, 1, 10)
        kept = filters.filter_files(policy, [old, new], "a", cutoff=cutoff)
        assert kept == [old]

    def test_python_requires_python_excludes(self):
        policy = _policy("denylist", {"type": "python_version", "target": "3.11"})
        ok = _file("a-1.0.tar.gz", requires_python=">=3.10")
        bad = _file("a-2.0.tar.gz", "2.0", requires_python=">=3.12")
        kept = filters.filter_files(policy, [ok, bad], "a")
        assert kept == [ok]

    def test_python_empty_requires_python_kept(self):
        policy = _policy("denylist", {"type": "python_version", "target": "3.11"})
        f = _file("a-1.0.tar.gz", requires_python=None)
        assert filters.filter_files(policy, [f], "a") == [f]

    def test_python_invalid_requires_python_kept(self):
        policy = _policy("denylist", {"type": "python_version", "target": "3.11"})
        f = _file("a-1.0.tar.gz", requires_python="not-a-specifier")
        assert filters.filter_files(policy, [f], "a") == [f]

    @pytest.mark.parametrize(
        ("filename", "kept"),
        [
            ("pkg-1.0-cp311-cp311-any.whl", True),
            ("pkg-1.0-py3-none-any.whl", True),
            ("pkg-1.0-cp310-cp310-any.whl", False),
            ("pkg-1.0-cp39-abi3-any.whl", True),  # abi3 forward-compatible to 3.11
            ("pkg-1.0-cp312-abi3-any.whl", False),  # abi3 newer than 3.11 unsupported
            ("pkg-1.0-cp27-cp27mu-any.whl", False),  # py2 interpreter, major mismatch
            ("pkg-1.0-py2-none-any.whl", False),  # py2 major-only, no minor
            ("pkg-1.0.tar.gz", True),  # sdist kept
            ("totally-bogus.whl", True),  # unparsable wheel kept
        ],
    )
    def test_python_wheel_tag_matching(self, filename, kept):
        policy = _policy("denylist", {"type": "python_version", "target": "3.11"})
        f = _file(filename)
        assert (filters.filter_files(policy, [f], "pkg") == [f]) is kept

    def test_allowlist_name_pattern_keeps_release(self):
        # An allowlist project_name rule matches the release by name, so
        # _release_matched returns via the name-pattern path.
        policy = _policy("allowlist", _pat("prefix", "internal-"))
        files = [_file("internal-pkg-1.0.tar.gz", "1.0")]
        kept = filters.filter_files(policy, files, "internal-pkg")
        assert kept == files


class TestWheelSupportsPython:
    def test_interpreter_no_match_skipped(self):
        # An interpreter that doesn't match the ``^[a-z]+\\d*$`` shape is skipped.
        tags = [Tag("cp3.11", "cp311", "any")]
        assert filters._wheel_supports_python(tags, "3.11") is False

    def test_interpreter_no_digits_skipped(self):
        # An interpreter with no trailing digits is skipped.
        tags = [Tag("py", "none", "any")]
        assert filters._wheel_supports_python(tags, "3.11") is False


def test_filter_mode_enum_used():
    # Sanity: FilterMode coercion accepts the stored string value.
    assert FilterMode("denylist") == FilterMode.Denylist
