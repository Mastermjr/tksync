"""
Tests for tw_gitlab_sync.mapping.FieldMapper.

@decision DEC-SYNC-MAP-001
@title Test strategy for FieldMapper: no mocks, direct assertion on dict outputs
@status accepted
@rationale FieldMapper operates purely on Python dicts with no external I/O or API calls.
           No mocking needed -- tests assert directly on the return values of task_to_gitlab(),
           gitlab_to_task(), and diff_fields(). Fake config dataclasses substitute for the real
           Config object (which lives in the parallel w1a-config worktree) without coupling these
           tests to the config module. This follows Sacred Practice #5 (real implementations, not mocks).

Covers:
- task_to_gitlab(): TW task dict -> GitLab issue fields
- gitlab_to_task(): GitLab issue dict -> TW task fields
- diff_fields(): detect changed fields between two TW task dicts
- Roundtrip consistency (task -> gitlab -> task preserves values)
- Priority mapping in both directions
- Tag prefix handling (apply/strip)
- Exclusion of internal tags (gitlab, _gl_sync, etc.)
- Edge cases: missing fields, None values, empty tags
- Custom priority labels from config
"""

import pytest
from dataclasses import dataclass, field
from typing import Optional

from tw_gitlab_sync.mapping import FieldMapper


# ---------------------------------------------------------------------------
# Test config fixture
# ---------------------------------------------------------------------------

@dataclass
class MappingConfig:
    priority_high: str = "priority::high"
    priority_medium: str = "priority::medium"
    priority_low: str = "priority::low"
    tag_prefix: str = ""


@dataclass
class FakeConfig:
    mapping: MappingConfig = field(default_factory=MappingConfig)


@pytest.fixture
def default_config():
    """Config with default priority labels and no tag prefix."""
    return FakeConfig()


@pytest.fixture
def prefixed_config():
    """Config with a tag prefix for GitLab label isolation."""
    cfg = FakeConfig()
    cfg.mapping.tag_prefix = "tw:"
    return cfg


@pytest.fixture
def custom_priority_config():
    """Config with non-default priority label names."""
    cfg = FakeConfig()
    cfg.mapping.priority_high = "prio-high"
    cfg.mapping.priority_medium = "prio-med"
    cfg.mapping.priority_low = "prio-low"
    return cfg


@pytest.fixture
def mapper(default_config):
    return FieldMapper(default_config)


@pytest.fixture
def prefix_mapper(prefixed_config):
    return FieldMapper(prefixed_config)


# ---------------------------------------------------------------------------
# task_to_gitlab: basic field mapping
# ---------------------------------------------------------------------------

class TestTaskToGitlab:
    def test_description_maps_to_title(self, mapper):
        task = {"description": "Fix the bug"}
        result = mapper.task_to_gitlab(task)
        assert result["title"] == "Fix the bug"

    def test_pending_status_maps_to_opened(self, mapper):
        task = {"description": "X", "status": "pending"}
        result = mapper.task_to_gitlab(task)
        assert result["state"] == "opened"

    def test_completed_status_maps_to_closed(self, mapper):
        task = {"description": "X", "status": "completed"}
        result = mapper.task_to_gitlab(task)
        assert result["state"] == "closed"

    def test_deleted_status_maps_to_closed(self, mapper):
        task = {"description": "X", "status": "deleted"}
        result = mapper.task_to_gitlab(task)
        assert result["state"] == "closed"

    def test_waiting_status_maps_to_opened(self, mapper):
        task = {"description": "X", "status": "waiting"}
        result = mapper.task_to_gitlab(task)
        assert result["state"] == "opened"

    def test_priority_high_maps_to_label(self, mapper):
        task = {"description": "X", "priority": "H"}
        result = mapper.task_to_gitlab(task)
        assert "priority::high" in result["labels"]

    def test_priority_medium_maps_to_label(self, mapper):
        task = {"description": "X", "priority": "M"}
        result = mapper.task_to_gitlab(task)
        assert "priority::medium" in result["labels"]

    def test_priority_low_maps_to_label(self, mapper):
        task = {"description": "X", "priority": "L"}
        result = mapper.task_to_gitlab(task)
        assert "priority::low" in result["labels"]

    def test_no_priority_produces_no_priority_label(self, mapper):
        task = {"description": "X"}
        result = mapper.task_to_gitlab(task)
        # None of the default priority labels should be present
        labels = result.get("labels", [])
        assert "priority::high" not in labels
        assert "priority::medium" not in labels
        assert "priority::low" not in labels

    def test_due_date_maps_correctly(self, mapper):
        task = {"description": "X", "due": "20260318T120000Z"}
        result = mapper.task_to_gitlab(task)
        # due_date must be YYYY-MM-DD format
        assert result["due_date"] == "2026-03-18"

    def test_none_due_produces_no_due_date(self, mapper):
        task = {"description": "X", "due": None}
        result = mapper.task_to_gitlab(task)
        assert result.get("due_date") is None

    def test_missing_due_produces_no_due_date(self, mapper):
        task = {"description": "X"}
        result = mapper.task_to_gitlab(task)
        assert "due_date" not in result or result.get("due_date") is None

    def test_tags_map_to_labels(self, mapper):
        task = {"description": "X", "tags": ["backend", "urgent"]}
        result = mapper.task_to_gitlab(task)
        assert "backend" in result["labels"]
        assert "urgent" in result["labels"]

    def test_gitlab_tag_excluded_from_labels(self, mapper):
        task = {"description": "X", "tags": ["gitlab", "backend"]}
        result = mapper.task_to_gitlab(task)
        assert "gitlab" not in result["labels"]
        assert "backend" in result["labels"]

    def test_internal_sync_tag_excluded(self, mapper):
        task = {"description": "X", "tags": ["_gl_sync", "backend"]}
        result = mapper.task_to_gitlab(task)
        assert "_gl_sync" not in result["labels"]
        assert "backend" in result["labels"]

    def test_empty_tags_list(self, mapper):
        task = {"description": "X", "tags": []}
        result = mapper.task_to_gitlab(task)
        # Should have no user tags in labels (but might have priority labels if set)
        labels = result.get("labels", [])
        assert isinstance(labels, list)

    def test_tags_with_prefix_applied(self, prefix_mapper):
        task = {"description": "X", "tags": ["backend", "urgent"]}
        result = prefix_mapper.task_to_gitlab(task)
        assert "tw:backend" in result["labels"]
        assert "tw:urgent" in result["labels"]
        # Non-prefixed versions should not appear
        assert "backend" not in result["labels"]
        assert "urgent" not in result["labels"]

    def test_priority_and_tags_combined_in_labels(self, mapper):
        task = {"description": "X", "priority": "H", "tags": ["backend"]}
        result = mapper.task_to_gitlab(task)
        assert "priority::high" in result["labels"]
        assert "backend" in result["labels"]

    def test_custom_priority_labels(self, custom_priority_config):
        mapper = FieldMapper(custom_priority_config)
        task = {"description": "X", "priority": "H"}
        result = mapper.task_to_gitlab(task)
        assert "prio-high" in result["labels"]

    def test_missing_description_handled(self, mapper):
        # Shouldn't crash; title should be empty string or absent
        task = {}
        result = mapper.task_to_gitlab(task)
        assert "title" in result  # key present, even if empty


# ---------------------------------------------------------------------------
# gitlab_to_task: reverse mapping
# ---------------------------------------------------------------------------

class TestGitlabToTask:
    def test_title_maps_to_description(self, mapper):
        issue = {"title": "Fix the bug", "state": "opened", "labels": []}
        result = mapper.gitlab_to_task(issue)
        assert result["description"] == "Fix the bug"

    def test_opened_state_maps_to_pending(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": []}
        result = mapper.gitlab_to_task(issue)
        assert result["status"] == "pending"

    def test_closed_state_maps_to_completed(self, mapper):
        issue = {"title": "X", "state": "closed", "labels": []}
        result = mapper.gitlab_to_task(issue)
        assert result["status"] == "completed"

    def test_priority_label_maps_to_high(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["priority::high"]}
        result = mapper.gitlab_to_task(issue)
        assert result["priority"] == "H"

    def test_priority_label_maps_to_medium(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["priority::medium"]}
        result = mapper.gitlab_to_task(issue)
        assert result["priority"] == "M"

    def test_priority_label_maps_to_low(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["priority::low"]}
        result = mapper.gitlab_to_task(issue)
        assert result["priority"] == "L"

    def test_no_priority_label_no_priority(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["backend"]}
        result = mapper.gitlab_to_task(issue)
        # priority should be absent or None
        assert result.get("priority") is None or "priority" not in result

    def test_non_priority_labels_become_tags(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["backend", "urgent"]}
        result = mapper.gitlab_to_task(issue)
        assert "backend" in result["tags"]
        assert "urgent" in result["tags"]

    def test_priority_label_not_included_in_tags(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": ["priority::high", "backend"]}
        result = mapper.gitlab_to_task(issue)
        assert "priority::high" not in result["tags"]
        assert "backend" in result["tags"]

    def test_due_date_maps_to_due(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": [], "due_date": "2026-03-18"}
        result = mapper.gitlab_to_task(issue)
        assert result["due"] == "2026-03-18"

    def test_none_due_date_handled(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": [], "due_date": None}
        result = mapper.gitlab_to_task(issue)
        assert result.get("due") is None

    def test_missing_due_date_handled(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": []}
        result = mapper.gitlab_to_task(issue)
        assert "due" not in result or result.get("due") is None

    def test_prefix_stripped_from_tags(self, prefix_mapper):
        issue = {"title": "X", "state": "opened", "labels": ["tw:backend", "tw:urgent"]}
        result = prefix_mapper.gitlab_to_task(issue)
        assert "backend" in result["tags"]
        assert "urgent" in result["tags"]
        assert "tw:backend" not in result["tags"]

    def test_non_prefixed_labels_excluded_when_prefix_configured(self, prefix_mapper):
        """Labels without the prefix are ignored (don't pollute TW tags) when prefix is set."""
        issue = {"title": "X", "state": "opened", "labels": ["backend", "tw:frontend"]}
        result = prefix_mapper.gitlab_to_task(issue)
        # "backend" has no prefix, should NOT be imported
        assert "backend" not in result["tags"]
        assert "frontend" in result["tags"]

    def test_custom_priority_labels_reverse(self, custom_priority_config):
        mapper = FieldMapper(custom_priority_config)
        issue = {"title": "X", "state": "opened", "labels": ["prio-high"]}
        result = mapper.gitlab_to_task(issue)
        assert result["priority"] == "H"

    def test_empty_labels(self, mapper):
        issue = {"title": "X", "state": "opened", "labels": []}
        result = mapper.gitlab_to_task(issue)
        assert result["tags"] == []
        assert result.get("priority") is None or "priority" not in result


# ---------------------------------------------------------------------------
# Roundtrip consistency
# ---------------------------------------------------------------------------

class TestRoundtrip:
    def test_description_roundtrip(self, mapper):
        task = {"description": "Implement feature X", "status": "pending", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["description"] == task["description"]

    def test_status_pending_roundtrip(self, mapper):
        task = {"description": "X", "status": "pending", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["status"] == "pending"

    def test_status_completed_roundtrip(self, mapper):
        task = {"description": "X", "status": "completed", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["status"] == "completed"

    def test_priority_high_roundtrip(self, mapper):
        task = {"description": "X", "status": "pending", "priority": "H", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["priority"] == "H"

    def test_priority_medium_roundtrip(self, mapper):
        task = {"description": "X", "status": "pending", "priority": "M", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["priority"] == "M"

    def test_priority_low_roundtrip(self, mapper):
        task = {"description": "X", "status": "pending", "priority": "L", "tags": []}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["priority"] == "L"

    def test_tags_roundtrip_no_prefix(self, mapper):
        task = {"description": "X", "status": "pending", "tags": ["backend", "urgent"]}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert set(recovered["tags"]) == {"backend", "urgent"}

    def test_tags_roundtrip_with_prefix(self, prefix_mapper):
        task = {"description": "X", "status": "pending", "tags": ["backend", "urgent"]}
        gitlab = prefix_mapper.task_to_gitlab(task)
        recovered = prefix_mapper.gitlab_to_task(gitlab)
        assert set(recovered["tags"]) == {"backend", "urgent"}

    def test_due_date_roundtrip(self, mapper):
        # GitLab stores YYYY-MM-DD; after roundtrip we get back YYYY-MM-DD
        task = {"description": "X", "status": "pending", "tags": [], "due": "20260318T120000Z"}
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        # The recovered due might be in ISO date form, not TW's compact form
        # Both "2026-03-18" and "20260318T120000Z" represent the same day
        due = recovered.get("due")
        assert due is not None
        assert "2026-03-18" in due or due.startswith("20260318")

    def test_full_task_roundtrip(self, mapper):
        """Full roundtrip preserves all fields."""
        task = {
            "description": "Implement login",
            "status": "pending",
            "priority": "H",
            "tags": ["backend", "auth"],
            "due": "20260401T000000Z",
        }
        gitlab = mapper.task_to_gitlab(task)
        recovered = mapper.gitlab_to_task(gitlab)
        assert recovered["description"] == task["description"]
        assert recovered["status"] == "pending"
        assert recovered["priority"] == "H"
        assert "backend" in recovered["tags"]
        assert "auth" in recovered["tags"]
        assert recovered.get("due") is not None


# ---------------------------------------------------------------------------
# diff_fields
# ---------------------------------------------------------------------------

class TestDiffFields:
    def test_no_changes_empty_diff(self, mapper):
        task = {"description": "X", "status": "pending", "priority": "H", "tags": ["a"]}
        diff = mapper.diff_fields(task, task)
        assert diff == []

    def test_description_change_detected(self, mapper):
        old = {"description": "Old title", "status": "pending", "tags": []}
        new = {"description": "New title", "status": "pending", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "description" in field_names

    def test_status_change_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": []}
        new = {"description": "X", "status": "completed", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "status" in field_names

    def test_priority_change_detected(self, mapper):
        old = {"description": "X", "status": "pending", "priority": "M", "tags": []}
        new = {"description": "X", "status": "pending", "priority": "H", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "priority" in field_names

    def test_tag_change_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": ["a", "b"]}
        new = {"description": "X", "status": "pending", "tags": ["a", "c"]}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "tags" in field_names

    def test_due_change_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": [], "due": "20260318T000000Z"}
        new = {"description": "X", "status": "pending", "tags": [], "due": "20260401T000000Z"}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "due" in field_names

    def test_diff_returns_old_and_new_values(self, mapper):
        old = {"description": "Old", "status": "pending", "tags": []}
        new = {"description": "New", "status": "pending", "tags": []}
        diff = mapper.diff_fields(old, new)
        desc_change = next(d for d in diff if d[0] == "description")
        assert desc_change[1] == "Old"
        assert desc_change[2] == "New"

    def test_priority_added_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": []}
        new = {"description": "X", "status": "pending", "priority": "H", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "priority" in field_names

    def test_priority_removed_detected(self, mapper):
        old = {"description": "X", "status": "pending", "priority": "H", "tags": []}
        new = {"description": "X", "status": "pending", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "priority" in field_names

    def test_due_added_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": []}
        new = {"description": "X", "status": "pending", "tags": [], "due": "20260318T000000Z"}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "due" in field_names

    def test_due_removed_detected(self, mapper):
        old = {"description": "X", "status": "pending", "tags": [], "due": "20260318T000000Z"}
        new = {"description": "X", "status": "pending", "tags": []}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "due" in field_names

    def test_multiple_changes_all_detected(self, mapper):
        old = {"description": "Old", "status": "pending", "priority": "M", "tags": ["a"]}
        new = {"description": "New", "status": "completed", "priority": "H", "tags": ["b"]}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "description" in field_names
        assert "status" in field_names
        assert "priority" in field_names
        assert "tags" in field_names

    def test_non_mapped_fields_ignored(self, mapper):
        """Fields not in the mapping (e.g., uuid, urgency) should not appear in diff."""
        old = {"description": "X", "status": "pending", "tags": [], "uuid": "abc-123", "urgency": 5.0}
        new = {"description": "X", "status": "pending", "tags": [], "uuid": "abc-123", "urgency": 9.0}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "urgency" not in field_names
        assert "uuid" not in field_names

    def test_tag_order_change_not_detected(self, mapper):
        """Tag reordering without actual content change should not be a diff."""
        old = {"description": "X", "status": "pending", "tags": ["a", "b", "c"]}
        new = {"description": "X", "status": "pending", "tags": ["c", "a", "b"]}
        diff = mapper.diff_fields(old, new)
        field_names = [d[0] for d in diff]
        assert "tags" not in field_names


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_none_priority_no_crash(self, mapper):
        task = {"description": "X", "priority": None, "tags": []}
        result = mapper.task_to_gitlab(task)
        assert isinstance(result, dict)

    def test_none_tags_treated_as_empty(self, mapper):
        task = {"description": "X", "tags": None}
        result = mapper.task_to_gitlab(task)
        # Should not crash; labels should not include None values
        labels = result.get("labels", [])
        assert None not in labels

    def test_tags_with_internal_prefix_excluded(self, mapper):
        """Tags starting with _ are internal and should not sync."""
        task = {"description": "X", "tags": ["_gl_sync", "_internal", "real-tag"]}
        result = mapper.task_to_gitlab(task)
        assert "_gl_sync" not in result["labels"]
        assert "_internal" not in result["labels"]
        assert "real-tag" in result["labels"]

    def test_gitlab_to_task_with_no_labels(self, mapper):
        issue = {"title": "X", "state": "opened"}
        result = mapper.gitlab_to_task(issue)
        assert result["tags"] == []

    def test_diff_with_empty_dicts(self, mapper):
        diff = mapper.diff_fields({}, {})
        assert diff == []

    def test_description_empty_string(self, mapper):
        task = {"description": ""}
        result = mapper.task_to_gitlab(task)
        assert result["title"] == ""
