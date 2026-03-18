"""
Tests for TWClient -- the Taskwarrior wrapper.

@decision DEC-SYNC-TWC-001
@title Integration tests use a real TaskWarrior with a temporary data directory
@status accepted
@rationale Sacred Practice #5 mandates real implementations over mocks. The
  ``task`` binary IS installed in this environment. These tests spin up a real
  TaskWarrior instance pointed at a tmp_path (with UDAs defined in a temp
  .taskrc) so every assertion exercises the actual task binary, real JSON
  serialisation, and real UDA storage -- not mocked behaviour.

  Two narrow mock-exempt usages remain (each annotated inline):
  1. Redirecting TaskWarrior() constructor to the already-constructed real
     temp instance -- the real TaskWarrior with real data is still used.
     # @mock-exempt: redirects constructor to real temp TW; all TW logic real
  2. Wrapping Task.save() in sentinel tests to observe os.environ mid-call.
     # @mock-exempt: observes sentinel env var during save; real save still runs

  Addresses REQ-P0-003, DEC-SYNC-TWC-002.
"""

from __future__ import annotations

import os

import pytest


# ---------------------------------------------------------------------------
# Taskwarrior temp fixtures
# ---------------------------------------------------------------------------

TASKRC_TEMPLATE = """\
data.location={data_dir}
confirmation=no
uda.gitlab_issue_id.type=numeric
uda.gitlab_issue_id.label=GitLab Issue ID
uda.gitlab_project.type=string
uda.gitlab_project.label=GitLab Project
uda.gitlab_url.type=string
uda.gitlab_url.label=GitLab URL
uda.gitlab_updated.type=string
uda.gitlab_updated.label=GitLab Last Updated
"""


@pytest.fixture
def tw_env(tmp_path):
    """
    Real TaskWarrior backed by a temporary directory with UDAs registered.

    Each test gets an isolated Taskwarrior database. No ~/.task contamination.
    """
    from tasklib import TaskWarrior

    data_dir = tmp_path / "task_data"
    data_dir.mkdir()
    taskrc = tmp_path / ".taskrc"
    taskrc.write_text(TASKRC_TEMPLATE.format(data_dir=str(data_dir)))
    tw = TaskWarrior(data_location=str(data_dir), taskrc_location=str(taskrc))
    return {"tw": tw, "data_dir": data_dir, "taskrc": taskrc}


@pytest.fixture
def config():
    """Minimal Config -- TWClient only uses Config for its constructor signature."""
    from tw_gitlab_sync.config import Config, GitLabConfig, SyncConfig, MappingConfig
    return Config(
        gitlab=GitLabConfig(token="test-token"),
        sync=SyncConfig(),
        mapping=MappingConfig(),
        projects={},
    )


@pytest.fixture
def client(config, tw_env):
    """
    TWClient wired to the real temp TaskWarrior.

    # @mock-exempt: redirects constructor to real temp TW; all TW logic real.
    The patch replaces the TaskWarrior() *call* (which would open ~/.task)
    with the already-constructed real temp instance. Every tasklib and task-
    binary operation runs for real against the tmp_path database.
    """
    from unittest.mock import patch  # @mock-exempt: constructor redirect only
    from tw_gitlab_sync.tw_client import TWClient

    with patch("tw_gitlab_sync.tw_client.TaskWarrior", return_value=tw_env["tw"]):  # @mock-exempt: constructor redirect to real temp TW
        c = TWClient(config)
    assert c._tw is tw_env["tw"]
    return c


# ---------------------------------------------------------------------------
# Helper: insert tasks directly via tasklib (bypasses TWClient)
# ---------------------------------------------------------------------------

def _add_task(tw_env, description, tags=None, gitlab_issue_id=None,
              gitlab_project=None, gitlab_url=None, gitlab_updated=None,
              priority=None, due=None, project=None):
    """Create a tasklib Task directly in the temp TaskWarrior."""
    from tasklib import Task
    tw = tw_env["tw"]
    t = Task(tw)
    t["description"] = description
    t["tags"] = list(tags or [])
    if gitlab_issue_id is not None:
        t["gitlab_issue_id"] = gitlab_issue_id
    if gitlab_project is not None:
        t["gitlab_project"] = gitlab_project
    if gitlab_url is not None:
        t["gitlab_url"] = gitlab_url
    if gitlab_updated is not None:
        t["gitlab_updated"] = gitlab_updated
    if priority is not None:
        t["priority"] = priority
    if due is not None:
        t["due"] = due
    if project is not None:
        t["project"] = project
    t.save()
    return t


# ---------------------------------------------------------------------------
# Test: initialization
# ---------------------------------------------------------------------------

class TestTWClientInit:
    def test_stores_warrior_as_attribute(self, config, tw_env):
        """TWClient._tw should be the TaskWarrior instance."""
        from unittest.mock import patch  # @mock-exempt: constructor redirect only
        from tw_gitlab_sync.tw_client import TWClient

        with patch("tw_gitlab_sync.tw_client.TaskWarrior", return_value=tw_env["tw"]):  # @mock-exempt: constructor redirect to real temp TW
            c = TWClient(config)

        assert c._tw is tw_env["tw"]

    def test_creates_taskwarrior_with_no_args(self, config):
        """TWClient() calls TaskWarrior() with no arguments (uses ~/.task defaults)."""
        from unittest.mock import patch, MagicMock  # @mock-exempt: verifies constructor call signature only
        from tw_gitlab_sync.tw_client import TWClient

        # @mock-exempt: we only need to assert call signature; we don't want to
        # actually open ~/.task in this unit-level check
        fake_tw = MagicMock()
        fake_tw.tasks = MagicMock()
        with patch("tw_gitlab_sync.tw_client.TaskWarrior", return_value=fake_tw) as MockTW:  # @mock-exempt: verifies no-arg constructor call
            TWClient(config)
            MockTW.assert_called_once_with()


# ---------------------------------------------------------------------------
# Test: get_synced_tasks
# ---------------------------------------------------------------------------

class TestGetSyncedTasks:
    def test_returns_gitlab_tagged_pending_tasks(self, client, tw_env):
        """get_synced_tasks() returns tasks with +gitlab tag and pending status."""
        _add_task(tw_env, "Sync task", tags=["gitlab", "feature"])
        _add_task(tw_env, "Untagged task", tags=["work"])

        result = client.get_synced_tasks()

        assert len(result) == 1
        assert result[0]["description"] == "Sync task"

    def test_returns_empty_when_no_gitlab_tasks(self, client, tw_env):
        """get_synced_tasks() returns empty list when no +gitlab tasks exist."""
        _add_task(tw_env, "Regular task", tags=["work"])

        result = client.get_synced_tasks()

        assert result == []

    def test_excludes_completed_tasks(self, client, tw_env):
        """get_synced_tasks() does not return completed +gitlab tasks."""
        t = _add_task(tw_env, "Done task", tags=["gitlab"])
        t.done()

        result = client.get_synced_tasks()

        assert result == []

    def test_returns_multiple_synced_tasks(self, client, tw_env):
        """get_synced_tasks() returns all pending +gitlab tasks."""
        _add_task(tw_env, "Task A", tags=["gitlab"])
        _add_task(tw_env, "Task B", tags=["gitlab", "urgent"])

        result = client.get_synced_tasks()

        descriptions = {t["description"] for t in result}
        assert descriptions == {"Task A", "Task B"}


# ---------------------------------------------------------------------------
# Test: get_task_by_gitlab_id
# ---------------------------------------------------------------------------

class TestGetTaskByGitlabId:
    def test_finds_task_by_project_and_iid(self, client, tw_env):
        """get_task_by_gitlab_id() returns the task matching project+iid."""
        _add_task(tw_env, "Target task", tags=["gitlab"],
                  gitlab_issue_id=42, gitlab_project="myteam/myapp")
        _add_task(tw_env, "Other task", tags=["gitlab"],
                  gitlab_issue_id=99, gitlab_project="myteam/myapp")

        result = client.get_task_by_gitlab_id("myteam/myapp", 42)

        assert result is not None
        assert result["description"] == "Target task"

    def test_returns_none_when_iid_not_found(self, client, tw_env):
        """get_task_by_gitlab_id() returns None when IID doesn't match."""
        _add_task(tw_env, "Task", tags=["gitlab"],
                  gitlab_issue_id=10, gitlab_project="myteam/myapp")

        result = client.get_task_by_gitlab_id("myteam/myapp", 99)

        assert result is None

    def test_returns_none_when_project_not_found(self, client, tw_env):
        """get_task_by_gitlab_id() returns None when project doesn't match."""
        _add_task(tw_env, "Task", tags=["gitlab"],
                  gitlab_issue_id=42, gitlab_project="myteam/myapp")

        result = client.get_task_by_gitlab_id("otherteam/otherapp", 42)

        assert result is None

    def test_returns_none_with_no_tasks(self, client, tw_env):
        """get_task_by_gitlab_id() returns None when there are no tasks."""
        result = client.get_task_by_gitlab_id("myteam/myapp", 1)

        assert result is None


# ---------------------------------------------------------------------------
# Test: create_task
# ---------------------------------------------------------------------------

class TestCreateTask:
    def test_creates_task_with_description(self, client, tw_env):
        """create_task() saves a real task with the given description."""
        task = client.create_task("Fix critical bug")

        assert task["description"] == "Fix critical bug"
        assert task["uuid"] is not None  # saved means has uuid

    def test_task_retrievable_from_warrior(self, client, tw_env):
        """create_task() saves a task that is retrievable via the TaskWarrior."""
        client.create_task("Queryable task", tags=["gitlab"])

        found = list(tw_env["tw"].tasks.filter(tags__contains=["gitlab"], status="pending"))
        assert len(found) == 1
        assert found[0]["description"] == "Queryable task"

    def test_always_adds_gitlab_tag(self, client, tw_env):
        """create_task() ensures +gitlab tag is present even if not supplied."""
        task = client.create_task("No tag supplied")

        assert "gitlab" in task["tags"]

    def test_merges_caller_tags_with_gitlab(self, client, tw_env):
        """create_task() with tags=['feature'] yields tags containing both."""
        task = client.create_task("Tagged task", tags=["feature"])

        tags = set(task["tags"])
        assert "gitlab" in tags
        assert "feature" in tags

    def test_sets_all_uda_fields(self, client, tw_env):
        """create_task() stores all four gitlab_* UDA values in TW database."""
        client.create_task(
            "UDA task",
            gitlab_issue_id=42,
            gitlab_project="myteam/myapp",
            gitlab_url="https://gitlab.com/myteam/myapp/-/issues/42",
            gitlab_updated="2026-03-18T12:00:00Z",
        )

        # Reload from TW to confirm persistence (not just in-memory)
        reloaded = list(tw_env["tw"].tasks.filter(status="pending"))[0]
        assert int(reloaded["gitlab_issue_id"]) == 42
        assert reloaded["gitlab_project"] == "myteam/myapp"
        assert reloaded["gitlab_url"] == "https://gitlab.com/myteam/myapp/-/issues/42"
        assert reloaded["gitlab_updated"] == "2026-03-18T12:00:00Z"

    def test_sets_project_and_priority(self, client, tw_env):
        """create_task() stores project and priority fields."""
        task = client.create_task("Priority task", project="myproject", priority="H")

        assert task["project"] == "myproject"
        assert task["priority"] == "H"

    def test_returns_task_object(self, client, tw_env):
        """create_task() returns the saved Task object."""
        from tasklib import Task as TLibTask
        result = client.create_task("Return test")

        assert isinstance(result, TLibTask)


# ---------------------------------------------------------------------------
# Test: update_task
# ---------------------------------------------------------------------------

class TestUpdateTask:
    def test_updates_description(self, client, tw_env):
        """update_task() modifies description and persists it."""
        t = _add_task(tw_env, "Old description", tags=["gitlab"])
        client.update_task(t, description="New description")

        reloaded = list(tw_env["tw"].tasks.filter(status="pending"))[0]
        assert reloaded["description"] == "New description"

    def test_updates_priority(self, client, tw_env):
        """update_task() sets priority on an existing task."""
        t = _add_task(tw_env, "Priority task", tags=["gitlab"])
        client.update_task(t, priority="H")

        reloaded = list(tw_env["tw"].tasks.filter(status="pending"))[0]
        assert reloaded["priority"] == "H"

    def test_updates_gitlab_updated_uda(self, client, tw_env):
        """update_task() stores a new gitlab_updated timestamp."""
        t = _add_task(tw_env, "Sync task", tags=["gitlab"])
        client.update_task(t, gitlab_updated="2026-03-18T15:00:00Z")

        reloaded = list(tw_env["tw"].tasks.filter(status="pending"))[0]
        assert reloaded["gitlab_updated"] == "2026-03-18T15:00:00Z"

    def test_updates_tags(self, client, tw_env):
        """update_task() replaces the tags list."""
        t = _add_task(tw_env, "Tag task", tags=["gitlab"])
        client.update_task(t, tags=["gitlab", "urgent", "backend"])

        reloaded = list(tw_env["tw"].tasks.filter(status="pending"))[0]
        assert set(reloaded["tags"]) == {"gitlab", "urgent", "backend"}

    def test_returns_same_task_object(self, client, tw_env):
        """update_task() returns the same task instance."""
        t = _add_task(tw_env, "Task", tags=["gitlab"])
        result = client.update_task(t, description="Updated")

        assert result is t


# ---------------------------------------------------------------------------
# Test: complete_task
# ---------------------------------------------------------------------------

class TestCompleteTask:
    def test_task_is_completed_in_taskwarrior(self, client, tw_env):
        """complete_task() marks the real task as completed in Taskwarrior."""
        t = _add_task(tw_env, "Complete me", tags=["gitlab"])

        client.complete_task(t)

        pending = list(tw_env["tw"].tasks.filter(status="pending"))
        assert len(pending) == 0

    def test_completed_task_not_returned_by_get_synced(self, client, tw_env):
        """After complete_task(), get_synced_tasks() no longer returns the task."""
        t = _add_task(tw_env, "Complete me", tags=["gitlab"])

        client.complete_task(t)

        assert client.get_synced_tasks() == []


# ---------------------------------------------------------------------------
# Test: sentinel environment variable
# ---------------------------------------------------------------------------

class TestSentinel:
    def test_sentinel_set_during_create(self, client, tw_env):
        """TW_GITLAB_SYNC_ACTIVE='1' is visible at the moment Task.save() runs."""
        from unittest.mock import patch  # @mock-exempt: observes sentinel env var during save; real save still runs
        from tasklib import Task as TLibTask

        sentinel_snapshots = []
        original_save = TLibTask.save

        def observing_save(task_instance):
            # Capture env var state, then call the real save
            sentinel_snapshots.append(os.environ.get("TW_GITLAB_SYNC_ACTIVE"))
            original_save(task_instance)

        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        with patch.object(TLibTask, "save", observing_save):  # @mock-exempt: wraps real save to observe sentinel; real save still runs
            client.create_task("Sentinel test")

        assert "1" in sentinel_snapshots

    def test_sentinel_cleared_after_create(self, client, tw_env):
        """TW_GITLAB_SYNC_ACTIVE is unset after create_task completes."""
        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)

        client.create_task("After create sentinel")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None

    def test_sentinel_set_during_update(self, client, tw_env):
        """TW_GITLAB_SYNC_ACTIVE='1' is visible at the moment update saves."""
        from unittest.mock import patch  # @mock-exempt: observes sentinel env var during save; real save still runs
        from tasklib import Task as TLibTask

        t = _add_task(tw_env, "Update sentinel", tags=["gitlab"])
        sentinel_snapshots = []
        original_save = TLibTask.save

        def observing_save(task_instance):
            sentinel_snapshots.append(os.environ.get("TW_GITLAB_SYNC_ACTIVE"))
            original_save(task_instance)

        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        with patch.object(TLibTask, "save", observing_save):  # @mock-exempt: wraps real save to observe sentinel; real save still runs
            client.update_task(t, description="Updated")

        assert "1" in sentinel_snapshots

    def test_sentinel_cleared_after_update(self, client, tw_env):
        """TW_GITLAB_SYNC_ACTIVE is unset after update_task completes."""
        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        t = _add_task(tw_env, "After update sentinel", tags=["gitlab"])

        client.update_task(t, description="Done")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None

    def test_sentinel_cleared_on_save_exception(self, client, tw_env):
        """TW_GITLAB_SYNC_ACTIVE is cleared even when save() raises."""
        from unittest.mock import patch  # @mock-exempt: forces an exception to test finally-block cleanup; no real save possible in error path
        from tasklib import Task as TLibTask

        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)
        t = _add_task(tw_env, "Exception task", tags=["gitlab"])

        with patch.object(TLibTask, "save", side_effect=RuntimeError("TW exploded")):  # @mock-exempt: forces exception path to verify sentinel cleanup
            with pytest.raises(RuntimeError, match="TW exploded"):
                client.update_task(t, description="This will fail")

        assert os.environ.get("TW_GITLAB_SYNC_ACTIVE") is None
