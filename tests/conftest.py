"""
Shared pytest fixtures for tw-gitlab-sync tests.

Provides sample config dictionaries and temporary config file fixtures
used across multiple test modules.

@decision DEC-SYNC-003
@title Shared test fixtures for config and file paths
@status accepted
@rationale Centralizing fixtures in conftest.py ensures consistent test
  data across all test modules and avoids duplication. Uses pytest's
  tmp_path fixture for automatic cleanup of temporary config files.
"""
import os
import pytest
import tempfile
from pathlib import Path


# ---------------------------------------------------------------------------
# Sample config data
# ---------------------------------------------------------------------------

SAMPLE_CONFIG_DICT = {
    "gitlab": {
        "host": "https://gitlab.example.com",
        "token": "glpat-test-token-12345",
        "default_project": "myteam/myapp",
    },
    "sync": {
        "interval_seconds": 120,
        "conflict_resolution": "last-write-wins",
        "state_dir": "/tmp/tw-gitlab-sync-test",
    },
    "mapping": {
        "priority_high": "priority::high",
        "priority_medium": "priority::medium",
        "priority_low": "priority::low",
        "tag_prefix": "tw:",
    },
    "projects": {
        "myproject": "myteam/myapp",
        "otherproject": "myteam/otherapp",
    },
}

MINIMAL_CONFIG_DICT = {
    "gitlab": {
        "token": "glpat-minimum-required-token",
    },
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_config_dict():
    """Return a complete, valid config dictionary with all sections populated."""
    return {
        "gitlab": {
            "host": "https://gitlab.example.com",
            "token": "glpat-test-token-12345",
            "default_project": "myteam/myapp",
        },
        "sync": {
            "interval_seconds": 120,
            "conflict_resolution": "last-write-wins",
            "state_dir": "/tmp/tw-gitlab-sync-test",
        },
        "mapping": {
            "priority_high": "priority::high",
            "priority_medium": "priority::medium",
            "priority_low": "priority::low",
            "tag_prefix": "tw:",
        },
        "projects": {
            "myproject": "myteam/myapp",
            "otherproject": "myteam/otherapp",
        },
    }


@pytest.fixture
def minimal_config_dict():
    """Return the bare-minimum valid config (only required fields)."""
    return {
        "gitlab": {
            "token": "glpat-minimum-required-token",
        },
    }


@pytest.fixture
def tmp_config_file(tmp_path, sample_config_dict):
    """
    Write a complete config TOML to a temporary file and return its Path.

    The file is cleaned up automatically by pytest's tmp_path fixture.
    """
    import tomli_w  # only used in tests; installed as a test dependency

    config_path = tmp_path / "config.toml"
    with open(config_path, "wb") as f:
        tomli_w.dump(sample_config_dict, f)
    return config_path


@pytest.fixture
def minimal_config_file(tmp_path, minimal_config_dict):
    """
    Write a minimal (only required fields) config TOML to a temporary file.
    """
    import tomli_w

    config_path = tmp_path / "config.toml"
    with open(config_path, "wb") as f:
        tomli_w.dump(minimal_config_dict, f)
    return config_path


@pytest.fixture
def config_dir(tmp_path):
    """Return a temporary directory that mimics ~/.config/tw-gitlab-sync/."""
    d = tmp_path / "tw-gitlab-sync"
    d.mkdir()
    return d
