---
name: testing
description: How to write and run tests that give real evidence.
---

# testing

- Find the project's test command in .sads/project.yaml (gates) or its manifests and use it.
- One behaviour per test, deterministic, no network or wall-clock dependence; use fixtures and fakes at the boundaries.
- Write the test first when fixing a bug: it must fail before the fix and pass after.
- Never delete, skip or loosen an existing test to make a change pass; if a test is wrong, explain why.
- Report the exact command run and its result.
