"""
Taskwarrior hook implementations for tw-gitlab-sync.

on_add.py  -- on-add hook: creates GitLab issues for +gitlab tasks
on_modify.py -- on-modify hook: pushes field changes to GitLab

These modules are called by thin shims installed in ~/.task/hooks/.
The shims import and call handle() from each module.

Hook contract (Taskwarrior):
  on-add:    1 line JSON on stdin → 1 line JSON on stdout (exit 0) or exit non-zero
  on-modify: 2 lines JSON on stdin (old, new) → 1 line JSON on stdout (exit 0)
"""
