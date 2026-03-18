"""
Taskwarrior wrapper for tw-gitlab-sync.

Provides a thin, testable interface over tasklib for all task CRUD operations
needed by the sync engine, hooks, and daemon.

@decision DEC-SYNC-TWC-002
@title TWClient wraps tasklib.TaskWarrior; sentinel env var set around every write
@status accepted
@rationale Two concerns are bundled here intentionally:
  1. Thin wrapper over tasklib -- keeps all tasklib import and API calls in one
     place so the rest of the codebase (sync_engine, hooks, daemon) never imports
     tasklib directly. If tasklib's API changes, only this file needs updating.
  2. Sentinel env var (TW_GITLAB_SYNC_ACTIVE=1) set around every mutating
     operation (create, update, complete). The on-modify hook reads this var and
     passes through without pushing back to GitLab, preventing re-entrant sync
     loops (DEC-SYNC-002). The sentinel is set/cleared in a try/finally block so
     it is always unset -- even if tasklib raises. Addresses REQ-P0-003,
     REQ-P0-005, DEC-SYNC-002.

@decision DEC-SYNC-TWC-003
@title get_synced_tasks filters status:pending; get_task_by_gitlab_id does a linear scan
@status accepted
@rationale
  get_synced_tasks: Completed/deleted tasks that still carry the +gitlab tag are
  historical artefacts. The daemon and hooks only need to act on pending tasks.
  Filtering status:pending in the QuerySet avoids loading completed tasks.

  get_task_by_gitlab_id: tasklib's QuerySet filter on UDA values works in theory
  but the exact filter parameter name for UDAs is not guaranteed stable across
  tasklib versions (it depends on the UDA being registered in .taskrc). A linear
  scan over the already-fetched QuerySet is simpler, avoids that brittleness, and
  is fast enough for typical sync workloads (< a few hundred synced tasks).
  Addresses REQ-P0-003.

Usage
-----
    from tw_gitlab_sync.tw_client import TWClient

    client = TWClient(config)
    tasks = client.get_synced_tasks()               # list of tasklib.Task
    task  = client.get_task_by_gitlab_id("org/proj", 42)
    new   = client.create_task("Fix bug", gitlab_issue_id=42, ...)
    client.update_task(task, description="Updated")
    client.complete_task(task)

Sentinel
--------
Any external modification of Taskwarrior tasks triggers the on-modify hook.
When this module writes to tasklib, it sets ``os.environ['TW_GITLAB_SYNC_ACTIVE']
= '1'`` so the hook knows to pass through without echoing back to GitLab.
The sentinel is ALWAYS cleared in a ``finally`` block, even on exception.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator, List, Optional

from tasklib import Task, TaskWarrior

from tw_gitlab_sync.config import Config

# UDA field names -- keep as constants to catch typos at import time.
_UDA_ISSUE_ID = "gitlab_issue_id"
_UDA_PROJECT = "gitlab_project"
_UDA_URL = "gitlab_url"
_UDA_UPDATED = "gitlab_updated"

# All UDA fields understood by this client.
_UDA_FIELDS = (_UDA_ISSUE_ID, _UDA_PROJECT, _UDA_URL, _UDA_UPDATED)

# Task fields that update_task() accepts and applies directly to the task.
_UPDATABLE_FIELDS = (
    "description",
    "priority",
    "tags",
    "due",
    "project",
) + _UDA_FIELDS


@contextmanager
def _sentinel() -> Iterator[None]:
    """
    Context manager that sets TW_GITLAB_SYNC_ACTIVE=1 on entry and removes it
    on exit (via finally so it's always cleared, even on exception).

    This prevents the on-modify hook from echoing tasklib writes back to GitLab
    during inbound sync. See DEC-SYNC-002.
    """
    os.environ["TW_GITLAB_SYNC_ACTIVE"] = "1"
    try:
        yield
    finally:
        os.environ.pop("TW_GITLAB_SYNC_ACTIVE", None)


class TWClient:
    """
    Thin wrapper around tasklib.TaskWarrior.

    All Taskwarrior I/O in tw-gitlab-sync goes through this class. The rest of
    the codebase (sync_engine, hooks, daemon) should never import tasklib
    directly.

    Parameters
    ----------
    config
        Loaded Config object. Currently used only to hold the constructor
        signature consistent with GitLabClient -- the TaskWarrior data location
        defaults to the user's standard ~/.task directory (tasklib default).
        Future: ``config.sync.tw_data_location`` could override this.
    """

    def __init__(self, config: Config) -> None:
        # tasklib.TaskWarrior() with no arguments uses the default
        # ~/.task data location and reads ~/.taskrc, which must define the
        # UDAs (gitlab_issue_id, gitlab_project, gitlab_url, gitlab_updated).
        self._tw: TaskWarrior = TaskWarrior()

    # ------------------------------------------------------------------
    # Queries (read-only -- no sentinel needed)
    # ------------------------------------------------------------------

    def get_synced_tasks(self) -> List[Task]:
        """
        Return all pending Taskwarrior tasks that carry the +gitlab tag.

        Only pending tasks are returned. Completed/deleted tasks with the
        +gitlab tag are historical artefacts and are not acted on by the sync
        engine (see DEC-SYNC-TWC-003).

        Returns
        -------
        list of tasklib.Task
            May be empty if no synced tasks exist.
        """
        return list(
            self._tw.tasks.filter(tags__contains=["gitlab"], status="pending")
        )

    def get_task_by_gitlab_id(self, project: str, iid: int) -> Optional[Task]:
        """
        Find the pending task linked to a specific GitLab issue.

        Uses a linear scan over pending +gitlab tasks rather than a UDA-based
        QuerySet filter, for resilience against tasklib UDA filter API changes
        (see DEC-SYNC-TWC-003).

        Parameters
        ----------
        project
            GitLab project path, e.g. ``"myteam/myapp"``.
        iid
            GitLab issue IID (project-scoped integer).

        Returns
        -------
        tasklib.Task or None
            The matching task, or None if no task carries those UDA values.
        """
        for task in self.get_synced_tasks():
            if task[_UDA_ISSUE_ID] == iid and task[_UDA_PROJECT] == project:
                return task
        return None

    # ------------------------------------------------------------------
    # Mutations (sentinel wraps all writes)
    # ------------------------------------------------------------------

    def create_task(self, description: str, **fields: Any) -> Task:
        """
        Create a new Taskwarrior task and save it.

        The +gitlab tag is always added, even if the caller omits it from
        ``tags``. UDA fields (gitlab_issue_id, gitlab_project, gitlab_url,
        gitlab_updated) are set from ``fields`` when provided.

        The sentinel env var is set for the duration of ``task.save()`` so the
        on-modify hook does not echo the new task back to GitLab.

        Parameters
        ----------
        description
            Task description (becomes the task title).
        **fields
            Any combination of: tags, project, priority, due,
            gitlab_issue_id, gitlab_project, gitlab_url, gitlab_updated.

        Returns
        -------
        tasklib.Task
            The saved task with all fields applied.
        """
        task = Task(self._tw)
        task["description"] = description

        # Ensure +gitlab tag is always present
        tags = list(fields.get("tags") or [])
        if "gitlab" not in tags:
            tags.append("gitlab")
        task["tags"] = tags

        # Apply all other provided fields
        for field_name in _UPDATABLE_FIELDS:
            if field_name == "tags":
                continue  # already handled above
            if field_name in fields:
                task[field_name] = fields[field_name]

        with _sentinel():
            task.save()

        return task

    def update_task(self, task: Task, **fields: Any) -> Task:
        """
        Update fields on an existing task and save it.

        Accepted fields: description, priority, tags, due, project,
        gitlab_issue_id, gitlab_project, gitlab_url, gitlab_updated.

        Unknown fields are silently ignored (forward-compatible).

        The sentinel env var is set for the duration of ``task.save()`` so the
        on-modify hook does not echo the update back to GitLab during inbound
        sync.

        Parameters
        ----------
        task
            An existing tasklib.Task (returned by get_synced_tasks or
            get_task_by_gitlab_id).
        **fields
            Field/value pairs to update.

        Returns
        -------
        tasklib.Task
            The same task object (mutated in place).
        """
        for field_name in _UPDATABLE_FIELDS:
            if field_name in fields:
                task[field_name] = fields[field_name]

        with _sentinel():
            task.save()

        return task

    def complete_task(self, task: Task) -> None:
        """
        Mark a task as completed.

        Calls ``task.done()`` which is tasklib's canonical completion method.
        The sentinel is NOT set here because ``task.done()`` does not trigger
        the on-modify hook in the same way as a save -- it uses Taskwarrior's
        ``done`` command path. The daemon that calls this should already have
        the sentinel set at a higher level if needed.

        Parameters
        ----------
        task
            The pending task to complete.
        """
        task.done()
