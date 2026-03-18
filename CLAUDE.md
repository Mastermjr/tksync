# tw-gitlab-sync

Two-way sync between GitLab Issues and Taskwarrior tasks. The user stays in Taskwarrior; teammates stay in GitLab. The `+gitlab` tag is the boundary marker — any task tagged `+gitlab` is a synced task.

## Tech Stack

- **Python 3.10+**
- **python-gitlab** (v8.x) — GitLab REST API v4 wrapper. Do NOT use the `glab` CLI or subprocess calls.
- **tasklib** — Python ORM for Taskwarrior databases (Django-style querysets). Use for all programmatic TW access.
- **Taskwarrior hooks** (on-add, on-modify) — This IS the plugin system. Scripts in `~/.task/hooks/` that receive task JSON on stdin, emit modified JSON on stdout.
- **TOML** for configuration (`~/.config/tw-gitlab-sync/config.toml`)
- **Click** for CLI wrapper

## Architecture Overview

Two-pronged approach:
1. **Hooks for real-time outbound sync** (Taskwarrior → GitLab): on-add and on-modify hooks call python-gitlab when a `+gitlab` task is created/modified/completed.
2. **Polling daemon for inbound sync** (GitLab → Taskwarrior): scheduled process polls GitLab for changes from teammates and updates local tasks.

## Taskwarrior UDAs

These must be added to the user's `.taskrc`:

```
uda.gitlab_issue_id.type=numeric
uda.gitlab_issue_id.label=GitLab Issue ID
uda.gitlab_project.type=string
uda.gitlab_project.label=GitLab Project
uda.gitlab_url.type=string
uda.gitlab_url.label=GitLab URL
uda.gitlab_updated.type=string
uda.gitlab_updated.label=GitLab Last Updated
```

## Configuration File

Location: `~/.config/tw-gitlab-sync/config.toml`

```toml
[gitlab]
host = "https://gitlab.com"
token = ""  # personal access token with api scope
default_project = ""  # e.g. "myteam/myapp"

[sync]
interval_seconds = 300
conflict_resolution = "last-write-wins"  # timestamp-based

[mapping]
# How TW priority maps to GitLab labels
priority_high = "priority::high"
priority_medium = "priority::medium"
priority_low = "priority::low"

# Prefix for GitLab labels imported as TW tags
tag_prefix = ""

[projects]
# Map TW project names to GitLab project paths
# myproject = "myteam/myapp"
```

## Field Mapping

| Taskwarrior         | GitLab Issue        | Direction   | Notes                                    |
|---------------------|---------------------|-------------|------------------------------------------|
| description         | title               | bidirectional |                                          |
| annotations         | comments            | bidirectional | append-only; new annotations → new comments, new comments → new annotations |
| status: completed   | state: closed       | bidirectional | `task X done` closes the issue           |
| status: deleted     | state: closed       | outbound only | optional, configurable                   |
| priority (H/M/L)    | labels              | bidirectional | via mapping config                       |
| project             | GitLab project path | stored in UDA | resolved via config [projects] section   |
| tags                | labels              | bidirectional | configurable prefix to avoid pollution   |
| due                 | due_date            | bidirectional |                                          |
| gitlab_issue_id UDA | iid                 | set on creation |                                          |
| gitlab_project UDA  | project path        | set on creation |                                          |
| gitlab_url UDA      | web_url             | set on creation |                                          |
| gitlab_updated UDA  | updated_at          | updated each sync | used for conflict resolution            |

## Project Structure

```
tw-gitlab-sync/
├── pyproject.toml
├── CLAUDE.md                  # this file
├── README.md
├── src/
│   └── tw_gitlab_sync/
│       ├── __init__.py
│       ├── config.py          # load/validate config.toml
│       ├── mapping.py         # field mapping & conversion logic
│       ├── gitlab_client.py   # thin wrapper around python-gitlab
│       ├── tw_client.py       # thin wrapper around tasklib
│       ├── sync_engine.py     # core diff/merge/conflict resolution
│       ├── hooks/
│       │   ├── __init__.py
│       │   ├── on_add.py      # on-add hook logic
│       │   └── on_modify.py   # on-modify hook logic
│       ├── daemon.py          # polling loop / cron entry point
│       └── cli.py             # manual commands (sync, link, unlink, status)
├── hooks/                     # installable hook shims (thin scripts)
│   ├── on-add-gitlab-sync
│   └── on-modify-gitlab-sync
└── tests/
    ├── test_config.py
    ├── test_mapping.py
    ├── test_sync_engine.py
    ├── test_hooks.py
    └── conftest.py
```

## Hook Contract

Taskwarrior hooks are executables in `~/.task/hooks/`.

**on-add hooks**: receive 1 line of JSON (the new task) on stdin. Must emit 1 line of JSON (optionally modified task) on stdout. Optional second line is feedback text. Exit 0 = accept, non-zero = reject and abort.

**on-modify hooks**: receive 2 lines of JSON on stdin — line 1 is the original task, line 2 is the modified task. Must emit 1 line of JSON on stdout. Same exit code contract.

The hook shims in `hooks/` should be minimal — just import and call the actual logic from the installed `tw_gitlab_sync` package. Example shim:

```python
#!/usr/bin/env python3
import sys
from tw_gitlab_sync.hooks.on_add import handle
sys.exit(handle())
```

## Implementation Phases (build in this order)

### Phase 1: Config + Clients
- `config.py`: load and validate `config.toml`, provide defaults
- `gitlab_client.py`: initialize `python-gitlab`, provide methods for get/create/update/close issues, list comments, add comment
- `tw_client.py`: initialize `tasklib.TaskWarrior`, provide methods for querying `+gitlab` tasks, creating tasks with UDAs, updating tasks

### Phase 2: on-add Hook (outbound create)
- When a task with `+gitlab` tag is added, create a GitLab issue on the configured project
- Inject `gitlab_issue_id`, `gitlab_project`, `gitlab_url`, `gitlab_updated` UDAs back into the task JSON before returning it
- If no project can be resolved (from task project name via config, or default_project), print error feedback and exit non-zero

### Phase 3: on-modify Hook (outbound update)
- When a `+gitlab` task is modified, diff old vs new task
- Push changed fields to GitLab (description, status, priority, tags, due date)
- `status: completed` or `status: deleted` → close the GitLab issue
- Update `gitlab_updated` UDA
- Skip the sync if the modification was triggered by the inbound daemon (detect via a sentinel — e.g. a temporary tag `+_gl_sync` or an env var)

### Phase 4: Inbound Sync Daemon
- Poll GitLab for issues updated since last sync timestamp (store timestamp in `~/.config/tw-gitlab-sync/last_sync`)
- For each updated issue:
  - If matching task exists (by `gitlab_issue_id` UDA): diff and update the task
  - If no matching task (new issue assigned to user): create a new `+gitlab` task with UDAs populated
  - If issue was closed and task is still pending: complete the task
- Set sentinel to prevent on-modify hook from echoing changes back to GitLab during inbound sync
- Entry points: `tw-gitlab-sync daemon` (long-running) or suitable for cron/systemd timer

### Phase 5: Conflict Resolution
- Timestamp-based last-write-wins using `gitlab_updated` UDA vs task `modified` attribute
- If TW task modified more recently → push to GitLab
- If GitLab issue updated more recently → pull to Taskwarrior
- Log conflicts for user review

### Phase 6: CLI Wrapper
```
tw-gitlab sync                          # force full sync now
tw-gitlab link <task_id> <project>#<iid>  # link existing task to existing issue
tw-gitlab unlink <task_id>              # remove gitlab association from task
tw-gitlab status                        # show last sync time, pending changes, errors
tw-gitlab install-hooks                 # symlink hook shims into ~/.task/hooks/
tw-gitlab setup                         # interactive config + UDA setup
```

### Phase 7: Annotations ↔ Comments
- Outbound: new annotations on a `+gitlab` task → new comments on the GitLab issue
- Inbound: new comments on GitLab issue → new annotations on the TW task
- Track which comments/annotations have been synced to avoid duplicates (store comment IDs in an annotation prefix or a separate state file)
- This is the trickiest part — save it for last

## Key Design Decisions

- **Hooks should be fast.** Start with synchronous API calls in hooks (adds ~200-500ms). If latency is annoying, add an async queue (write to a local file/SQLite, let daemon flush it).
- **Avoid re-entrant sync loops.** The inbound daemon modifying a task will trigger on-modify. Use a sentinel mechanism (env var `TW_GITLAB_SYNC_ACTIVE=1` or temp tag) so the hook knows to pass through without pushing back to GitLab.
- **python-gitlab over glab CLI.** Direct API calls are faster, typed, and handle pagination/rate-limits properly.
- **tasklib over subprocess `task` calls.** Cleaner, faster, no output parsing.
- **UDAs are the link.** The `gitlab_issue_id` + `gitlab_project` UDA pair is the foreign key between the two systems. Never lose these.

## Dependencies

```toml
[project]
dependencies = [
    "python-gitlab>=4.0",
    "tasklib>=2.5",
    "tomli>=2.0;python_version<'3.11'",
    "click>=8.0",
]
```

## Testing Strategy

- Unit tests for `mapping.py` and `sync_engine.py` with mock data (no real API calls)
- Integration tests for `gitlab_client.py` against a test GitLab project (optional, needs token)
- Hook tests: pipe JSON through the hook functions and assert the output JSON
- Use `pytest` and `pytest-mock`

