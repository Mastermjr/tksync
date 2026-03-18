"""
Thin wrapper around python-gitlab for tw-gitlab-sync.

Provides CRUD operations on GitLab issues and comments, converting all
python-gitlab response objects into plain Python dicts for a clean interface
that the rest of the codebase can use without importing python-gitlab types.

@decision DEC-GL-CLIENT-002
@title Eager auth on __init__ — fail fast on bad credentials
@status accepted
@rationale Calling gl.auth() at construction time raises GitLabError
  immediately if the token is invalid or unreachable, rather than letting
  the first API call fail mid-operation. This surfaces misconfiguration
  at startup (daemon init, hook import) when context is clear, not deep
  inside a sync cycle where the error would be harder to diagnose.
  Addresses REQ-P0-002.

@decision DEC-GL-CLIENT-003
@title All python-gitlab exceptions wrapped in GitLabError
@status accepted
@rationale The rest of the codebase (sync_engine, hooks, daemon) should
  not import python-gitlab types. A single GitLabError with a descriptive
  message lets callers handle API failures uniformly without a dependency
  on gitlab.exceptions. The original exception is chained (raise ... from exc)
  so tracebacks still show the root cause.
  Addresses REQ-P0-002.

@decision DEC-GL-CLIENT-004
@title Plain dict conversion via _issue_to_dict / _note_to_dict helpers
@status accepted
@rationale python-gitlab RESTObject instances are not JSON-serialisable and
  expose a mutable interface. Converting to plain dicts at the client boundary
  means every caller receives an immutable snapshot that can be passed, stored,
  and tested without python-gitlab knowledge. The helper functions are
  intentionally simple — they pull only the fields that the rest of the
  system actually uses (iid, web_url, updated_at, labels, state, title,
  description, due_date for issues; id, body, system, author, created_at
  for notes).
  Addresses REQ-P0-002.

@decision DEC-GL-CLIENT-005
@title list_updated_issues uses get_all=True for transparent pagination
@status accepted
@rationale GitLab paginates list responses at 20 items by default. Using
  get_all=True (python-gitlab >=4.0) fetches all pages automatically via
  the python-gitlab pagination helper, so the daemon always gets the full
  set of updated issues regardless of volume. For very large projects the
  caller can filter by updated_after to bound the result set.
  Addresses REQ-P0-006.

Usage
-----
    from tw_gitlab_sync.config import load_config
    from tw_gitlab_sync.gitlab_client import GitLabClient, GitLabError

    cfg = load_config()
    try:
        client = GitLabClient(cfg)
    except GitLabError as e:
        sys.exit(f"GitLab connection failed: {e}")

    issue = client.create_issue("myteam/myapp", "Fix login bug",
                                labels=["priority::high"])
    print(issue["iid"], issue["web_url"])
"""

from __future__ import annotations

from typing import Any

import gitlab
import gitlab.exceptions

from tw_gitlab_sync.config import Config


# ---------------------------------------------------------------------------
# Public exception
# ---------------------------------------------------------------------------

class GitLabError(Exception):
    """
    Raised for any GitLab API error (auth failure, 404, network, rate limit).

    The message identifies the nature of the failure. The original python-gitlab
    exception is available via __cause__ for detailed diagnostics.
    """


# ---------------------------------------------------------------------------
# Internal helpers: convert python-gitlab objects to plain dicts
# ---------------------------------------------------------------------------

def _issue_to_dict(issue: Any) -> dict:
    """
    Convert a python-gitlab issue RESTObject to a plain dict.

    Only fields consumed by the rest of the system are extracted; all others
    are silently dropped. This keeps the dict small and serialisable.
    """
    return {
        "iid": issue.iid,
        "title": issue.title,
        "description": getattr(issue, "description", "") or "",
        "state": issue.state,
        "labels": list(issue.labels) if issue.labels else [],
        "due_date": getattr(issue, "due_date", None),
        "web_url": issue.web_url,
        "updated_at": issue.updated_at,
    }


def _note_to_dict(note: Any) -> dict:
    """
    Convert a python-gitlab note (comment) RESTObject to a plain dict.
    """
    return {
        "id": note.id,
        "body": note.body,
        "system": note.system,
        "author": note.author,
        "created_at": note.created_at,
    }


# ---------------------------------------------------------------------------
# GitLabClient
# ---------------------------------------------------------------------------

class GitLabClient:
    """
    Thin wrapper around python-gitlab providing CRUD operations for issues
    and comments.

    All methods return plain Python dicts (never python-gitlab objects) and
    raise GitLabError on API failures.

    Parameters
    ----------
    config : Config
        Loaded configuration. Uses config.gitlab.host and config.gitlab.token.
    """

    def __init__(self, config: Config) -> None:
        self._config = config
        try:
            self._gl = gitlab.Gitlab(
                url=config.gitlab.host,
                private_token=config.gitlab.token,
            )
            # Fail fast: validate credentials immediately.
            self._gl.auth()
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed for {config.gitlab.host}: {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab connection error for {config.gitlab.host}: {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Internal helper
    # ------------------------------------------------------------------

    def _get_project(self, project: str):
        """
        Resolve a project path string to a python-gitlab Project object.

        Raises GitLabError on auth failure or if the project is not found.
        """
        try:
            return self._gl.projects.get(project)
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when accessing project '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Project not found or inaccessible: '{project}' — {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error for project '{project}': {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Issues
    # ------------------------------------------------------------------

    def create_issue(self, project: str, title: str, **fields) -> dict:
        """
        Create a GitLab issue in the given project.

        Parameters
        ----------
        project : str
            GitLab project path, e.g. "myteam/myapp".
        title : str
            Issue title (maps from TW task description).
        **fields
            Optional GitLab issue fields:
                description (str)
                labels (list[str])
                due_date (str, YYYY-MM-DD)

        Returns
        -------
        dict
            Plain dict with keys: iid, title, description, state, labels,
            due_date, web_url, updated_at.

        Raises
        ------
        GitLabError
            On auth failure, project not found, or API error.
        """
        proj = self._get_project(project)
        data: dict = {"title": title}
        for key in ("description", "labels", "due_date"):
            if key in fields:
                data[key] = fields[key]

        try:
            issue = proj.issues.create(data)
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when creating issue in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabCreateError as exc:
            raise GitLabError(
                f"Failed to create issue in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error creating issue in '{project}': {exc}"
            ) from exc

        return _issue_to_dict(issue)

    def get_issue(self, project: str, iid: int) -> dict:
        """
        Fetch a single GitLab issue by its project-scoped IID.

        Parameters
        ----------
        project : str
            GitLab project path.
        iid : int
            Issue IID (the human-visible number shown in the GitLab UI).

        Returns
        -------
        dict
            Plain dict with issue fields.

        Raises
        ------
        GitLabError
            On auth failure, issue not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issue = proj.issues.get(iid)
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when fetching issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Issue #{iid} not found in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error fetching issue #{iid} in '{project}': {exc}"
            ) from exc

        return _issue_to_dict(issue)

    def update_issue(self, project: str, iid: int, **fields) -> dict:
        """
        Update fields on an existing GitLab issue.

        Fetches the issue, sets the given fields as attributes, then calls
        save() to push the update in a single PATCH request.

        Parameters
        ----------
        project : str
            GitLab project path.
        iid : int
            Issue IID.
        **fields
            Fields to update: title, description, labels, due_date.

        Returns
        -------
        dict
            Plain dict of the issue after update.

        Raises
        ------
        GitLabError
            On auth failure, issue not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issue = proj.issues.get(iid)
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when fetching issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Issue #{iid} not found in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error fetching issue #{iid} in '{project}': {exc}"
            ) from exc

        for key, value in fields.items():
            setattr(issue, key, value)

        try:
            issue.save()
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when updating issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabUpdateError as exc:
            raise GitLabError(
                f"Failed to update issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error updating issue #{iid} in '{project}': {exc}"
            ) from exc

        return _issue_to_dict(issue)

    def close_issue(self, project: str, iid: int) -> dict:
        """
        Close a GitLab issue by setting state_event='close' and saving.

        Parameters
        ----------
        project : str
            GitLab project path.
        iid : int
            Issue IID.

        Returns
        -------
        dict
            Plain dict of the issue after the close operation.

        Raises
        ------
        GitLabError
            On auth failure, issue not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issue = proj.issues.get(iid)
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when fetching issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Issue #{iid} not found in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error fetching issue #{iid} in '{project}': {exc}"
            ) from exc

        issue.state_event = "close"

        try:
            issue.save()
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when closing issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabUpdateError as exc:
            raise GitLabError(
                f"Failed to close issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error closing issue #{iid} in '{project}': {exc}"
            ) from exc

        return _issue_to_dict(issue)

    def list_updated_issues(self, project: str, since: str) -> list[dict]:
        """
        List all issues in the project updated at or after a given timestamp.

        Uses get_all=True so python-gitlab fetches all pages transparently,
        ensuring no issues are missed regardless of pagination (DEC-GL-CLIENT-005).

        Parameters
        ----------
        project : str
            GitLab project path.
        since : str
            ISO 8601 timestamp lower bound, e.g. "2026-03-01T00:00:00Z".
            Only issues with updated_at >= since are returned.

        Returns
        -------
        list[dict]
            List of plain dicts, one per issue.

        Raises
        ------
        GitLabError
            On auth failure, project not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issues = proj.issues.list(
                updated_after=since,
                scope="all",
                get_all=True,
            )
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when listing issues in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabHttpError as exc:
            raise GitLabError(
                f"HTTP error listing issues in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error listing issues in '{project}': {exc}"
            ) from exc

        return [_issue_to_dict(issue) for issue in issues]

    # ------------------------------------------------------------------
    # Comments (notes)
    # ------------------------------------------------------------------

    def add_comment(self, project: str, iid: int, body: str) -> dict:
        """
        Add a comment (note) to a GitLab issue.

        Parameters
        ----------
        project : str
            GitLab project path.
        iid : int
            Issue IID.
        body : str
            Comment text.

        Returns
        -------
        dict
            Plain dict with keys: id, body, system, author, created_at.

        Raises
        ------
        GitLabError
            On auth failure, issue not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issue = proj.issues.get(iid)
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Issue #{iid} not found in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error fetching issue #{iid} in '{project}': {exc}"
            ) from exc

        try:
            note = issue.notes.create({"body": body})
        except gitlab.exceptions.GitlabAuthenticationError as exc:
            raise GitLabError(
                f"Authentication failed when adding comment to #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabCreateError as exc:
            raise GitLabError(
                f"Failed to add comment to issue #{iid} in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error adding comment to issue #{iid} in '{project}': {exc}"
            ) from exc

        return _note_to_dict(note)

    def list_comments(self, project: str, iid: int) -> list[dict]:
        """
        List all user-authored comments on a GitLab issue.

        System notes (automated activity events like "closed", "assigned to X",
        "changed the title") are filtered out — only human-authored notes are
        returned. This prevents system events from being synced as TW annotations.

        Parameters
        ----------
        project : str
            GitLab project path.
        iid : int
            Issue IID.

        Returns
        -------
        list[dict]
            List of plain dicts for non-system notes.
            Keys: id, body, system, author, created_at.

        Raises
        ------
        GitLabError
            On auth failure, issue not found, or API error.
        """
        proj = self._get_project(project)
        try:
            issue = proj.issues.get(iid)
        except gitlab.exceptions.GitlabGetError as exc:
            raise GitLabError(
                f"Issue #{iid} not found in '{project}': {exc}"
            ) from exc
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error fetching issue #{iid} in '{project}': {exc}"
            ) from exc

        try:
            notes = issue.notes.list()
        except gitlab.exceptions.GitlabError as exc:
            raise GitLabError(
                f"GitLab API error listing comments for issue #{iid} in '{project}': {exc}"
            ) from exc

        return [_note_to_dict(note) for note in notes if not note.system]
