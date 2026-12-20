---
name: code-audit
description: Systematic review checklist for correctness, security and maintainability.
---

# code-audit

1. Understand intent: read the task, the diff, and the code it touches.
2. Correctness: boundary values, empty and null inputs, error paths, concurrency, resource cleanup.
3. Security: untrusted input reaching queries, shells, file paths, templates or deserialisers; secrets in code or logs; missing authorisation checks.
4. Tests: does a test fail without the change? Are failure paths covered?
5. Maintainability: naming, duplication, dead code, consistency with the codebase.
Report findings with file:line, severity (blocking/advisory), evidence and a concrete fix.
