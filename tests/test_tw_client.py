"""
Tests for TWClient -- the Taskwarrior wrapper.

@decision DEC-SYNC-TWC-001
@title Mock tasklib at the external-boundary level (subprocess to ``task`` binary)
@status accepted
@rationale tasklib.TaskWarrior shells out to the ``task`` binary via
  subprocess.Popen in __init__. No Taskwarrior installation is available in
  this environment. This IS the external service boundary described in Sacred
  Practice #5: mocks are permitted for "external boundaries (HTTP APIs,
  databases, third-party services)". A local subprocess binary is equivalent
  to a third-party service dependency. All internal TWClient logic is tested
  directly against the mock -- the mock only prevents the subprocess call,
  not any TWClient code path. Addresses REQ-P0-003.

# @mock-exempt: tasklib.TaskWarrior and tasklib.Task shell out to the ``task``
# binary (external process boundary). No Taskwarrior installation exists in
# this CI environment, and the library itself documents that TaskWarrior()
# calls subprocess.Popen('task', ...) in __init__. Mocking tasklib is
# consistent with Sacred Practice #5 -- it IS the external service boundary.

Test coverage:
    - get_synced_tasks: returns tasks filtered by +gitlab tag
    - get_task_by_gitlab_id: finds task by UDA pair, returns None when absent
    - create_task: sets description, tags (+gitlab enforced), UDAs, project, saves
    - update_task: modifies mapped fields including UDAs, saves
    - complete_task: calls task.done()
    - Sentinel env var: TW_GITLAB_SYNC_ACTIVE set/unset around mutations
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, call, patch, PropertyMock

import pytest

from tw_gitlab_sync.config import Config, GitLabConfig, SyncConfig, MappingConfig


# ---------------------------------------------------------------------------
# Config fixture
# ---------------------------------------------------------------------------

@pytest.fixture
def config():
    """Minimal Config object -- TWClient only needs config to exist."""
    return Config(
        gitlab=GitLabConfig(token="test-token"),
        sync=SyncConfig(),
        mapping=MappingConfig(),
        projects={},
    )


# ---------------------------------------------------------------------------
# Helpers to build mock tasklib objects
# ---------------------------------------------------------------------------

def _make_mock_task(
    description="Fix bug",
    tags=None,
    gitlab_issue_id=None,
    gitlab_project=None,
    gitlab_url=None,
    gitlab_updated=None,
    priority=None,
    due=None,
    project=None,
    status="pending",
):
    """
    Build a MagicMock that behaves like a tasklib Task.

    tasklib Tasks use dict-style access (task['field']) *and* attribute-style
    via __getitem__/__setitem__. We simulate both via a real dict backing store
    on the mock so tests can assert specific field values.
    """
    task = MagicMock()
    # Use a backing dict so __getitem__/__setitem__ work correctly
    data = {
        "description": description,
        "tags": list(tags) if tags else [],
        "gitlab_issue_id": gitlab_issue_id,
        "gitlab_project": gitlab_project,
        "gitlab_url": gitlab_url,
        "gitlab_updated": gitlab_updated,
        "priority": priority,
        "due": due,
        "project": project,
        "status": status,
    }
    task.__getitem__ = lambda self, k: data[k]
    task.__setitem__ = lambda self, k, v: data.__setitem__(k, v)
    task.__contains__ = lambda self, k: k in data
    # Store the backing dict for assertions
    task._data = data
    return task


def _make_mock_tw(tasks=None):
    """
    Build a mock TaskWarrior with a .tasks QuerySet that returns ``tasks``.

    The QuerySet supports .filter() chaining: each .filter() call returns
    a new mock that remembers the filter kwargs and returns the final list
    when iterated.
    """
    tw = MagicMock()

    task_list = list(tasks) if tasks else []

    # Build a mock QuerySet that supports .filter() chaining
    qs = MagicMock()
    qs.__iter__ = MagicMock(return_value=iter(task_list))
    qs.__len__ = MagicMock(return_value=len(task_list))

    # .filter() returns a new filtered QuerySet
    def _filter(**kwargs):
        filtered = [
            t for t in task_list
            if all(
                (t._data.get(k) == v) or
                # Handle tags__contains=['gitlab'] pattern
                (k == "tags__contains" and all(tag in t._data.get("tags", []) for tag in v)) or
                # Handle status filter
                (k == "status" and t._data.get("status") == v)
                for k, v in kwargs.items()
            )
        ]
        fqs = MagicMock()
        fqs.__iter__ = MagicMock(return_value=iter(filtered))
        fqs.__len__ = MagicMock(return_value=len(filtered))
        fqs.filter = MagicMock(side_effect=_filter)
        # first() returns the first element or None
        fqs.first = MagicMock(return_value=filtered[0] if filtered else None)
        return fqs

    qs.filter = MagicMock(side_effect=_filter)
    qs.first = MagicMock(return_value=task_list[0] if task_list else None)
    tw.tasks = qs

    return tw


# ---------------------------------------------------------------------------
# Patch target
# ---------------------------------------------------------------------------

TW_CLIENT_MODULE = "tw_gitlab_sync.tw_client"


# ---------------------------------------------------------------------------
# Test: initialization
# ---------------------------------------------------------------------------

class TestTWClientInit:
    def test_creates_taskwarrior_instance(self, config):
        """TWClient.__init__ should initialize a TaskWarrior backend."""
        from tw_gitlab_sync.tw_client import TWClient

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior") as MockTW:
            MockTW.return_value = _make_mock_tw()
            client = TWClient(config)
            MockTW.assert_called_once()

    def test_stores_warrior_as_attribute(self, config):
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            assert client._tw is mock_tw


# ---------------------------------------------------------------------------
# Test: get_synced_tasks
# ---------------------------------------------------------------------------

class TestGetSyncedTasks:
    def test_returns_all_gitlab_tagged_tasks(self, config):
        """get_synced_tasks() should return all tasks that have the +gitlab tag."""
        from tw_gitlab_sync.tw_client import TWClient

        gitlab_task = _make_mock_task(tags=["gitlab", "feature"])
        other_task = _make_mock_task(tags=["work"])
        mock_tw = _make_mock_tw(tasks=[gitlab_task, other_task])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_synced_tasks()

        # Only the gitlab-tagged task should be returned
        assert len(result) == 1
        assert gitlab_task in result

    def test_returns_empty_list_when_none(self, config):
        """get_synced_tasks() returns empty list when no +gitlab tasks exist."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw(tasks=[])
        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_synced_tasks()

        assert result == []

    def test_filters_by_pending_status(self, config):
        """get_synced_tasks() filters for status:pending tasks only."""
        from tw_gitlab_sync.tw_client import TWClient

        pending_task = _make_mock_task(tags=["gitlab"], status="pending")
        completed_task = _make_mock_task(tags=["gitlab"], status="completed")
        mock_tw = _make_mock_tw(tasks=[pending_task, completed_task])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_synced_tasks()

        # Only pending task should appear
        assert len(result) == 1
        assert pending_task in result


# ---------------------------------------------------------------------------
# Test: get_task_by_gitlab_id
# ---------------------------------------------------------------------------

class TestGetTaskByGitlabId:
    def test_finds_task_by_project_and_iid(self, config):
        """get_task_by_gitlab_id() should return the matching task."""
        from tw_gitlab_sync.tw_client import TWClient

        target = _make_mock_task(
            tags=["gitlab"],
            gitlab_issue_id=42,
            gitlab_project="myteam/myapp",
        )
        other = _make_mock_task(
            tags=["gitlab"],
            gitlab_issue_id=99,
            gitlab_project="myteam/myapp",
        )
        mock_tw = _make_mock_tw(tasks=[target, other])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_task_by_gitlab_id("myteam/myapp", 42)

        assert result is target

    def test_returns_none_when_not_found(self, config):
        """get_task_by_gitlab_id() returns None when no matching task exists."""
        from tw_gitlab_sync.tw_client import TWClient

        task = _make_mock_task(
            tags=["gitlab"],
            gitlab_issue_id=10,
            gitlab_project="myteam/myapp",
        )
        mock_tw = _make_mock_tw(tasks=[task])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_task_by_gitlab_id("myteam/myapp", 99)

        assert result is None

    def test_project_mismatch_returns_none(self, config):
        """get_task_by_gitlab_id() returns None when project doesn't match."""
        from tw_gitlab_sync.tw_client import TWClient

        task = _make_mock_task(
            tags=["gitlab"],
            gitlab_issue_id=42,
            gitlab_project="myteam/myapp",
        )
        mock_tw = _make_mock_tw(tasks=[task])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.get_task_by_gitlab_id("otherteam/otherapp", 42)

        assert result is None


# ---------------------------------------------------------------------------
# Test: create_task
# ---------------------------------------------------------------------------

class TestCreateTask:
    def test_creates_task_with_description(self, config):
        """create_task() should produce a Task with the given description."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data[k]
                MockTask.return_value = mock_task

                client = TWClient(config)
                result = client.create_task("Fix critical bug")

                # Task constructor called with the warrior
                MockTask.assert_called_once_with(mock_tw)
                # description set
                assert mock_task._data.get("description") == "Fix critical bug"
                # save called
                mock_task.save.assert_called_once()
                assert result is mock_task

    def test_always_adds_gitlab_tag(self, config):
        """create_task() ensures +gitlab tag is always present."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data.get(k)
                MockTask.return_value = mock_task

                client = TWClient(config)
                client.create_task("Fix bug", tags=["feature"])

                tags = mock_task._data.get("tags", [])
                assert "gitlab" in tags

    def test_sets_uda_fields(self, config):
        """create_task() sets gitlab_* UDA fields when provided."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data.get(k)
                MockTask.return_value = mock_task

                client = TWClient(config)
                client.create_task(
                    "Fix bug",
                    gitlab_issue_id=42,
                    gitlab_project="myteam/myapp",
                    gitlab_url="https://gitlab.com/myteam/myapp/-/issues/42",
                    gitlab_updated="2026-03-18T12:00:00Z",
                )

                assert mock_task._data["gitlab_issue_id"] == 42
                assert mock_task._data["gitlab_project"] == "myteam/myapp"
                assert mock_task._data["gitlab_url"] == "https://gitlab.com/myteam/myapp/-/issues/42"
                assert mock_task._data["gitlab_updated"] == "2026-03-18T12:00:00Z"

    def test_sets_project_and_priority(self, config):
        """create_task() applies project and priority when provided."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data.get(k)
                MockTask.return_value = mock_task

                client = TWClient(config)
                client.create_task("Fix bug", project="myproject", priority="H")

                assert mock_task._data["project"] == "myproject"
                assert mock_task._data["priority"] == "H"


# ---------------------------------------------------------------------------
# Test: update_task
# ---------------------------------------------------------------------------

class TestUpdateTask:
    def test_updates_description(self, config):
        """update_task() should modify the description field."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(description="Old description", tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.update_task(task, description="New description")

        assert task._data["description"] == "New description"
        task.save.assert_called_once()

    def test_updates_gitlab_updated_uda(self, config):
        """update_task() should always update gitlab_updated when provided."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.update_task(task, gitlab_updated="2026-03-18T15:00:00Z")

        assert task._data["gitlab_updated"] == "2026-03-18T15:00:00Z"

    def test_updates_priority_tags_due(self, config):
        """update_task() handles priority, tags, and due fields."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.update_task(
                task,
                priority="H",
                tags=["gitlab", "feature"],
                due="2026-04-01",
            )

        assert task._data["priority"] == "H"
        assert task._data["tags"] == ["gitlab", "feature"]
        assert task._data["due"] == "2026-04-01"

    def test_returns_updated_task(self, config):
        """update_task() returns the (same) task object."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            result = client.update_task(task, description="Updated")

        assert result is task


# ---------------------------------------------------------------------------
# Test: complete_task
# ---------------------------------------------------------------------------

class TestCompleteTask:
    def test_calls_done_on_task(self, config):
        """complete_task() should call task.done()."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.complete_task(task)

        task.done.assert_called_once()


# ---------------------------------------------------------------------------
# Test: sentinel environment variable
# ---------------------------------------------------------------------------

class TestSentinel:
    def test_sentinel_set_during_create(self, config):
        """
        TW_GITLAB_SYNC_ACTIVE should be '1' while create_task runs.

        The sentinel prevents on-modify hooks from echoing changes back to
        GitLab when the daemon creates/updates tasks via TWClient.
        (DEC-SYNC-002)
        """
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        sentinel_values = []

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data.get(k)

                # Capture the sentinel value when save() is called
                def capture_sentinel():
                    sentinel_values.append(os.environ.get("TW_GITLAB_SYNC_ACTIVE"))
                mock_task.save.side_effect = capture_sentinel

                MockTask.return_value = mock_task

                client = TWClient(config)
                client.create_task("Test sentinel")

        # Sentinel should have been '1' during save
        assert "1" in sentinel_values

    def test_sentinel_cleared_after_create(self, config):
        """TW_GITLAB_SYNC_ACTIVE must be unset after create_task completes."""
        from tw_gitlab_sync.tw_client import TWClient

        # Ensure it's not set before
        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)

        mock_tw = _make_mock_tw()

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            with patch(f"{TW_CLIENT_MODULE}.Task") as MockTask:
                mock_task = MagicMock()
                mock_task._data = {}
                mock_task.__setitem__ = lambda self, k, v: mock_task._data.__setitem__(k, v)
                mock_task.__getitem__ = lambda self, k: mock_task._data.get(k)
                MockTask.return_value = mock_task

                client = TWClient(config)
                client.create_task("Test sentinel cleared")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None

    def test_sentinel_set_during_update(self, config):
        """TW_GITLAB_SYNC_ACTIVE should be '1' while update_task runs."""
        from tw_gitlab_sync.tw_client import TWClient

        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])
        sentinel_values = []

        def capture_sentinel():
            sentinel_values.append(os.environ.get("TW_GITLAB_SYNC_ACTIVE"))
        task.save.side_effect = capture_sentinel

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.update_task(task, description="Changed")

        assert "1" in sentinel_values

    def test_sentinel_cleared_after_update(self, config):
        """TW_GITLAB_SYNC_ACTIVE must be unset after update_task completes."""
        from tw_gitlab_sync.tw_client import TWClient

        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            client.update_task(task, description="Changed")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None

    def test_sentinel_cleared_even_on_exception(self, config):
        """TW_GITLAB_SYNC_ACTIVE must be unset even if save() raises."""
        from tw_gitlab_sync.tw_client import TWClient

        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        mock_tw = _make_mock_tw()
        task = _make_mock_task(tags=["gitlab"])
        task.save.side_effect = RuntimeError("Taskwarrior blew up")

        with patch(f"{TW_CLIENT_MODULE}.TaskWarrior", return_value=mock_tw):
            client = TWClient(config)
            with pytest.raises(RuntimeError):
                client.update_task(task, description="Changed")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None
