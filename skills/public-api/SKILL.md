---
name: public-api
description: "How to design and evolve a public API: OpenAPI contract, versioning, quotas, idempotency and webhooks."
---

# public-api

Applies when the task designs or changes an API used by customers, partners or other applications. Otherwise ignore this skill.

- The OpenAPI document lives in the repository and is generated from, or checked against, the code; every operation has an example.
- Versioning in the path (`/v1`); no breaking change inside a version; deprecations announced with a date (`Deprecation` and `Sunset` headers).
- Authentication by API key or OAuth 2.0 client credentials, with scopes; quotas and rate limits per key, answered with 429 and `Retry-After`.
- An `Idempotency-Key` header on every request that creates something or costs money: store the first response and return it on retries.
- Errors as problem details (RFC 9457) with stable codes; cursor pagination; timestamps in ISO 8601 UTC.
- Large uploads are resumable (multipart) and checked with a checksum.
- Webhooks: signed with an HMAC over the timestamp and body (to stop replays), retried with backoff, each event with a unique id, a delivery log, and a way to resend. Document how receivers verify the signature.
- Typed clients are generated from the OpenAPI document, not written by hand.
- Contract tests validate responses against the schema and cover wrong credentials, missing scope, exceeded quota and idempotent replay.
