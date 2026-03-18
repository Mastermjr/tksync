"""
Bidirectional field mapping between Taskwarrior task dicts and GitLab issue dicts.

@decision DEC-SYNC-MAP-002
@title FieldMapper: pure dict-in / dict-out with no side effects
@status accepted
@rationale FieldMapper operates only on Python dicts. It has no knowledge of the
           GitLab API, tasklib, or the filesystem -- those concerns belong to
           gitlab_client.py, tw_client.py, and sync_engine.py respectively.
           This makes it trivially testable without mocks and freely reusable
           across the on-add hook, on-modify hook, and inbound daemon.

@decision DEC-SYNC-MAP-003
@title Taskwarrior due field: accept both compact ISO (20260318T120000Z) and date-only
@status accepted
@rationale Taskwarrior stores due as a compact ISO 8601 string (YYYYMMDDTHHMMSSz).
           GitLab stores due_date as YYYY-MM-DD. task_to_gitlab() normalises to
           YYYY-MM-DD for GitLab. gitlab_to_task() stores YYYY-MM-DD directly
           (Taskwarrior also accepts this format). diff_fields() compares raw
           stored values, so a roundtrip from TW compact -> YYYY-MM-DD -> YYYY-MM-DD
           is stable after the first sync (the stored value is already YYYY-MM-DD).

@decision DEC-SYNC-MAP-004
@title Internal tags (starting with _ and the literal "gitlab" tag) are never synced
@status accepted
@rationale Tags starting with _ are used as sentinels (e.g. _gl_sync) and must
           not appear as GitLab labels. The "gitlab" tag itself is the opt-in marker
           that identifies synced tasks -- exporting it as a label would be redundant
           and polluting. All other user-visible tags are synced, with optional
           prefix applied/stripped via config.mapping.tag_prefix.

@decision DEC-SYNC-MAP-005
@title diff_fields() compares only the fields that have a GitLab counterpart
@status accepted
@rationale The on-modify hook receives the full Taskwarrior task dict, including
           fields like uuid, urgency, modified, entry, id, etc. Diffing all fields
           would produce false positives (urgency changes constantly, modified is
           updated every hook run). Only the fields in MAPPED_FIELDS are compared:
           description, status, priority, tags, due.
"""

from __future__ import annotations

import re
from typing import Any

# Fields compared by diff_fields(). Order is arbitrary but kept stable for predictable output.
MAPPED_FIELDS = ("description", "status", "priority", "tags", "due")

# Tags that must never be synced to GitLab labels.
_EXCLUDED_TAGS = frozenset({"gitlab"})


def _is_internal_tag(tag: str) -> bool:
    """Return True if a tag is internal and should not be synced to GitLab."""
    return tag.startswith("_") or tag in _EXCLUDED_TAGS


def _parse_tw_due(due: str | None) -> str | None:
    """
    Convert a Taskwarrior due timestamp to a YYYY-MM-DD string for GitLab.

    Taskwarrior stores due as compact ISO 8601: ``20260318T120000Z``.
    GitLab expects ``YYYY-MM-DD``.  If the value is already in YYYY-MM-DD form
    (e.g. after a previous inbound sync) it is returned unchanged.
    """
    if due is None:
        return None
    due = due.strip()
    if not due:
        return None
    # Already YYYY-MM-DD
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        return due
    # Compact ISO 8601: YYYYMMDDTHHMMSSz or YYYYMMDD
    m = re.match(r"(\d{4})(\d{2})(\d{2})", due)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return None


class FieldMapper:
    """
    Convert Taskwarrior task dicts to/from GitLab issue dicts, and diff task dicts.

    The mapper is stateless beyond the config it receives at construction time.
    All methods are pure (no I/O, no side effects).

    Config interface (duck-typed; any object with a .mapping attribute works):
        config.mapping.priority_high   -- GitLab label for TW priority H
        config.mapping.priority_medium -- GitLab label for TW priority M
        config.mapping.priority_low    -- GitLab label for TW priority L
        config.mapping.tag_prefix      -- prefix prepended/stripped from TW tags
    """

    def __init__(self, config: Any) -> None:
        m = config.mapping
        self._priority_map: dict[str, str] = {
            "H": m.priority_high,
            "M": m.priority_medium,
            "L": m.priority_low,
        }
        # Reverse map: GitLab label -> TW priority letter
        self._priority_reverse: dict[str, str] = {v: k for k, v in self._priority_map.items()}
        self._tag_prefix: str = m.tag_prefix or ""

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def task_to_gitlab(self, task: dict) -> dict:
        """
        Convert a Taskwarrior task dict to a GitLab issue field dict.

        Returns a dict suitable for passing to GitLabClient.create_issue() or
        update_issue().  Only mapped fields are included; unmapped fields are
        silently dropped.

        Field mapping:
            description -> title
            status      -> state   ("completed"/"deleted" -> "closed"; else "opened")
            priority    -> labels  (via config mapping; absent if no priority set)
            tags        -> labels  (with tag_prefix applied; internal tags excluded)
            due         -> due_date (YYYY-MM-DD; None if not set)
        """
        result: dict = {}

        # description -> title
        result["title"] = task.get("description") or ""

        # status -> state
        status = task.get("status")
        if status in ("completed", "deleted"):
            result["state"] = "closed"
        else:
            result["state"] = "opened"

        # priority + tags -> labels (combined list)
        labels: list[str] = []

        priority = task.get("priority")
        if priority and priority in self._priority_map:
            labels.append(self._priority_map[priority])

        raw_tags = task.get("tags") or []
        for tag in raw_tags:
            if tag is None:
                continue
            if _is_internal_tag(tag):
                continue
            if self._tag_prefix:
                labels.append(f"{self._tag_prefix}{tag}")
            else:
                labels.append(tag)

        result["labels"] = labels

        # due -> due_date
        due_raw = task.get("due")
        result["due_date"] = _parse_tw_due(due_raw)

        return result

    def gitlab_to_task(self, issue: dict) -> dict:
        """
        Convert a GitLab issue dict to a Taskwarrior task field dict.

        Returns a dict suitable for updating a Taskwarrior task.

        Field mapping:
            title    -> description
            state    -> status   ("closed" -> "completed"; else "pending")
            labels   -> priority (if a priority label matches config; else None)
                     -> tags     (non-priority labels; prefix stripped; only
                                  prefixed labels imported when tag_prefix is set)
            due_date -> due      (YYYY-MM-DD string; None if not set)
        """
        result: dict = {}

        # title -> description
        result["description"] = issue.get("title") or ""

        # state -> status
        result["status"] = "completed" if issue.get("state") == "closed" else "pending"

        # labels -> priority + tags
        labels = issue.get("labels") or []
        priority: str | None = None
        tags: list[str] = []

        priority_labels = set(self._priority_map.values())

        for label in labels:
            if label in self._priority_reverse:
                # It's a priority label -- extract priority, don't add to tags
                priority = self._priority_reverse[label]
            elif label in priority_labels:
                # Matches a priority label (already handled above, but belt-and-suspenders)
                pass
            else:
                # Regular tag label
                if self._tag_prefix:
                    if label.startswith(self._tag_prefix):
                        tags.append(label[len(self._tag_prefix):])
                    # Labels without the prefix are ignored when a prefix is configured
                else:
                    tags.append(label)

        result["priority"] = priority
        result["tags"] = tags

        # due_date -> due
        result["due"] = issue.get("due_date") or None

        return result

    def diff_fields(self, old: dict, new: dict) -> list[tuple[str, Any, Any]]:
        """
        Compare two Taskwarrior task dicts and return a list of changed mapped fields.

        Only fields in MAPPED_FIELDS are compared. Unmapped fields (uuid, urgency,
        modified, etc.) are intentionally ignored to avoid false positives.

        Tags are compared as sets (order-insensitive). All other fields use equality.

        Returns:
            List of (field_name, old_value, new_value) for each changed field.
            Returns an empty list if there are no mapped field differences.
        """
        changes: list[tuple[str, Any, Any]] = []

        for field_name in MAPPED_FIELDS:
            old_val = old.get(field_name)
            new_val = new.get(field_name)

            if field_name == "tags":
                old_set = set(old_val) if old_val else set()
                new_set = set(new_val) if new_val else set()
                if old_set != new_set:
                    changes.append((field_name, list(old_val or []), list(new_val or [])))
            else:
                if old_val != new_val:
                    changes.append((field_name, old_val, new_val))

        return changes
