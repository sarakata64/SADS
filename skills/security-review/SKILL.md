---
name: security-review
description: Security review checklist (OWASP-oriented).
---

# security-review

- Injection: SQL, shell, template, LDAP, path traversal; check every sink for untrusted input.
- AuthN/AuthZ: every endpoint and action checks the caller's rights; no trust in client-side checks.
- Secrets: none in code, config, logs, error messages or test fixtures.
- Data: validation at boundaries, safe deserialisation, output encoding, TLS, no weakened certificate checks.
- Dependencies: known vulnerabilities (pip-audit, npm audit), unpinned or abandoned packages.
Rate each finding (critical/high/medium/low) with evidence and remediation.
