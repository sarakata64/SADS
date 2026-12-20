# Git workflow under SADS

- Each task works on its own branch in its own worktree. Commit only what the task needs; do not reformat unrelated files.
- Do not push, tag, rewrite history, delete branches or change remotes: SADS does these itself after human approval.
- When SADS reports merge conflicts, resolve each file by keeping the intent of both sides. Remove every conflict marker, then make the result build and pass its tests.
- A task that changes code must leave a commit. A summary that claims work without a change is treated as a failure.
- `.git`, `.sads` and `.claude` are managed by SADS. Agents never edit them.
