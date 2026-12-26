---
name: post-quantum-crypto
description: How to prefer post-quantum cryptography, with hybrid schemes during the transition.
---

# post-quantum-crypto

Applies whenever the task chooses, implements or configures cryptography: signatures, key exchange, encryption, TLS, tokens or key storage. Otherwise ignore this skill.

- Prefer the NIST post-quantum standards: ML-KEM (FIPS 203) for key establishment, ML-DSA (FIPS 204) for signatures, SLH-DSA (FIPS 205) where a conservative hash-based signature is wanted (long-lived root keys, rarely used keys).
- Hybrid during the transition, so security holds as long as either algorithm is unbroken. Signatures: sign with a classical and a post-quantum algorithm (for example Ed25519 and ML-DSA-65) and accept only if both verify. Key exchange: hybrid groups such as X25519MLKEM768 in TLS 1.3.
- Symmetric encryption and hashes: AES-256-GCM or ChaCha20-Poly1305 with 256-bit keys; SHA-256 at least, SHA-384, SHA-512 or SHA-3 for long-lived proofs. No AES-128 or weaker for new data.
- Only recognised, maintained implementations: OpenSSL 3.5 or later, liboqs (Open Quantum Safe) and its bindings, or the platform's own APIs where they provide these algorithms. Never implement an algorithm yourself. Check that the library version in use implements the final FIPS parameter sets, not the pre-standard Kyber or Dilithium drafts.
- Crypto agility: every stored signature, ciphertext and key records its algorithm and parameter set; the algorithm choice lives in configuration and behind one interface, so algorithms can be added or retired and old data re-signed or re-encrypted.
- Where a standard or a third party accepts only classical algorithms (a C2PA signing certificate, an RFC 3161 timestamping authority, WebAuthn passkeys, a payment provider), use what it requires, add the post-quantum layer in your own data (for example an extra ML-DSA signature over the same canonical payload), and state the limit in your summary. Never call a component post-quantum when it is not.
- "Harvest now, decrypt later": data that must stay confidential for years (stored media, backups, keys sent over the network) is the first candidate for hybrid ML-KEM protection.
- Post-quantum keys and signatures are much larger than classical ones: size database columns, headers, tokens and QR codes for them (a QR code carries a link to the proof, not the signature).
- Tests cover each half of a hybrid scheme: a valid classical signature with a broken post-quantum one, and the reverse, must both be rejected.
