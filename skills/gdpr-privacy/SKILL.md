---
name: gdpr-privacy
description: "How to handle personal data under the GDPR: minimisation, consent, rights, retention and location data."
---

# gdpr-privacy

Applies when the task touches personal data: accounts, media showing people or places, location, consent, retention, logs, analytics, data export or deletion. Otherwise ignore this skill.

- Collect only what the feature needs. Record the purpose and legal basis of each category of data in the project's compliance documentation.
- Location and other revealing metadata (GPS, device identifiers) are optional and hidden by default on public pages and share links. Remove them from public derivatives while keeping the original private and intact.
- Consent is explicit, granular, recorded with its date and the version of the text, and as easy to withdraw as to give. No pre-ticked boxes; no non-essential cookies or trackers before consent.
- Data subject rights are product features: access and export in a machine-readable format (JSON), correction, deletion (including derived data, and a documented policy for backups), each with an identity check and an audit entry.
- Retention periods are configurable per data type and enforced by a scheduled job; deletion is tested.
- Logs, metrics and analytics hold no personal data beyond what is needed; pseudonymise where possible.
- List the processors (hosting, storage, email, payment, AI services) and flag any transfer outside the EU for a human decision.
- High-risk processing (face analysis, location, large-scale monitoring) needs a data protection impact assessment: write or update the risk analysis and list the open legal questions instead of deciding them.
- Never claim the product is "GDPR compliant"; report what was implemented and what remains.
