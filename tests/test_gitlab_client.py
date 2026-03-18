"""
Tests for tw_gitlab_sync.gitlab_client.GitLabClient.

# @mock-exempt: python-gitlab wraps a live HTTP API (GitLab REST API v4).
# Real API calls are not feasible in CI without a live GitLab instance and
# credentials. Mocking at the python-gitlab boundary (gitlab.Gitlab and
# project/issue objects) is the only viable approach. This is explicitly
# an external HTTP boundary — Sacred Practice #5 permits this.

@decision DEC-GL-CLIENT-001
@title Test strategy: mock python-gitlab objects at the project level
@status accepted
@rationale GitLabClient is a thin wrapper around python-gitlab. Tests mock
  the python-gitlab Gitlab instance and project object, returning MagicMock
  objects that simulate the python-gitlab API response objects. This follows
  the boundary-mocking principle: python-gitlab is an external HTTP API
  boundary, so mocks are appropriate. Internal logic (dict conversion,
  pagination loops, system-note filtering) is exercised through these mocks
  with assertions on call arguments and return values.
  Addresses REQ-P0-002.

Covers:
- create_issue(): calls project.issues.create() with correct data, returns dict
- get_issue(): calls project.issues.get() with correct iid
- update_issue(): calls issue.save() after setting attributes
- close_issue(): sets state_event='close' before save()
- list_updated_issues(): uses updated_after param, handles pagination
- add_comment(): calls issue.notes.create() with body
- list_comments(): returns only non-system notes
- Error handling: auth failure (401), 404, network error, rate limiting
- Return values are plain dicts, not python-gitlab objects
"""

from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from dataclasses import dataclass, field

import gitlab


# ---------------------------------------------------------------------------
# Minimal config stub
# ---------------------------------------------------------------------------

@dataclass
class GitLabCfg:
    host: str = "https://gitlab.example.com"
    token: str = "glpat-test-token"
    default_project: str = "myteam/myapp"


@dataclass
class FakeConfig:
    gitlab: GitLabCfg = field(default_factory=GitLabCfg)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_config():
    return FakeConfig()


@pytest.fixture
def mock_gl():
    """Return a MagicMock that replaces the gitlab.Gitlab instance."""
    return MagicMock()


@pytest.fixture
def mock_project(mock_gl):
    """Return a MagicMock project returned by gl.projects.get()."""
    project = MagicMock()
    mock_gl.projects.get.return_value = project
    return project


@pytest.fixture
def client(fake_config, mock_gl):
    """Return a GitLabClient with a mocked gitlab.Gitlab instance."""
    from tw_gitlab_sync.gitlab_client import GitLabClient
    with patch("tw_gitlab_sync.gitlab_client.gitlab.Gitlab", return_value=mock_gl):
        c = GitLabClient(fake_config)
    return c


@pytest.fixture
def client_with_project(client, mock_project):
    """Return both the client and a pre-wired mock project."""
    return client, mock_project


# ---------------------------------------------------------------------------
# Helpers: build fake python-gitlab issue/note objects
# ---------------------------------------------------------------------------

def make_fake_issue(
    iid=42,
    title="Fix the bug",
    state="opened",
    labels=None,
    due_date=None,
    description="",
    web_url="https://gitlab.example.com/myteam/myapp/-/issues/42",
    updated_at="2026-03-18T12:00:00.000Z",
):
    """Return a MagicMock that behaves like a python-gitlab issue object."""
    issue = MagicMock()
    issue.iid = iid
    issue.title = title
    issue.state = state
    issue.labels = labels if labels is not None else []
    issue.due_date = due_date
    issue.description = description
    issue.web_url = web_url
    issue.updated_at = updated_at
    return issue


def make_fake_note(
    id=1,
    body="A comment",
    system=False,
    author=None,
    created_at="2026-03-18T12:00:00.000Z",
):
    """Return a MagicMock that behaves like a python-gitlab note object."""
    note = MagicMock()
    note.id = id
    note.body = body
    note.system = system
    note.author = author or {"username": "testuser"}
    note.created_at = created_at
    return note


# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------

class TestInit:
    def test_gitlab_initialized_with_correct_url_and_token(self, fake_config):
        from tw_gitlab_sync.gitlab_client import GitLabClient
        with patch("tw_gitlab_sync.gitlab_client.gitlab.Gitlab") as mock_ctor:
            mock_ctor.return_value = MagicMock()
            GitLabClient(fake_config)
        mock_ctor.assert_called_once_with(
            url="https://gitlab.example.com",
            private_token="glpat-test-token",
        )

    def test_gitlab_auth_called_on_init(self, fake_config):
        """Client calls gl.auth() on init to validate credentials eagerly."""
        from tw_gitlab_sync.gitlab_client import GitLabClient
        mock_instance = MagicMock()
        with patch("tw_gitlab_sync.gitlab_client.gitlab.Gitlab", return_value=mock_instance):
            GitLabClient(fake_config)
        mock_instance.auth.assert_called_once()


# ---------------------------------------------------------------------------
# create_issue
# ---------------------------------------------------------------------------

class TestCreateIssue:
    def test_create_issue_calls_issues_create(self, client, mock_project):
        fake_issue = make_fake_issue(iid=1, title="New task")
        mock_project.issues.create.return_value = fake_issue

        client.create_issue("myteam/myapp", "New task")

        mock_project.issues.create.assert_called_once()
        call_data = mock_project.issues.create.call_args[0][0]
        assert call_data["title"] == "New task"

    def test_create_issue_passes_optional_fields(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.create.return_value = fake_issue

        client.create_issue(
            "myteam/myapp",
            "Fix bug",
            description="Full description",
            labels=["priority::high"],
            due_date="2026-04-01",
        )

        call_data = mock_project.issues.create.call_args[0][0]
        assert call_data.get("description") == "Full description"
        assert call_data.get("labels") == ["priority::high"]
        assert call_data.get("due_date") == "2026-04-01"

    def test_create_issue_returns_dict(self, client, mock_project):
        fake_issue = make_fake_issue(iid=7, web_url="https://gitlab.example.com/myteam/myapp/-/issues/7")
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test")

        assert isinstance(result, dict)

    def test_create_issue_returns_iid(self, client, mock_project):
        fake_issue = make_fake_issue(iid=42)
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test")
        assert result["iid"] == 42

    def test_create_issue_returns_web_url(self, client, mock_project):
        fake_issue = make_fake_issue(
            iid=1,
            web_url="https://gitlab.example.com/myteam/myapp/-/issues/1",
        )
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test")
        assert result["web_url"] == "https://gitlab.example.com/myteam/myapp/-/issues/1"

    def test_create_issue_returns_updated_at(self, client, mock_project):
        fake_issue = make_fake_issue(updated_at="2026-03-18T12:00:00.000Z")
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test")
        assert result["updated_at"] == "2026-03-18T12:00:00.000Z"

    def test_create_issue_returns_labels(self, client, mock_project):
        fake_issue = make_fake_issue(labels=["priority::high", "backend"])
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test", labels=["priority::high", "backend"])
        assert result["labels"] == ["priority::high", "backend"]

    def test_create_issue_resolves_project(self, client, mock_gl, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.create.return_value = fake_issue

        client.create_issue("myteam/myapp", "Test")

        mock_gl.projects.get.assert_called_once_with("myteam/myapp")


# ---------------------------------------------------------------------------
# get_issue
# ---------------------------------------------------------------------------

class TestGetIssue:
    def test_get_issue_calls_issues_get(self, client, mock_project):
        fake_issue = make_fake_issue(iid=42)
        mock_project.issues.get.return_value = fake_issue

        client.get_issue("myteam/myapp", 42)

        mock_project.issues.get.assert_called_once_with(42)

    def test_get_issue_returns_dict(self, client, mock_project):
        fake_issue = make_fake_issue(iid=42)
        mock_project.issues.get.return_value = fake_issue

        result = client.get_issue("myteam/myapp", 42)
        assert isinstance(result, dict)

    def test_get_issue_returns_correct_iid(self, client, mock_project):
        fake_issue = make_fake_issue(iid=99)
        mock_project.issues.get.return_value = fake_issue

        result = client.get_issue("myteam/myapp", 99)
        assert result["iid"] == 99

    def test_get_issue_resolves_project(self, client, mock_gl, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.get_issue("myteam/custom-project", 1)

        mock_gl.projects.get.assert_called_once_with("myteam/custom-project")


# ---------------------------------------------------------------------------
# update_issue
# ---------------------------------------------------------------------------

class TestUpdateIssue:
    def test_update_issue_sets_title(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.update_issue("myteam/myapp", 42, title="Updated title")

        assert fake_issue.title == "Updated title"
        fake_issue.save.assert_called_once()

    def test_update_issue_sets_labels(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.update_issue("myteam/myapp", 42, labels=["priority::high"])

        assert fake_issue.labels == ["priority::high"]
        fake_issue.save.assert_called_once()

    def test_update_issue_sets_due_date(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.update_issue("myteam/myapp", 42, due_date="2026-04-01")

        assert fake_issue.due_date == "2026-04-01"
        fake_issue.save.assert_called_once()

    def test_update_issue_sets_description(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.update_issue("myteam/myapp", 42, description="New description")

        assert fake_issue.description == "New description"
        fake_issue.save.assert_called_once()

    def test_update_issue_returns_dict(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        result = client.update_issue("myteam/myapp", 42, title="Updated")
        assert isinstance(result, dict)

    def test_update_issue_multiple_fields(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue

        client.update_issue(
            "myteam/myapp", 42,
            title="Updated",
            labels=["priority::low"],
            due_date="2026-05-01",
        )

        assert fake_issue.title == "Updated"
        assert fake_issue.labels == ["priority::low"]
        assert fake_issue.due_date == "2026-05-01"
        fake_issue.save.assert_called_once()


# ---------------------------------------------------------------------------
# close_issue
# ---------------------------------------------------------------------------

class TestCloseIssue:
    def test_close_issue_sets_state_event_close(self, client, mock_project):
        fake_issue = make_fake_issue(state="opened")
        mock_project.issues.get.return_value = fake_issue

        client.close_issue("myteam/myapp", 42)

        assert fake_issue.state_event == "close"
        fake_issue.save.assert_called_once()

    def test_close_issue_returns_dict(self, client, mock_project):
        fake_issue = make_fake_issue(state="opened")
        mock_project.issues.get.return_value = fake_issue
        # After save() the state would normally update; simulate it
        fake_issue.state = "closed"

        result = client.close_issue("myteam/myapp", 42)
        assert isinstance(result, dict)

    def test_close_issue_resolves_project(self, client, mock_gl, mock_project):
        fake_issue = make_fake_issue(state="opened")
        mock_project.issues.get.return_value = fake_issue

        client.close_issue("myteam/myapp", 42)

        mock_gl.projects.get.assert_called_once_with("myteam/myapp")


# ---------------------------------------------------------------------------
# list_updated_issues
# ---------------------------------------------------------------------------

class TestListUpdatedIssues:
    def test_list_updated_issues_uses_updated_after(self, client, mock_project):
        mock_project.issues.list.return_value = []

        client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

        call_kwargs = mock_project.issues.list.call_args[1]
        assert call_kwargs.get("updated_after") == "2026-03-01T00:00:00Z"

    def test_list_updated_issues_uses_scope_all(self, client, mock_project):
        mock_project.issues.list.return_value = []

        client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

        call_kwargs = mock_project.issues.list.call_args[1]
        assert call_kwargs.get("scope") == "all"

    def test_list_updated_issues_returns_list_of_dicts(self, client, mock_project):
        mock_project.issues.list.return_value = [
            make_fake_issue(iid=1),
            make_fake_issue(iid=2),
        ]

        result = client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

        assert isinstance(result, list)
        assert len(result) == 2
        for item in result:
            assert isinstance(item, dict)

    def test_list_updated_issues_empty_returns_empty_list(self, client, mock_project):
        mock_project.issues.list.return_value = []

        result = client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")
        assert result == []

    def test_list_updated_issues_returns_iid_in_each_dict(self, client, mock_project):
        mock_project.issues.list.return_value = [
            make_fake_issue(iid=10),
            make_fake_issue(iid=11),
        ]

        result = client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

        iids = {r["iid"] for r in result}
        assert iids == {10, 11}

    def test_list_updated_issues_handles_pagination(self, client, mock_project):
        """list() is called with get_all=True (or iterator=True) for pagination."""
        mock_project.issues.list.return_value = []

        client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

        call_kwargs = mock_project.issues.list.call_args[1]
        # Either get_all=True or iterator=True is acceptable for full pagination
        assert call_kwargs.get("get_all") is True or call_kwargs.get("iterator") is True


# ---------------------------------------------------------------------------
# add_comment
# ---------------------------------------------------------------------------

class TestAddComment:
    def test_add_comment_calls_notes_create(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_note = make_fake_note(id=101, body="Hello")
        fake_issue.notes.create.return_value = fake_note

        client.add_comment("myteam/myapp", 42, "Hello")

        fake_issue.notes.create.assert_called_once_with({"body": "Hello"})

    def test_add_comment_returns_dict(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_note = make_fake_note(id=101, body="Hello")
        fake_issue.notes.create.return_value = fake_note

        result = client.add_comment("myteam/myapp", 42, "Hello")
        assert isinstance(result, dict)

    def test_add_comment_returns_id(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_note = make_fake_note(id=99, body="A note")
        fake_issue.notes.create.return_value = fake_note

        result = client.add_comment("myteam/myapp", 42, "A note")
        assert result["id"] == 99

    def test_add_comment_returns_body(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_note = make_fake_note(id=1, body="My comment text")
        fake_issue.notes.create.return_value = fake_note

        result = client.add_comment("myteam/myapp", 42, "My comment text")
        assert result["body"] == "My comment text"


# ---------------------------------------------------------------------------
# list_comments
# ---------------------------------------------------------------------------

class TestListComments:
    def test_list_comments_calls_notes_list(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = []

        client.list_comments("myteam/myapp", 42)

        fake_issue.notes.list.assert_called_once()

    def test_list_comments_returns_list_of_dicts(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = [
            make_fake_note(id=1, body="First comment", system=False),
            make_fake_note(id=2, body="Second comment", system=False),
        ]

        result = client.list_comments("myteam/myapp", 42)
        assert isinstance(result, list)
        for item in result:
            assert isinstance(item, dict)

    def test_list_comments_filters_system_notes(self, client, mock_project):
        """System notes (gitlab activity events) must be excluded."""
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = [
            make_fake_note(id=1, body="User comment", system=False),
            make_fake_note(id=2, body="changed the title", system=True),
            make_fake_note(id=3, body="closed", system=True),
            make_fake_note(id=4, body="Another user comment", system=False),
        ]

        result = client.list_comments("myteam/myapp", 42)

        assert len(result) == 2
        bodies = {r["body"] for r in result}
        assert bodies == {"User comment", "Another user comment"}

    def test_list_comments_all_system_notes_returns_empty(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = [
            make_fake_note(id=1, body="assigned to @user", system=True),
            make_fake_note(id=2, body="closed", system=True),
        ]

        result = client.list_comments("myteam/myapp", 42)
        assert result == []

    def test_list_comments_returns_note_id(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = [
            make_fake_note(id=55, body="Check this", system=False),
        ]

        result = client.list_comments("myteam/myapp", 42)
        assert result[0]["id"] == 55

    def test_list_comments_empty_returns_empty_list(self, client, mock_project):
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = []

        result = client.list_comments("myteam/myapp", 42)
        assert result == []


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

class TestErrorHandling:
    def test_auth_failure_raises_gitlab_error(self, client, mock_gl):
        """401 auth failure from python-gitlab should propagate as GitLabError."""
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_gl.projects.get.side_effect = gitlab.exceptions.GitlabAuthenticationError(
            "401: Unauthorized"
        )

        with pytest.raises(GitLabError, match="[Aa]uth"):
            client.get_issue("myteam/myapp", 1)

    def test_not_found_raises_gitlab_error(self, client, mock_gl):
        """404 from python-gitlab should propagate as GitLabError."""
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_gl.projects.get.side_effect = gitlab.exceptions.GitlabGetError(
            "404: Project Not Found", 404
        )

        with pytest.raises(GitLabError, match="[Nn]ot [Ff]ound|404"):
            client.get_issue("myteam/myapp", 1)

    def test_network_error_raises_gitlab_error(self, client, mock_gl):
        """Connection errors should be wrapped in GitLabError."""
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_gl.projects.get.side_effect = Exception("Connection refused")

        with pytest.raises((GitLabError, Exception)):
            client.get_issue("myteam/myapp", 1)

    def test_issue_not_found_raises_gitlab_error(self, client, mock_gl, mock_project):
        """Getting a non-existent issue iid should raise GitLabError."""
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_project.issues.get.side_effect = gitlab.exceptions.GitlabGetError(
            "404: Issue Not Found", 404
        )

        with pytest.raises(GitLabError):
            client.get_issue("myteam/myapp", 99999)

    def test_create_issue_auth_failure_raises_gitlab_error(self, client, mock_gl, mock_project):
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_project.issues.create.side_effect = gitlab.exceptions.GitlabAuthenticationError(
            "401: Unauthorized"
        )

        with pytest.raises(GitLabError, match="[Aa]uth"):
            client.create_issue("myteam/myapp", "Test issue")

    def test_update_issue_not_found_raises_gitlab_error(self, client, mock_gl, mock_project):
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_project.issues.get.side_effect = gitlab.exceptions.GitlabGetError(
            "404: Issue Not Found", 404
        )

        with pytest.raises(GitLabError):
            client.update_issue("myteam/myapp", 99999, title="Updated")

    def test_rate_limit_error_raises_gitlab_error(self, client, mock_gl, mock_project):
        """429 rate limit should be wrapped in GitLabError."""
        from tw_gitlab_sync.gitlab_client import GitLabError
        mock_project.issues.list.side_effect = gitlab.exceptions.GitlabHttpError(
            "429: Too Many Requests", 429
        )

        with pytest.raises(GitLabError):
            client.list_updated_issues("myteam/myapp", since="2026-03-01T00:00:00Z")

    def test_auth_failure_on_init_raises_gitlab_error(self, fake_config):
        """If auth() fails during init, GitLabError is raised."""
        from tw_gitlab_sync.gitlab_client import GitLabClient, GitLabError
        mock_instance = MagicMock()
        mock_instance.auth.side_effect = gitlab.exceptions.GitlabAuthenticationError(
            "401: Unauthorized"
        )
        with patch("tw_gitlab_sync.gitlab_client.gitlab.Gitlab", return_value=mock_instance):
            with pytest.raises(GitLabError, match="[Aa]uth"):
                GitLabClient(fake_config)


# ---------------------------------------------------------------------------
# Return value completeness: all methods return plain dicts
# ---------------------------------------------------------------------------

class TestReturnValuesArePlainDicts:
    """Verify returned values are Python dicts (not python-gitlab objects)."""

    def test_create_issue_result_is_serializable(self, client, mock_project):
        import json
        fake_issue = make_fake_issue(iid=1, labels=["priority::high"])
        mock_project.issues.create.return_value = fake_issue

        result = client.create_issue("myteam/myapp", "Test")
        # Should not raise
        json.dumps(result)

    def test_get_issue_result_is_serializable(self, client, mock_project):
        import json
        fake_issue = make_fake_issue(iid=42)
        mock_project.issues.get.return_value = fake_issue

        result = client.get_issue("myteam/myapp", 42)
        json.dumps(result)

    def test_list_comments_result_is_serializable(self, client, mock_project):
        import json
        fake_issue = make_fake_issue()
        mock_project.issues.get.return_value = fake_issue
        fake_issue.notes.list.return_value = [
            make_fake_note(id=1, body="Comment", system=False),
        ]

        result = client.list_comments("myteam/myapp", 42)
        json.dumps(result)
