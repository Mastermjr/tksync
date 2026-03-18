"""
tw_gitlab_sync — Bidirectional sync between Taskwarrior and GitLab Issues.

The +gitlab tag is the opt-in boundary: any Taskwarrior task tagged +gitlab
is automatically synced to and from a GitLab issue.

Architecture:
- Outbound (TW -> GitLab): Taskwarrior on-add / on-modify hooks call the sync
  engine synchronously so changes reach GitLab in real time.
- Inbound (GitLab -> TW): A polling daemon polls GitLab for updates from
  teammates and applies them to the local Taskwarrior database.
"""

__version__ = "0.1.0"
