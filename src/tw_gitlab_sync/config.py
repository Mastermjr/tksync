"""
Configuration loading and validation for tw-gitlab-sync.

Loads TOML from a user-supplied path (or the default XDG location
~/.config/tw-gitlab-sync/config.toml). Returns a typed Config dataclass
tree with sensible defaults for every optional field.

@decision DEC-SYNC-003
@title Config uses dataclasses with explicit defaults; state_dir is configurable
@status accepted
@rationale Using dataclasses (not TypedDict or raw dicts) gives attribute
  access (cfg.gitlab.host), IDE auto-complete, and clear default values in
  one place. The state_dir field is kept on SyncConfig (not hardcoded) so
  tests and alternate deployments can redirect state.json and state.lock to
  a temp directory without patching globals. Addresses REQ-P0-001.

Usage
-----
    from tw_gitlab_sync.config import load_config, ConfigError

    try:
        cfg = load_config()          # default ~/.config/... path
    except ConfigError as e:
        sys.exit(str(e))

    # All sections are accessible as typed attributes:
    cfg.gitlab.host         -> str
    cfg.gitlab.token        -> str
    cfg.sync.interval_seconds -> int
    cfg.mapping.tag_prefix  -> str
    cfg.projects            -> dict[str, str]
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Union

# Python 3.11+ ships tomllib in the stdlib; older versions need the backport.
if sys.version_info >= (3, 11):
    import tomllib
else:
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ImportError as exc:
        raise ImportError(
            "tomli is required on Python < 3.11: pip install tomli"
        ) from exc


# ---------------------------------------------------------------------------
# Default config file location
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG_DIR = Path.home() / ".config" / "tw-gitlab-sync"
_DEFAULT_CONFIG_PATH = _DEFAULT_CONFIG_DIR / "config.toml"


# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------

class ConfigError(Exception):
    """
    Raised when the configuration file is missing, unparseable, or contains
    invalid values (e.g. empty gitlab.token).

    The message always names the specific file or field that caused the
    problem so the user knows exactly what to fix.
    """


# ---------------------------------------------------------------------------
# Config sections (dataclasses)
# ---------------------------------------------------------------------------

@dataclass
class GitLabConfig:
    """
    [gitlab] section.

    Fields
    ------
    host            Base URL of the GitLab instance.
    token           Personal access token with api scope. Required -- sync
                    cannot operate without a valid token.
    default_project Default GitLab project path (e.g. 'myteam/myapp') used
                    when a task has no matching entry in [projects].
    """
    token: str
    host: str = "https://gitlab.com"
    default_project: str = ""


@dataclass
class SyncConfig:
    """
    [sync] section.

    Fields
    ------
    interval_seconds    Polling interval for the inbound daemon (seconds).
    conflict_resolution Strategy when TW and GitLab both changed: currently
                        only 'last-write-wins' (timestamp-based) is supported.
    state_dir           Directory for state.json and state.lock. Configurable
                        so tests can redirect to a tmp dir without patching
                        globals. Default: ~/.config/tw-gitlab-sync/
    """
    interval_seconds: int = 300
    conflict_resolution: str = "last-write-wins"
    state_dir: str = field(
        default_factory=lambda: str(Path.home() / ".config" / "tw-gitlab-sync")
    )


@dataclass
class MappingConfig:
    """
    [mapping] section.

    Controls how Taskwarrior priority values map to GitLab labels and how
    GitLab labels are imported back as TW tags.

    Fields
    ------
    priority_high/medium/low    GitLab label name for each TW priority level.
    tag_prefix                  Prefix stripped when importing GitLab labels
                                as TW tags, and prepended when exporting TW
                                tags as GitLab labels. Empty string = no prefix
                                (all labels become tags, all tags become labels).
    """
    priority_high: str = "priority::high"
    priority_medium: str = "priority::medium"
    priority_low: str = "priority::low"
    tag_prefix: str = ""


@dataclass
class Config:
    """
    Root configuration object returned by load_config().

    Attributes
    ----------
    gitlab      GitLab connection settings (host, token, default_project).
    sync        Daemon / sync behaviour (interval, conflict strategy, state dir).
    mapping     Field-mapping rules (priority labels, tag prefix).
    projects    Dict mapping TW project names to GitLab project paths,
                e.g. {"myproject": "myteam/myapp"}.
    """
    gitlab: GitLabConfig
    sync: SyncConfig = field(default_factory=SyncConfig)
    mapping: MappingConfig = field(default_factory=MappingConfig)
    projects: Dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def load_config(path: Optional[Union[str, Path]] = None) -> Config:
    """
    Load, parse, and validate the TOML config file.

    Parameters
    ----------
    path    Path to config.toml. Accepts str or pathlib.Path.
            Defaults to ~/.config/tw-gitlab-sync/config.toml.

    Returns
    -------
    Config  Validated Config dataclass with all defaults applied.

    Raises
    ------
    ConfigError
        - If the file does not exist (message includes the path).
        - If the file cannot be parsed as TOML.
        - If gitlab.token is absent or empty/whitespace.
    """
    config_path = Path(path) if path is not None else _DEFAULT_CONFIG_PATH

    # ------------------------------------------------------------------
    # 1. Read and parse TOML
    # ------------------------------------------------------------------
    if not config_path.exists():
        raise ConfigError(
            f"Config file not found: {config_path}\n"
            f"Create it at that path (or run 'tw-gitlab setup' to be guided)."
        )

    try:
        with open(config_path, "rb") as fh:
            raw: dict = tomllib.load(fh)
    except Exception as exc:
        raise ConfigError(
            f"Failed to parse config file {config_path}: {exc}"
        ) from exc

    # ------------------------------------------------------------------
    # 2. Extract and validate [gitlab] section (required)
    # ------------------------------------------------------------------
    raw_gitlab = raw.get("gitlab")
    if not raw_gitlab:
        raise ConfigError(
            f"Config file {config_path} is missing the required [gitlab] section."
        )

    token = raw_gitlab.get("token", "")
    if not token or not str(token).strip():
        raise ConfigError(
            f"Config file {config_path}: gitlab.token is required and must not be empty.\n"
            f"Add your GitLab personal access token (api scope) to [gitlab] token = \"...\""
        )

    gitlab_cfg = GitLabConfig(
        token=str(token).strip(),
        host=str(raw_gitlab.get("host", "https://gitlab.com")),
        default_project=str(raw_gitlab.get("default_project", "")),
    )

    # ------------------------------------------------------------------
    # 3. Extract [sync] section (all optional)
    # ------------------------------------------------------------------
    raw_sync = raw.get("sync", {})
    default_state_dir = str(Path.home() / ".config" / "tw-gitlab-sync")
    sync_cfg = SyncConfig(
        interval_seconds=int(raw_sync.get("interval_seconds", 300)),
        conflict_resolution=str(
            raw_sync.get("conflict_resolution", "last-write-wins")
        ),
        state_dir=str(raw_sync.get("state_dir", default_state_dir)),
    )

    # ------------------------------------------------------------------
    # 4. Extract [mapping] section (all optional)
    # ------------------------------------------------------------------
    raw_mapping = raw.get("mapping", {})
    mapping_cfg = MappingConfig(
        priority_high=str(raw_mapping.get("priority_high", "priority::high")),
        priority_medium=str(raw_mapping.get("priority_medium", "priority::medium")),
        priority_low=str(raw_mapping.get("priority_low", "priority::low")),
        tag_prefix=str(raw_mapping.get("tag_prefix", "")),
    )

    # ------------------------------------------------------------------
    # 5. Extract [projects] section (optional, dict of str -> str)
    # ------------------------------------------------------------------
    raw_projects = raw.get("projects", {})
    projects: Dict[str, str] = {
        str(k): str(v) for k, v in raw_projects.items()
    }

    return Config(
        gitlab=gitlab_cfg,
        sync=sync_cfg,
        mapping=mapping_cfg,
        projects=projects,
    )
