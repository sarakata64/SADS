# Verifying a change

- SADS runs the project's declared gates itself on the exact commit. Only their results count as evidence; an agent's own claim of "tests pass" does not.
- Before finishing, run the relevant tests yourself when the tools allow it, and report what you ran and what it printed.
- A missing tool is reported as `skipped`, never as passed. Say so instead of working around it.
- Add or update tests with each behaviour change. Prefer a test that fails without the change.
- When a gate fails, read its log first. The failure output is in the next attempt's prompt.
