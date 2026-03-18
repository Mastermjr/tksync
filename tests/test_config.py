"""
Tests for src/tw_gitlab_sync/config.py.

Covers: valid config loading, missing file error, missing required fields,
default values applied correctly, config with all optional sections,
and custom config path support.

@decision DEC-SYNC-003
@title Config test suite validates REQ-P0-001
@status accepted
@rationale Tests use temporary files (pytest tmp_path) instead of touching
  ~/.config/tw-gitlab-sync/config.toml so the test suite is hermetic and
  safe to run on developer machines with real configs in place.
"""
import os
import pytest
from pathlib import Path


# ---------------------------------------------------------------------------
# Helper: write a raw TOML string to a file
# ---------------------------------------------------------------------------

def write_toml(path: Path, content: str) -> Path:
    """Write raw TOML text to *path* and return the path."""
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Valid config loading
# ---------------------------------------------------------------------------

class TestValidConfigLoading:
    def test_load_full_config(self, tmp_config_file):
        """A complete config file loads without error and all fields are accessible."""
        from tw_gitlab_sync.config import load_config

        cfg = load_config(tmp_config_file)

        assert cfg.gitlab.host == "https://gitlab.example.com"
        assert cfg.gitlab.token == "glpat-test-token-12345"
        assert cfg.gitlab.default_project == "myteam/myapp"

        assert cfg.sync.interval_seconds == 120
        assert cfg.sync.conflict_resolution == "last-write-wins"
        assert cfg.sync.state_dir == "/tmp/tw-gitlab-sync-test"

        assert cfg.mapping.priority_high == "priority::high"
        assert cfg.mapping.priority_medium == "priority::medium"
        assert cfg.mapping.priority_low == "priority::low"
        assert cfg.mapping.tag_prefix == "tw:"

        assert cfg.projects["myproject"] == "myteam/myapp"
        assert cfg.projects["otherproject"] == "myteam/otherapp"

    def test_load_minimal_config(self, minimal_config_file):
        """A config with only required fields loads and has correct defaults."""
        from tw_gitlab_sync.config import load_config

        cfg = load_config(minimal_config_file)

        # Required field
        assert cfg.gitlab.token == "glpat-minimum-required-token"

        # Defaults for everything else
        assert cfg.gitlab.host == "https://gitlab.com"
        assert cfg.gitlab.default_project == ""

        assert cfg.sync.interval_seconds == 300
        assert cfg.sync.conflict_resolution == "last-write-wins"

        assert cfg.mapping.priority_high == "priority::high"
        assert cfg.mapping.priority_medium == "priority::medium"
        assert cfg.mapping.priority_low == "priority::low"
        assert cfg.mapping.tag_prefix == ""

        assert cfg.projects == {}


# ---------------------------------------------------------------------------
# Missing file
# ---------------------------------------------------------------------------

class TestMissingFile:
    def test_missing_config_file_raises_clear_error(self, tmp_path):
        """Loading a non-existent file raises an error that names the path."""
        from tw_gitlab_sync.config import ConfigError, load_config

        missing = tmp_path / "no-such-file.toml"

        with pytest.raises(ConfigError) as exc_info:
            load_config(missing)

        # The error message should name the missing file so the user knows what to create
        assert str(missing) in str(exc_info.value)

    def test_missing_file_error_type(self, tmp_path):
        """ConfigError is raised (not FileNotFoundError or generic Exception)."""
        from tw_gitlab_sync.config import ConfigError, load_config

        missing = tmp_path / "no-such-file.toml"

        with pytest.raises(ConfigError):
            load_config(missing)


# ---------------------------------------------------------------------------
# Missing required fields
# ---------------------------------------------------------------------------

class TestMissingRequiredFields:
    def test_missing_token_raises_error(self, tmp_path):
        """A config without gitlab.token raises ConfigError naming the field."""
        from tw_gitlab_sync.config import ConfigError, load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\nhost = "https://gitlab.com"\n',
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "token" in str(exc_info.value).lower()

    def test_empty_token_raises_error(self, tmp_path):
        """gitlab.token = '' (empty string) is treated as missing."""
        from tw_gitlab_sync.config import ConfigError, load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = ""\n',
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "token" in str(exc_info.value).lower()

    def test_whitespace_token_raises_error(self, tmp_path):
        """A token that is only whitespace is treated as missing."""
        from tw_gitlab_sync.config import ConfigError, load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "   "\n',
        )

        with pytest.raises(ConfigError) as exc_info:
            load_config(config_path)

        assert "token" in str(exc_info.value).lower()

    def test_missing_gitlab_section_raises_error(self, tmp_path):
        """A config with no [gitlab] section at all raises ConfigError."""
        from tw_gitlab_sync.config import ConfigError, load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[sync]\ninterval_seconds = 60\n',
        )

        with pytest.raises(ConfigError):
            load_config(config_path)


# ---------------------------------------------------------------------------
# Default values
# ---------------------------------------------------------------------------

class TestDefaultValues:
    def test_gitlab_host_default(self, tmp_path):
        """gitlab.host defaults to 'https://gitlab.com' when not specified."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.gitlab.host == "https://gitlab.com"

    def test_gitlab_default_project_default(self, tmp_path):
        """gitlab.default_project defaults to '' when not specified."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.gitlab.default_project == ""

    def test_sync_interval_default(self, tmp_path):
        """sync.interval_seconds defaults to 300."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.sync.interval_seconds == 300

    def test_sync_conflict_resolution_default(self, tmp_path):
        """sync.conflict_resolution defaults to 'last-write-wins'."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.sync.conflict_resolution == "last-write-wins"

    def test_sync_state_dir_default(self, tmp_path):
        """sync.state_dir defaults to ~/.config/tw-gitlab-sync/."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        expected = str(Path.home() / ".config" / "tw-gitlab-sync")
        assert cfg.sync.state_dir == expected

    def test_mapping_priority_defaults(self, tmp_path):
        """Priority label defaults match CLAUDE.md spec."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.mapping.priority_high == "priority::high"
        assert cfg.mapping.priority_medium == "priority::medium"
        assert cfg.mapping.priority_low == "priority::low"

    def test_mapping_tag_prefix_default(self, tmp_path):
        """mapping.tag_prefix defaults to '' (no prefix)."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.mapping.tag_prefix == ""

    def test_projects_section_default(self, tmp_path):
        """projects section defaults to an empty dict when omitted."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n',
        )
        cfg = load_config(config_path)
        assert cfg.projects == {}


# ---------------------------------------------------------------------------
# All optional sections present
# ---------------------------------------------------------------------------

class TestAllOptionalSections:
    def test_all_sections_loaded(self, tmp_config_file):
        """When all optional sections are present, values override defaults."""
        from tw_gitlab_sync.config import load_config

        cfg = load_config(tmp_config_file)

        # Sync section overrides
        assert cfg.sync.interval_seconds == 120  # not 300
        assert cfg.sync.state_dir == "/tmp/tw-gitlab-sync-test"

        # Mapping section overrides
        assert cfg.mapping.tag_prefix == "tw:"  # not ""

        # Projects section present
        assert len(cfg.projects) == 2

    def test_partial_sync_section(self, tmp_path):
        """Only some sync fields present -- missing ones still get defaults."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n\n[sync]\ninterval_seconds = 60\n',
        )
        cfg = load_config(config_path)

        assert cfg.sync.interval_seconds == 60
        assert cfg.sync.conflict_resolution == "last-write-wins"  # default

    def test_partial_mapping_section(self, tmp_path):
        """Only some mapping fields present -- missing ones still get defaults."""
        from tw_gitlab_sync.config import load_config

        config_path = write_toml(
            tmp_path / "config.toml",
            '[gitlab]\ntoken = "mytoken"\n\n[mapping]\ntag_prefix = "gl:"\n',
        )
        cfg = load_config(config_path)

        assert cfg.mapping.tag_prefix == "gl:"
        assert cfg.mapping.priority_high == "priority::high"  # default


# ---------------------------------------------------------------------------
# Custom config path
# ---------------------------------------------------------------------------

class TestCustomConfigPath:
    def test_custom_path_string(self, tmp_config_file):
        """load_config accepts a string path in addition to a Path object."""
        from tw_gitlab_sync.config import load_config

        cfg = load_config(str(tmp_config_file))
        assert cfg.gitlab.token == "glpat-test-token-12345"

    def test_custom_path_pathlib(self, tmp_config_file):
        """load_config accepts a pathlib.Path object."""
        from tw_gitlab_sync.config import load_config

        cfg = load_config(tmp_config_file)
        assert cfg.gitlab.token == "glpat-test-token-12345"

    def test_nondefault_location(self, tmp_path):
        """Config file can live anywhere -- not just the default XDG location."""
        from tw_gitlab_sync.config import load_config

        deep_dir = tmp_path / "nested" / "dir"
        deep_dir.mkdir(parents=True)
        config_path = write_toml(
            deep_dir / "myconfig.toml",
            '[gitlab]\ntoken = "token-in-custom-location"\n',
        )

        cfg = load_config(config_path)
        assert cfg.gitlab.token == "token-in-custom-location"


# ---------------------------------------------------------------------------
# TOML parse errors
# ---------------------------------------------------------------------------

class TestTomlParseErrors:
    def test_invalid_toml_raises_config_error(self, tmp_path):
        """A file with invalid TOML syntax raises ConfigError."""
        from tw_gitlab_sync.config import ConfigError, load_config

        config_path = tmp_path / "config.toml"
        config_path.write_text("this is not [ valid toml !!!", encoding="utf-8")

        with pytest.raises(ConfigError):
            load_config(config_path)
