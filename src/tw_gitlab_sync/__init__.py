"""
tw-gitlab-sync: Bidirectional sync between Taskwarrior and GitLab Issues.

The user stays in Taskwarrior; teammates stay in GitLab. The +gitlab tag
is the opt-in boundary -- any task tagged +gitlab is a synced task.

Outbound changes flow through Taskwarrior hooks in real time.
Inbound changes arrive via a polling daemon.
"""

__version__ = "0.1.0"
__all__ = ["__version__"]
