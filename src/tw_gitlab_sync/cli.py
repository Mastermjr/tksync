"""
CLI entry point stub for tw-gitlab-sync.

Full implementation is in Wave 5-A (W5-A). This stub registers the
'tw-gitlab' console script entry point so the package installs cleanly
and other modules can be imported and tested without the CLI being
fully implemented.
"""
import click


@click.group()
def cli() -> None:
    """tw-gitlab-sync: bidirectional Taskwarrior <-> GitLab sync."""
