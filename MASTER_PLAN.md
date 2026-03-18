# MASTER_PLAN: tw-gitlab-sync

## Identity

**Type:** CLI tool + Taskwarrior plugin
**Languages:** Python 3.10+ (100%)
**Root:** `/root/claude-threads`
**Created:** 2026-03-18
**Last updated:** 2026-03-18

tw-gitlab-sync is a bidirectional sync bridge between Taskwarrior and GitLab Issues. The user stays in Taskwarrior; teammates stay in GitLab. The `+gitlab` tag is the opt-in boundary -- any task tagged `+gitlab` syncs automatically. Outbound changes flow through Taskwarrior hooks in real time; inbound changes arrive via a polling daemon.

## Architecture

### Ecosystem Overview

tw-gitlab-sync is one piece of a broader personal productivity ecosystem centered on Taskwarrior.

```mermaid
graph TB
    TW["<b>Taskwarrior</b><br/>Primary task interface<br/>(local DB)"]

    GL["<b>GitLab</b><br/>Team collaboration"]
    VW["<b>VimWiki + TaskWiki</b><br/>Knowledge base (laptop)"]
    OB["<b>Obsidian</b><br/>Knowledge base (phone)"]
    GIT["<b>Git</b><br/>Markdown sync"]
    IOS["<b>iOS Task App</b><br/>(future, tabled)"]
    AI["<b>AI Agents</b><br/>(future, tabled)"]

    TW ===|"tw-gitlab-sync<br/><b>THIS PROJECT</b>"| GL
    TW -.-|"TaskWiki plugin<br/>(exists today)"| VW
    VW ===|"git push/pull<br/>(solved today)"| GIT
    OB ===|"git push/pull<br/>(solved today)"| GIT
    TW -.-|"future"| IOS
    TW -.-|"future"| AI

    style TW fill:#2d5016,stroke:#4a8c1c,color:#fff
    style GL fill:#4a235a,stroke:#7d3c98,color:#fff
    style VW fill:#1a3c5e,stroke:#2e6da4,color:#fff
    style OB fill:#1a3c5e,stroke:#2e6da4,color:#fff
    style GIT fill:#333,stroke:#666,color:#fff
    style IOS fill:#555,stroke:#888,color:#aaa
    style AI fill:#555,stroke:#888,color:#aaa
```

**Existing connections (solid lines):** TaskWiki links VimWiki to Taskwarrior. Git syncs VimWiki and Obsidian markdown.
**This project adds (bold):** tw-gitlab-sync bridges Taskwarrior to GitLab.
**Future (dashed):** iOS app and AI agents are tabled -- tracked as vision, not implementation scope.

### Data Flow

```mermaid
flowchart TB
    subgraph outbound["<b>Outbound Sync</b> (Taskwarrior → GitLab)"]
        direction TB
        U1["User runs:<br/><code>task add +gitlab 'Fix bug'</code>"]
        H1["<b>on-add hook</b><br/>Detects +gitlab tag"]
        R1["Resolve project<br/>(task project → config → default)"]
        GL1["<b>python-gitlab</b><br/>create_issue()"]
        UDA1["Inject UDAs back into task JSON<br/>gitlab_issue_id, gitlab_project,<br/>gitlab_url, gitlab_updated"]
        OUT1["Emit modified task JSON<br/>on stdout → Taskwarrior stores it"]

        U1 --> H1 --> R1 --> GL1 --> UDA1 --> OUT1
    end

    subgraph modify["<b>Outbound Update</b>"]
        direction TB
        U2["User runs:<br/><code>task 5 modify priority:H</code><br/>or <code>task 5 done</code>"]
        H2["<b>on-modify hook</b><br/>Reads old + new task JSON"]
        SEN2{"Sentinel check:<br/>TW_GITLAB_SYNC_ACTIVE=1?"}
        PASS["Pass through unchanged<br/>(prevent re-entrant loop)"]
        DIFF2["Diff old vs new fields"]
        GL2["<b>python-gitlab</b><br/>update_issue() / close"]
        OUT2["Emit task JSON on stdout"]

        U2 --> H2 --> SEN2
        SEN2 -->|Yes| PASS
        SEN2 -->|No| DIFF2 --> GL2 --> OUT2
    end

    subgraph inbound["<b>Inbound Sync</b> (GitLab → Taskwarrior)"]
        direction TB
        D1["<b>Daemon</b> polls GitLab<br/>(every N seconds)"]
        GL3["python-gitlab:<br/>list issues updated since last_sync"]
        MATCH{"Matching TW task<br/>exists? (by UDA)"}
        CREATE["Create new +gitlab task<br/>with UDAs populated"]
        UPDATE["Diff fields, resolve conflicts,<br/>update TW task"]
        CLOSE["Issue closed?<br/>→ complete TW task"]
        ENV["Set TW_GITLAB_SYNC_ACTIVE=1<br/>before tasklib writes<br/>(sentinel prevents hook echo)"]

        D1 --> GL3 --> MATCH
        MATCH -->|No| CREATE
        MATCH -->|Yes| UPDATE
        UPDATE --> CLOSE
        CREATE --> ENV
        UPDATE --> ENV
    end
```

### Module Architecture

```mermaid
graph TB
    subgraph cli_layer["CLI / Entry Points"]
        CLI["<b>cli.py</b><br/>Click commands:<br/>sync, link, unlink,<br/>status, setup,<br/>install-hooks"]
        HOOKS_ADD["<b>hooks/on_add.py</b><br/>on-add hook logic"]
        HOOKS_MOD["<b>hooks/on_modify.py</b><br/>on-modify hook logic"]
        DAEMON["<b>daemon.py</b><br/>Polling loop /<br/>cron entry point"]
    end

    subgraph core["Core Engine"]
        SYNC["<b>sync_engine.py</b><br/>Diff, merge,<br/>conflict resolution"]
        MAP["<b>mapping.py</b><br/>Field conversion<br/>TW ↔ GitLab"]
    end

    subgraph clients["Clients"]
        GLC["<b>gitlab_client.py</b><br/>Thin wrapper around<br/>python-gitlab"]
        TWC["<b>tw_client.py</b><br/>Thin wrapper around<br/>tasklib"]
    end

    subgraph foundation["Foundation"]
        CFG["<b>config.py</b><br/>TOML loading,<br/>validation, defaults"]
    end

    CLI --> SYNC
    CLI --> DAEMON
    HOOKS_ADD --> SYNC
    HOOKS_MOD --> SYNC
    DAEMON --> SYNC

    SYNC --> MAP
    SYNC --> GLC
    SYNC --> TWC

    MAP --> CFG
    GLC --> CFG
    TWC --> CFG

    style SYNC fill:#2d5016,stroke:#4a8c1c,color:#fff
    style GLC fill:#4a235a,stroke:#7d3c98,color:#fff
    style TWC fill:#1a3c5e,stroke:#2e6da4,color:#fff
    style CFG fill:#333,stroke:#666,color:#fff
```

### Field Mapping

```mermaid
graph LR
    subgraph tw["Taskwarrior"]
        TW_DESC["description"]
        TW_STATUS["status<br/>(completed/deleted)"]
        TW_PRI["priority<br/>(H/M/L)"]
        TW_TAGS["tags"]
        TW_DUE["due"]
        TW_ANN["annotations"]
        TW_PROJ["project"]
        TW_IID["gitlab_issue_id (UDA)"]
        TW_GPROJ["gitlab_project (UDA)"]
        TW_URL["gitlab_url (UDA)"]
        TW_UPD["gitlab_updated (UDA)"]
    end

    subgraph gl["GitLab Issue"]
        GL_TITLE["title"]
        GL_STATE["state<br/>(opened/closed)"]
        GL_LABELS["labels<br/>(priority::*)"]
        GL_LABELS2["labels<br/>(with prefix)"]
        GL_DUE["due_date"]
        GL_COMMENTS["comments/notes"]
        GL_PATH["project path"]
        GL_IID["iid"]
        GL_IID2["(same project path)"]
        GL_WEBURL["web_url"]
        GL_UPDATED["updated_at"]
    end

    TW_DESC <-->|"bidirectional"| GL_TITLE
    TW_STATUS <-->|"bidirectional"| GL_STATE
    TW_PRI <-->|"bidirectional<br/>via config mapping"| GL_LABELS
    TW_TAGS <-->|"bidirectional<br/>via tag_prefix"| GL_LABELS2
    TW_DUE <-->|"bidirectional"| GL_DUE
    TW_ANN <-->|"bidirectional<br/>(Phase 7)"| GL_COMMENTS
    TW_PROJ -.->|"resolved via<br/>config [projects]"| GL_PATH
    TW_IID -.->|"set on creation"| GL_IID
    TW_GPROJ -.->|"set on creation"| GL_IID2
    TW_URL -.->|"set on creation"| GL_WEBURL
    TW_UPD <-->|"updated each sync"| GL_UPDATED
```

### Directory Structure

```
tw-gitlab-sync/
  pyproject.toml                  — Package metadata, dependencies, entry points
  CLAUDE.md                       — Living spec (domain rules, tech stack, design decisions)
  MASTER_PLAN.md                  — This file (living project record)
  src/tw_gitlab_sync/
    __init__.py                   — Package version, top-level exports
    config.py                     — TOML config loading, validation, defaults
    mapping.py                    — Bidirectional field conversion (TW fields <-> GitLab fields)
    gitlab_client.py              — Thin wrapper around python-gitlab (CRUD issues, comments)
    tw_client.py                  — Thin wrapper around tasklib (query/create/update tasks)
    sync_engine.py                — Diff, merge, conflict resolution, sync orchestration
    hooks/
      __init__.py
      on_add.py                   — on-add hook logic (outbound create)
      on_modify.py                — on-modify hook logic (outbound update)
    daemon.py                     — Inbound polling loop / cron entry point
    cli.py                        — Click CLI (sync, link, unlink, status, setup, install-hooks)
  hooks/
    on-add-gitlab-sync            — Thin shim installed into ~/.task/hooks/
    on-modify-gitlab-sync         — Thin shim installed into ~/.task/hooks/
  tests/
    conftest.py                   — Shared fixtures, mock factories
    test_config.py
    test_mapping.py
    test_gitlab_client.py
    test_tw_client.py
    test_sync_engine.py
    test_hooks.py
    test_daemon.py
    test_cli.py
```

## Original Intent

> The user lives in Taskwarrior; teammates live in GitLab. This project bridges the gap so the user never has to leave the terminal to manage GitLab issues. The `+gitlab` tag is the opt-in boundary. Two-way sync: hooks push changes out in real time, a polling daemon pulls changes in. No over-engineering -- `gitlab_client.py` is a thin wrapper around python-gitlab, not an abstract protocol. Build the 7 phases from CLAUDE.md in order. Keep it grounded and actionable.

## Principles

1. **Taskwarrior is home.** Every design decision optimizes for the Taskwarrior user experience. The user should never need to open GitLab to manage their own tasks.

2. **No data loss, ever.** Sync conflicts log to a file for human review. Deletions are soft (close, not destroy). If in doubt, preserve both versions.

3. **Direct over abstract.** `gitlab_client.py` calls python-gitlab directly. `sync_engine.py` calls `gitlab_client` directly. No unnecessary abstraction layers, protocols, or indirection. Build what is needed now.

4. **Hooks are fast, daemon is thorough.** Outbound sync (hooks) prioritizes speed -- synchronous API calls with minimal logic. Inbound sync (daemon) can take its time -- full diffing, conflict resolution, comment sync.

5. **Explicit over magical.** The `+gitlab` tag is opt-in. UDAs store the foreign key visibly. Config is a readable TOML file. Nothing happens behind the user's back.

---

## Decision Log

| Date | DEC-ID | Initiative | Decision | Rationale |
|------|--------|-----------|----------|-----------|
| 2026-03-18 | DEC-SYNC-001 | tw-gitlab-sync | Synchronous API calls in hooks, no async queue initially | Adds ~200-500ms per hook invocation but avoids queue/SQLite complexity. CLAUDE.md endorses this. Can retrofit async queue later if latency is problematic. Addresses: REQ-GOAL-002 |
| 2026-03-18 | DEC-SYNC-002 | tw-gitlab-sync | Environment variable sentinel (TW_GITLAB_SYNC_ACTIVE=1) for re-entrancy prevention | Simpler than temp-tag approach -- no task data pollution. Daemon sets env var before modifying tasks via tasklib; hooks check it and pass through. Addresses: REQ-P0-005 |
| 2026-03-18 | DEC-SYNC-003 | tw-gitlab-sync | JSON file for sync state with configurable location and flock concurrency | JSON is human-readable (`cat state.json` to debug). Location configurable via `sync.state_dir` in config.toml (default: `~/.config/tw-gitlab-sync/`). Concurrent access protected by `fcntl.flock()` on a `.lock` file -- hooks and daemon coordinate safely even when multiple task operations fire simultaneously. Addresses: REQ-P0-006 |
| 2026-03-18 | DEC-SYNC-004 | tw-gitlab-sync | Last-write-wins conflict resolution using timestamps | Simple, predictable, correct for single-user-with-team workflows. Compares gitlab_updated UDA vs remote updated_at. Conflicts logged for auditability. Addresses: REQ-P0-007 |
| 2026-03-18 | DEC-SYNC-005 | tw-gitlab-sync | Direct gitlab_client.py -- no abstract RemoteTracker protocol | The sync engine calls gitlab_client directly. No protocols.py, no models.py, no indirection. If a second backend is ever needed, refactoring to a protocol at that time costs less than maintaining unused abstractions now. YAGNI. Addresses: REQ-NOGO-003 |
| 2026-03-18 | DEC-SYNC-006 | tw-gitlab-sync | UDA names stay GitLab-specific (gitlab_issue_id, gitlab_project, etc.) | UDAs are user-visible in `task info` output. Generic names would confuse users. If future backends appear, they get their own UDA namespace. Addresses: REQ-NOGO-003 |
| 2026-03-18 | DEC-SYNC-007 | tw-gitlab-sync | Comment dedup via annotation-hash-to-comment-ID map in state.json | Deterministic hash of annotation text + entry date maps to GitLab comment ID. Stored in state.json. Simple, no extra DB. Addresses: REQ-P1-002 |
| 2026-03-18 | DEC-SYNC-008 | tw-gitlab-sync | flock-based concurrency for state.json access | Multiple concurrent task operations (e.g., rapid `task add` calls) can trigger simultaneous hook processes that read/write state.json. Use `fcntl.flock()` on a `state.lock` file (adjacent to state.json) to serialize access. Lock is held only during read-modify-write, not during API calls. Addresses: REQ-P0-006 |

---

## Active Initiatives

### Initiative: tw-gitlab-sync
**Status:** active
**Started:** 2026-03-18
**Goal:** Implement bidirectional Taskwarrior <-> GitLab Issues synchronization across 7 phases, from config loading to annotation/comment sync.

> A developer managing personal tasks in Taskwarrior and collaborating with a team on GitLab must currently duplicate effort: creating issues in both systems, checking GitLab's web UI for updates, and manually closing issues when tasks are done. This friction occurs multiple times daily and causes tasks to fall through the cracks. tw-gitlab-sync eliminates this by making the `+gitlab` tag a sync boundary -- tag it once, and both systems stay in sync.

**Dominant Constraint:** simplicity

#### Goals

- **REQ-GOAL-001:** Eliminate manual duplication -- a task tagged `+gitlab` automatically creates and syncs a GitLab issue without browser interaction.
- **REQ-GOAL-002:** Sync latency under 1 second for outbound (hook execution), under configured polling interval for inbound.
- **REQ-GOAL-003:** Zero data loss -- conflicts detected, logged, resolved deterministically; no silent overwrites.
- **REQ-GOAL-004:** Single-command setup (`tw-gitlab setup` configures everything).
- **REQ-GOAL-005:** Full annotation <-> comment bidirectional sync with deduplication (Phase 7).

#### Non-Goals

- **REQ-NOGO-001:** Real-time WebSocket/streaming from GitLab -- polling at configurable intervals is sufficient for single-user. Too complex for this scope.
- **REQ-NOGO-002:** Multi-user conflict resolution (two TW users syncing to the same issue). This is a single-user-to-team bridge.
- **REQ-NOGO-003:** Abstract remote tracker protocol or generic backend interface. Build for GitLab directly. Refactor if/when a second backend is actually needed.
- **REQ-NOGO-004:** GUI or web interface. Terminal-native, CLI only.
- **REQ-NOGO-005:** Syncing attachments or rich-text formatting. Text fields only.

#### Requirements

**Must-Have (P0)**

- **REQ-P0-001:** Config loading from `~/.config/tw-gitlab-sync/config.toml` with validation and sensible defaults.
  Acceptance: Given a valid config.toml, when config is loaded, then all fields are accessible as typed attributes. Given a missing file, then a clear error identifies what's missing.

- **REQ-P0-002:** GitLab client wrapping python-gitlab: create, read, update, close issues; list/add comments.
  Acceptance: Given valid credentials, when create_issue() is called, then a GitLab issue exists and the response includes iid, web_url, updated_at.

- **REQ-P0-003:** Taskwarrior client wrapping tasklib: query +gitlab tasks, create tasks with UDAs, update tasks.
  Acceptance: Given a TW database, when get_synced_tasks() is called, then all +gitlab tasks are returned with UDA values.

- **REQ-P0-004:** on-add hook creates GitLab issue when +gitlab task is added, injects UDAs.
  Acceptance: Given task JSON with +gitlab on stdin, when hook runs, then stdout has task JSON with gitlab_issue_id, gitlab_project, gitlab_url, gitlab_updated. A GitLab issue exists.

- **REQ-P0-005:** on-modify hook pushes field changes to GitLab, skips re-entrant modifications via sentinel.
  Acceptance: Given old/new task JSON where description changed, when hook runs, then GitLab issue title is updated. Given TW_GITLAB_SYNC_ACTIVE=1, hook passes through without API calls.

- **REQ-P0-006:** Inbound daemon polls GitLab, updates/creates local tasks, prevents re-entrant hooks.
  Acceptance: Given a GitLab issue updated after last_sync, when daemon runs, then the TW task is updated (or created if new). on-modify hook does NOT echo back.

- **REQ-P0-007:** Conflict resolution using last-write-wins with timestamp comparison.
  Acceptance: Given task modified locally at T1 and issue modified remotely at T2 where T2 > T1, then GitLab values overwrite local. Conflict is logged.

- **REQ-P0-008:** Field mapping: description<->title, status<->state, priority<->labels, tags<->labels, due<->due_date.
  Acceptance: Given TW task with priority:H, when mapped, then result includes label from config mapping.priority_high. Roundtrip preserves values.

**Nice-to-Have (P1)**

- **REQ-P1-001:** CLI commands: sync, link, unlink, status, install-hooks, setup.
- **REQ-P1-002:** Annotation <-> comment bidirectional sync with deduplication.

**Future Consideration (P2)**

- **REQ-P2-001:** Async hook queue -- hooks write to local queue, daemon flushes. Reduces hook latency to near-zero.
- **REQ-P2-002:** Systemd service/timer unit for daemon management.
- **REQ-P2-003:** Additional backends (GitHub, Jira) -- refactor to protocol if this ever happens.

#### Definition of Done

All 7 phases implemented and tested. User can: add a +gitlab task and see it on GitLab (Phase 2), modify/complete tasks and see updates on GitLab (Phase 3), receive teammate changes in `task list` (Phase 4), manage sync via CLI (Phase 6), and have annotations flow as comments (Phase 7). Conflict resolution works with logging (Phase 5). `tw-gitlab setup` bootstraps everything. All unit tests pass. No real API calls in tests.

#### Architectural Decisions

- **DEC-SYNC-001:** Synchronous API calls in hooks
  Addresses: REQ-GOAL-002.
  Rationale: Adds ~200-500ms but avoids queue complexity. CLAUDE.md endorses this.

- **DEC-SYNC-002:** Environment variable sentinel for re-entrancy
  Addresses: REQ-P0-005.
  Rationale: Cleaner than temp-tag. No task data pollution.

- **DEC-SYNC-003:** JSON file for sync state with configurable location and flock concurrency
  Addresses: REQ-P0-006.
  Rationale: JSON is human-readable (`cat state.json` to debug). Location configurable via `sync.state_dir` in config.toml (default: `~/.config/tw-gitlab-sync/`). Concurrent access protected by `fcntl.flock()` on a `.lock` file adjacent to state.json.

- **DEC-SYNC-008:** flock-based concurrency for state.json access
  Addresses: REQ-P0-006.
  Rationale: Multiple concurrent task operations (rapid `task add` calls, daemon + hook simultaneously) can race on state.json reads/writes. `fcntl.flock()` on `state.lock` serializes the read-modify-write cycle. Lock held only during file I/O, not during API calls, so hooks stay fast.

- **DEC-SYNC-004:** Last-write-wins conflict resolution
  Addresses: REQ-P0-007.
  Rationale: Simple, predictable, correct for single-user workflows.

- **DEC-SYNC-005:** Direct gitlab_client -- no abstract protocol
  Addresses: REQ-NOGO-003.
  Rationale: YAGNI. Sync engine calls gitlab_client directly. Refactor when a second backend actually materializes.

- **DEC-SYNC-006:** GitLab-specific UDA names
  Addresses: REQ-NOGO-003.
  Rationale: User-facing clarity. Future backends get their own UDA namespace.

- **DEC-SYNC-007:** Comment dedup via hash-to-ID map in state.json
  Addresses: REQ-P1-002.
  Rationale: Deterministic hash avoids duplicates. No extra database.

**Research Gate:** Skipped. All technology choices are prescribed by the user (python-gitlab, tasklib, Click, TOML). The bidirectional sync pattern with timestamp conflict resolution is well-understood. No unfamiliar domains.

#### Interface Contracts

**Contract: gitlab_client.GitLabClient**
```python
class GitLabClient:
    def __init__(self, config: Config): ...
    def create_issue(self, project: str, title: str, **fields) -> dict: ...
        # Returns: {"iid": int, "web_url": str, "updated_at": str, "labels": [...], ...}
    def get_issue(self, project: str, iid: int) -> dict: ...
    def update_issue(self, project: str, iid: int, **fields) -> dict: ...
    def close_issue(self, project: str, iid: int) -> dict: ...
    def list_updated_issues(self, project: str, since: str) -> list[dict]: ...
    def add_comment(self, project: str, iid: int, body: str) -> dict: ...
    def list_comments(self, project: str, iid: int) -> list[dict]: ...
```
- Consumed by: `sync_engine.py` for all GitLab operations
- Test expectations: Mock python-gitlab objects, verify correct API calls, error handling

**Contract: tw_client.TWClient**
```python
class TWClient:
    def __init__(self, config: Config): ...
    def get_synced_tasks(self) -> list: ...           # All tasks with +gitlab tag
    def get_task_by_gitlab_id(self, project: str, iid: int) -> Task | None: ...
    def create_task(self, description: str, **fields) -> Task: ...
    def update_task(self, task: Task, **fields) -> Task: ...
    def complete_task(self, task: Task) -> None: ...
```
- Consumed by: `sync_engine.py` for all Taskwarrior operations
- Test expectations: Mock tasklib.TaskWarrior, verify query patterns, UDA handling

**Contract: mapping.FieldMapper**
```python
class FieldMapper:
    def __init__(self, config: Config): ...
    def task_to_gitlab(self, task: dict) -> dict: ...     # TW fields -> GitLab issue fields
    def gitlab_to_task(self, issue: dict) -> dict: ...    # GitLab issue -> TW task fields
    def diff_fields(self, old: dict, new: dict) -> list[tuple[str, Any, Any]]: ...
```
- Consumed by: `sync_engine.py` for all field conversions
- Test expectations: Roundtrip consistency, priority mapping, tag prefix handling

**Contract: sync_engine.SyncEngine**
```python
class SyncEngine:
    def __init__(self, gitlab: GitLabClient, tw: TWClient, mapper: FieldMapper, config: Config): ...
    def sync_outbound_create(self, task: dict) -> dict: ...        # Returns task with UDAs
    def sync_outbound_update(self, old_task: dict, new_task: dict) -> dict: ...
    def sync_inbound(self) -> dict: ...                            # Returns {created: N, updated: M, ...}
    def resolve_conflict(self, local_updated: str, remote_updated: str) -> str: ...  # "local" | "remote"
```
- Consumed by: `hooks/on_add.py`, `hooks/on_modify.py`, `daemon.py`, `cli.py`
- Test expectations: Outbound create returns task with all 4 UDAs. Inbound handles create/update/complete. Conflict resolution is timestamp-based.

#### Waves

##### Initiative Summary
- **Total items:** 9
- **Critical path:** 5 waves (W1 -> W2 -> W3 -> W4 -> W5)
- **Max width:** 2 (Waves 1, 2, 3, 5 each have 2 parallel items)
- **Gates:** 3 review (sync engine, daemon, comments)

##### Wave 1: Foundation (no dependencies)
**Status:** planned
**Parallel dispatches:** 2

**W1-A: Project Scaffolding + Config** -- Weight: S, Gate: none, Deps: none -- [#1](https://github.com/Mastermjr/tksync/issues/1)

Set up the Python package structure and implement config loading.

- Create `pyproject.toml` with dependencies: python-gitlab>=4.0, tasklib>=2.5, tomli>=2.0;python_version<'3.11', click>=8.0
- Register entry point: `tw-gitlab = "tw_gitlab_sync.cli:cli"`
- Create `src/tw_gitlab_sync/__init__.py` with version
- Implement `config.py`:
  - Load TOML from `~/.config/tw-gitlab-sync/config.toml`
  - Config dataclass with typed fields and defaults for all sections (gitlab, sync, mapping, projects)
  - `sync.state_dir` field: configurable location for state.json and state.lock (default: `~/.config/tw-gitlab-sync/`)
  - Validate required fields (gitlab.token must be non-empty)
  - Raise clear errors on missing file or invalid config
- **Critical files:** `pyproject.toml`, `src/tw_gitlab_sync/__init__.py`, `src/tw_gitlab_sync/config.py`
- **Integration:** `config.py` is imported by every other module as the shared configuration source.
- **Tests:** `tests/test_config.py` -- valid config loading, missing file error, missing required fields, default values, config with all optional sections
- **DoD:** Config loads from TOML with typed defaults. Clear errors on bad input. Tests pass. Satisfies REQ-P0-001.

---

**W1-B: Field Mapping** -- Weight: S, Gate: none, Deps: none -- [#2](https://github.com/Mastermjr/tksync/issues/2)

Implement bidirectional field mapping between TW task dicts and GitLab issue dicts.

- Implement `mapping.py` with FieldMapper class
- `task_to_gitlab()`: description->title, status->state, priority->labels (via config mapping), tags->labels (via config tag_prefix), due->due_date
- `gitlab_to_task()`: reverse mapping
- `diff_fields()`: compare two task dicts, return list of (field_name, old_value, new_value) tuples
- Handle edge cases: missing fields, None values, empty tags, priority label not in config
- **Critical files:** `src/tw_gitlab_sync/mapping.py`
- **Integration:** Consumed by `sync_engine.py` for all field conversion. Config mapping section drives priority/tag label names.
- **Tests:** `tests/test_mapping.py` -- roundtrip consistency, priority mapping each direction, tag prefix handling, diff detection, None/empty edge cases
- **DoD:** Roundtrip mapping preserves all field values. Diff catches all mapped field changes. Tests pass. Satisfies REQ-P0-008.

##### Wave 2: Clients (depends on Wave 1)
**Status:** planned
**Parallel dispatches:** 2
**Blocked by:** W1-A

**W2-A: GitLab Client** -- Weight: M, Gate: none, Deps: W1-A -- [#3](https://github.com/Mastermjr/tksync/issues/3)

Implement the GitLab API wrapper using python-gitlab.

- Implement `gitlab_client.py` with GitLabClient class
- `__init__()`: initialize `gitlab.Gitlab` from config (host, token)
- `create_issue(project, title, **fields)`: create issue, return dict with iid, web_url, updated_at, labels
- `get_issue(project, iid)`: fetch single issue
- `update_issue(project, iid, **fields)`: update title, labels, due_date, description
- `close_issue(project, iid)`: close via state_event='close'
- `list_updated_issues(project, since)`: list issues updated after timestamp, handle pagination
- `add_comment(project, iid, body)`: add note to issue
- `list_comments(project, iid)`: list notes, filter out system notes
- Handle API errors: auth failure, network error, 404, rate limiting -- raise clear exceptions
- **Critical files:** `src/tw_gitlab_sync/gitlab_client.py`
- **Integration:** Instantiated by `cli.py` and `daemon.py`. Passed to SyncEngine constructor.
- **Tests:** `tests/test_gitlab_client.py` -- mock python-gitlab objects, verify each method calls correct API, error handling (auth, network, 404)
- **DoD:** All CRUD operations work against mocked python-gitlab. Errors raise clean exceptions. Tests pass. Satisfies REQ-P0-002.

---

**W2-B: Taskwarrior Client** -- Weight: M, Gate: none, Deps: W1-A -- [#4](https://github.com/Mastermjr/tksync/issues/4)

Implement the Taskwarrior wrapper using tasklib.

- Implement `tw_client.py` with TWClient class
- `__init__()`: initialize `tasklib.TaskWarrior`
- `get_synced_tasks()`: query tasks with +gitlab tag, return with UDA values
- `get_task_by_gitlab_id(project, iid)`: find task by gitlab_issue_id + gitlab_project UDAs
- `create_task(description, **fields)`: create task with tags, UDAs, and project
- `update_task(task, **fields)`: update task fields, set gitlab_updated UDA
- `complete_task(task)`: mark task done
- Sentinel support: set `os.environ['TW_GITLAB_SYNC_ACTIVE'] = '1'` during modifications, unset after
- **Critical files:** `src/tw_gitlab_sync/tw_client.py`
- **Integration:** Instantiated by `cli.py` and `daemon.py`. Passed to SyncEngine constructor.
- **Tests:** `tests/test_tw_client.py` -- mock tasklib.TaskWarrior, verify query patterns, UDA handling, sentinel env var set/unset
- **DoD:** Client can CRUD tasks with UDAs. Sentinel mechanism works. Tests pass. Satisfies REQ-P0-003.

##### Wave 3: Sync Engine + Outbound Hooks (depends on Wave 2)
**Status:** planned
**Parallel dispatches:** 1 then 2

W3-A runs first; W3-B and W3-C run in parallel after W3-A completes.

**W3-A: Sync Engine Core** -- Weight: L, Gate: review, Deps: W1-A, W1-B, W2-A, W2-B -- [#5](https://github.com/Mastermjr/tksync/issues/5)

Implement the sync engine that orchestrates all operations.

- Implement `sync_engine.py` with SyncEngine class
- `__init__(gitlab, tw, mapper, config)`: store dependencies
- `sync_outbound_create(task)`: map fields via mapper, call gitlab.create_issue(), inject UDAs (gitlab_issue_id, gitlab_project, gitlab_url, gitlab_updated) into task dict, return modified task
- `sync_outbound_update(old_task, new_task)`: diff fields via mapper, call gitlab.update_issue() with changed fields. If status changed to completed/deleted, call gitlab.close_issue(). Update gitlab_updated UDA. Return modified task.
- `sync_inbound()`: call gitlab.list_updated_issues() for each configured project. For each issue: find matching TW task by gitlab_issue_id, diff, resolve conflict, update or create task. Return summary dict {created: N, updated: M, completed: K, conflicts: J}.
- `resolve_conflict(local_updated, remote_updated)`: parse ISO timestamps, return "local" or "remote" based on which is newer
- Conflict logging: append conflict details to `~/.config/tw-gitlab-sync/conflicts.log`
- **Critical files:** `src/tw_gitlab_sync/sync_engine.py`
- **Integration:** Central orchestrator consumed by hooks, daemon, and CLI. Takes GitLabClient, TWClient, FieldMapper, Config in constructor.
- **Tests:** `tests/test_sync_engine.py` -- mock gitlab_client + tw_client. Test outbound create (UDA injection), outbound update (diff + push), inbound sync (create/update/complete), conflict resolution (local wins, remote wins), error isolation.
- **DoD:** Outbound create returns task with 4 UDAs. Outbound update pushes only changed fields. Inbound handles all scenarios. Conflicts logged. Tests pass. Satisfies REQ-P0-007, REQ-GOAL-003.

---

**W3-B: on-add Hook** -- Weight: M, Gate: none, Deps: W3-A -- [#6](https://github.com/Mastermjr/tksync/issues/6)

Implement the on-add hook for outbound task creation.

- Implement `hooks/on_add.py` with `handle()` function:
  - Read 1 line of task JSON from stdin
  - Parse JSON, check for +gitlab tag. If absent, emit unchanged and exit 0.
  - Resolve project: check task['project'] in config [projects] mapping, fall back to config default_project, else print error and exit non-zero
  - Initialize Config, GitLabClient, TWClient, FieldMapper, SyncEngine
  - Call sync_engine.sync_outbound_create(task)
  - Emit modified task JSON on stdout (line 1)
  - Emit feedback "Created GitLab issue #{iid} in {project}" on stdout (line 2)
  - Exit 0 on success, non-zero on failure with error message
- Create hook shim `hooks/on-add-gitlab-sync`:
  ```python
  #!/usr/bin/env python3
  import sys
  from tw_gitlab_sync.hooks.on_add import handle
  sys.exit(handle())
  ```
- **Critical files:** `src/tw_gitlab_sync/hooks/__init__.py`, `src/tw_gitlab_sync/hooks/on_add.py`, `hooks/on-add-gitlab-sync`
- **Integration:** Shim installed into `~/.task/hooks/` via symlink (by `tw-gitlab install-hooks`).
- **Tests:** `tests/test_hooks.py` -- pipe JSON through handle(), assert output JSON has UDAs, test no-gitlab-tag passthrough, test project resolution failure, test API error handling
- **DoD:** Hook creates GitLab issue and injects UDAs for +gitlab tasks. Passes through non-gitlab tasks. Exits non-zero with message on failure. Tests pass. Satisfies REQ-P0-004, REQ-UJ-001.

---

**W3-C: on-modify Hook** -- Weight: M, Gate: none, Deps: W3-A -- [#7](https://github.com/Mastermjr/tksync/issues/7)

Implement the on-modify hook for outbound task updates.

- Implement `hooks/on_modify.py` with `handle()` function:
  - Read 2 lines from stdin: original task JSON (line 1), modified task JSON (line 2)
  - If `os.environ.get('TW_GITLAB_SYNC_ACTIVE') == '1'`, emit new task unchanged, exit 0 (sentinel)
  - If task doesn't have +gitlab tag (neither old nor new), pass through
  - If +gitlab tag was just added (new has it, old doesn't), treat as outbound create
  - Call sync_engine.sync_outbound_update(old, new)
  - Handle status transitions: completed/deleted -> close issue
  - Emit modified task JSON on stdout, exit 0
- Create hook shim `hooks/on-modify-gitlab-sync`
- **Critical files:** `src/tw_gitlab_sync/hooks/on_modify.py`, `hooks/on-modify-gitlab-sync`
- **Integration:** Shim installed into `~/.task/hooks/` via symlink. Coordinates with daemon sentinel.
- **Tests:** `tests/test_hooks.py` -- description change pushes update, status:completed closes issue, sentinel passthrough, tag addition triggers create, error handling
- **DoD:** Hook pushes field changes to GitLab. Closes issue on task completion. Passes through with sentinel set. Tests pass. Satisfies REQ-P0-005, REQ-UJ-002.

##### Wave 4: Inbound Sync (depends on Wave 3)
**Status:** planned
**Parallel dispatches:** 1
**Blocked by:** W3-A

**W4-A: Inbound Sync Daemon** -- Weight: L, Gate: review, Deps: W3-A -- [#8](https://github.com/Mastermjr/tksync/issues/8)

Implement the polling daemon for inbound sync.

- Implement `daemon.py`:
  - `load_state()` / `save_state()`: read/write `~/.config/tw-gitlab-sync/state.json` with `{"last_sync": "ISO-8601", "comment_map": {}}`
  - `sync_once(config)`: single sync cycle -- load last_sync, initialize clients and sync engine, call sync_engine.sync_inbound(), update last_sync, save state. Set TW_GITLAB_SYNC_ACTIVE=1 env var before tasklib writes, unset after.
  - `run_daemon(config)`: loop calling sync_once() at config.sync.interval_seconds, handle SIGTERM/SIGINT for graceful shutdown
  - Handle errors per-issue: one failed issue doesn't abort the cycle. Log errors and continue.
  - Log sync results: "Synced: created N, updated M, completed K, conflicts J"
  - Support long-running daemon mode and single-shot mode (for cron)
- **Critical files:** `src/tw_gitlab_sync/daemon.py`
- **Integration:** Entry point via CLI (`tw-gitlab daemon` / `tw-gitlab sync`). Uses SyncEngine.sync_inbound(). Reads/writes state.json.
- **Tests:** `tests/test_daemon.py` -- mock SyncEngine, test state file read/write, test error isolation per-issue, test sentinel env var lifecycle, test graceful shutdown signal handling
- **DoD:** Daemon polls and syncs. State file persists. Sentinel prevents re-entrant hooks. Per-issue error isolation. Tests pass. Satisfies REQ-P0-006, REQ-UJ-003.

##### Wave 5: CLI + Comments (depends on Wave 4)
**Status:** planned
**Parallel dispatches:** 2
**Blocked by:** W3-A, W4-A

**W5-A: CLI Wrapper** -- Weight: M, Gate: none, Deps: W3-A, W4-A -- [#9](https://github.com/Mastermjr/tksync/issues/9)

Implement the Click CLI with all user commands.

- Implement `cli.py` using Click:
  - `tw-gitlab sync`: call daemon.sync_once() -- force full sync now
  - `tw-gitlab link <task_id> <project>#<iid>`: fetch GitLab issue, set UDAs on existing task, add +gitlab tag
  - `tw-gitlab unlink <task_id>`: remove gitlab_* UDAs from task, remove +gitlab tag
  - `tw-gitlab status`: show last sync time (from state.json), count of synced tasks, recent errors
  - `tw-gitlab install-hooks`: find package's hooks/ dir, symlink shims into `~/.task/hooks/`, verify they're executable
  - `tw-gitlab setup`: interactive wizard -- prompt for GitLab host/token/default_project, write config.toml, append UDA definitions to .taskrc, offer to install hooks
- Register entry point in pyproject.toml: `tw-gitlab = "tw_gitlab_sync.cli:cli"`
- **Critical files:** `src/tw_gitlab_sync/cli.py`
- **Integration:** Imports all other modules. Registered as console script in pyproject.toml.
- **Tests:** `tests/test_cli.py` -- Click CliRunner for each command's happy path and error cases. Test setup writes valid config. Test install-hooks creates symlinks.
- **DoD:** All 6 CLI commands work. Setup creates valid config and UDAs. Install-hooks creates working symlinks. Tests pass. Satisfies REQ-P1-001, REQ-UJ-005, REQ-UJ-006, REQ-GOAL-004.

---

**W5-B: Annotation <-> Comment Sync** -- Weight: L, Gate: review, Deps: W4-A -- [#10](https://github.com/Mastermjr/tksync/issues/10)

Implement bidirectional annotation/comment sync with deduplication (Phase 7 from CLAUDE.md -- the trickiest part).

- Extend `sync_engine.py` with comment sync methods:
  - `sync_outbound_comments(task, state)`: compare task annotations against comment_map in state. For new annotations (hash not in map), call gitlab.add_comment(). Record hash->comment_id in state.
  - `sync_inbound_comments(task, issue, state)`: call gitlab.list_comments(). For comments not already tracked (comment_id not in map values), create TW annotation. Record in state.
- Annotation hash: deterministic hash of `annotation_text + entry_date` (to handle duplicate text at different times)
- Comment map in state.json: `{"comment_map": {"myteam/myapp#42": {"hash1": "comment_id_1", ...}}}`
- Integrate outbound comment sync into on-modify hook flow
- Integrate inbound comment sync into daemon sync cycle
- Handle annotation format: TW stores annotations as list of {entry: datetime, description: text}
- **Critical files:** `src/tw_gitlab_sync/sync_engine.py` (extended), `src/tw_gitlab_sync/hooks/on_modify.py` (extended), `src/tw_gitlab_sync/daemon.py` (extended)
- **Integration:** Comment sync methods called by existing outbound (on-modify hook calls sync_outbound_comments after field sync) and inbound (daemon calls sync_inbound_comments for each task/issue pair) flows. state.json extended with comment_map.
- **Tests:** `tests/test_sync_engine.py` (extended) -- new annotation creates comment, new comment creates annotation, no duplicates on re-sync, comment map persistence, hash determinism
- **DoD:** New annotations create GitLab comments. New comments create TW annotations. No duplicates on re-sync. Comment map persists across daemon restarts. Tests pass. Satisfies REQ-P1-002, REQ-UJ-004.

##### Critical Files
- `src/tw_gitlab_sync/config.py` -- loaded by every module, foundation of the system
- `src/tw_gitlab_sync/sync_engine.py` -- central orchestrator, most complex logic
- `src/tw_gitlab_sync/gitlab_client.py` -- all GitLab API interaction
- `src/tw_gitlab_sync/hooks/on_add.py` -- outbound create path, user's first experience
- `src/tw_gitlab_sync/daemon.py` -- inbound sync, sentinel coordination

##### Decision Log
<!-- Guardian appends here after wave completion -->

#### tw-gitlab-sync Worktree Strategy

Main is sacred. Each wave dispatches parallel worktrees:
- **Wave 1:** `.worktrees/w1a-config` on branch `feat/config`, `.worktrees/w1b-mapping` on branch `feat/mapping`
- **Wave 2:** `.worktrees/w2a-gitlab-client` on branch `feat/gitlab-client`, `.worktrees/w2b-tw-client` on branch `feat/tw-client`
- **Wave 3:** `.worktrees/w3a-sync-engine` on branch `feat/sync-engine` (then `.worktrees/w3b-on-add` on `feat/on-add-hook`, `.worktrees/w3c-on-modify` on `feat/on-modify-hook` after W3-A merges)
- **Wave 4:** `.worktrees/w4a-daemon` on branch `feat/daemon`
- **Wave 5:** `.worktrees/w5a-cli` on branch `feat/cli`, `.worktrees/w5b-comments` on branch `feat/comment-sync`

#### tw-gitlab-sync References

- [python-gitlab docs](https://python-gitlab.readthedocs.io/en/stable/)
- [tasklib docs](https://tasklib.readthedocs.io/en/latest/)
- [Taskwarrior hooks spec](https://taskwarrior.org/docs/hooks/)
- [Click docs](https://click.palletsprojects.com/)
- CLAUDE.md in this repository -- the authoritative domain spec

---

## Future Vision

These are ecosystem ideas tracked for context. They are NOT in scope for tw-gitlab-sync and have no implementation phases, issues, or timelines.

### VimWiki + Obsidian Knowledge Sync
VimWiki on the laptop and Obsidian on the phone both read/write markdown. Git already syncs them. This is a solved problem -- no tool needed. TaskWiki (existing VimWiki plugin) links wiki pages to Taskwarrior tasks.

### iOS Task App
A mobile app for reading/creating Taskwarrior tasks from iPhone. Tabled. Would require a sync server or Taskserver. Separate project entirely.

### AI Agent Integration
AI agents (Claude, etc.) that can read/write Taskwarrior tasks programmatically. If an agent creates +gitlab tasks, the hook pipeline handles GitLab sync automatically via tw-gitlab-sync. The TWClient code could be reused. Tabled -- depends on tw-gitlab-sync being stable first.

### Multi-Backend Sync
If a second backend (GitHub Issues, Jira) is ever needed, refactor gitlab_client.py's interface into a formal Protocol and make sync_engine.py generic. This is a future initiative, not premature abstraction. Build it when the second backend is real.

---

## Completed Initiatives

| Initiative | Period | Phases | Key Decisions | Archived |
|-----------|--------|--------|---------------|----------|
| *(none yet)* | | | | |

---

## Parked Issues

| Issue | Description | Reason Parked |
|-------|-------------|---------------|
| *(none yet)* | | |
