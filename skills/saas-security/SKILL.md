---
name: saas-security
description: How to secure accounts, organisations, sessions and API access in a multi-tenant web service.
---

# saas-security

Applies when the task touches authentication, authorisation, accounts, organisations, sessions, API keys or abuse protection. Otherwise ignore this skill.

- Use maintained libraries and standards, never home-made schemes: passkeys through a WebAuthn library, TOTP for MFA (RFC 6238) with recovery codes, passwords hashed with Argon2id.
- Sessions: `Secure`, `HttpOnly`, `SameSite` cookies or short-lived tokens with rotation; revoke sessions on logout, password change and MFA change; CSRF protection whenever cookies authenticate. Prefer random opaque tokens checked on the server to self-contained signed tokens.
- Authorisation on the server for every request, deny by default; roles and permissions per organisation.
- Tenant isolation: every query is filtered by organisation, ideally enforced in one place (a repository layer or database row-level security). Test that a member of one organisation cannot read, change or guess the identifiers of another organisation's data.
- Rate limits and progressive delays on sign-in, sign-up, password reset, MFA, public verification and the API; identical answers for known and unknown accounts.
- Replay protection: nonces and one-time tokens that expire, timestamps checked within a short window, idempotency keys on operations that create things.
- API keys are shown once, stored hashed, carry a visible prefix, have scopes, and can expire and be revoked.
- Sensitive actions (admin actions, permission changes, key creation, access to private media) go to an append-only audit log: who, what, when, from where, without secrets.
- Use OWASP ASVS as the checklist: input validation, output encoding, security headers, upload validation.
- Write negative tests for every permission, not only the allowed path.
