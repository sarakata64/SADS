---
name: media-provenance
description: How to hash, sign, timestamp and verify media for proof of origin and integrity.
---

# media-provenance

Applies when the task touches hashing, signing, timestamping, certificates or C2PA manifests for files. Otherwise ignore this skill.

- Never implement a cryptographic primitive or protocol yourself. Use recognised, maintained libraries: for example `cryptography` in Python, the platform's crypto APIs on mobile, the official C2PA SDK (`c2pa-python`, `c2pa-rs`) for manifests.
- Keep the original file byte for byte. Hash exactly those bytes (SHA-256, streamed for large files); any derived copy (thumbnail, compressed version) is a separate file with its own hash and a reference to the original.
- What gets signed must be canonical: a fixed serialisation (for example RFC 8785 JSON canonicalisation) that includes the file hash, the algorithm names, the signing key's identifier and the time. Verification rebuilds the same bytes.
- Signatures follow the post-quantum-crypto skill: a hybrid signature (Ed25519 together with ML-DSA) over the same canonical bytes, valid only when both verify. Where a standard only accepts classical algorithms (C2PA manifests, RFC 3161 tokens), use what it requires and keep the hybrid signature in your own proof.
- Private signing keys never appear in the repository, logs, error messages or tests; load them from the secret store or key service. Every signature carries a key identifier so keys can be rotated and old proofs still verified.
- RFC 3161 timestamps come from a timestamping authority; check that the returned token's message imprint matches the hash you sent and that the token verifies before storing it.
- Compare hashes and signatures with constant-time functions.
- Tests generate throwaway keys at test time and cover the failures, not only success: one changed byte in the file, a changed field in the signed data, a wrong key, either half of a hybrid signature broken, an expired or mismatched timestamp must all fail verification.
- Record the algorithm and format versions in every proof, so a proof made today can still be checked after the format evolves.
- Describe what a proof shows (integrity and origin from a given key at a given time), never more: do not claim legal validity in code, messages or documentation unless the task provides that wording.
