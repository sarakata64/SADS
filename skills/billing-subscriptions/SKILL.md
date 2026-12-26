---
name: billing-subscriptions
description: How to build plans, quotas, subscriptions and invoices on top of a payment provider.
---

# billing-subscriptions

Applies when the task touches plans, prices, quotas, subscriptions, payments or invoices. Otherwise ignore this skill.

- Plans, prices, quotas and limits are data that an administrator can change, never constants in code. Price changes are versioned; existing subscribers keep their version until a human decides to migrate them.
- Payments go through a payment provider's official SDK. Never handle or store card numbers; store only the provider's identifiers.
- The provider's webhooks are the truth about payment status: verify their signature, process each event once, and cope with events arriving out of order.
- Quotas are enforced on the server with atomic counters; a clear error when a quota is reached; usage visible to the customer.
- Amounts are integers in the currency's smallest unit, stored with the currency; VAT is handled by the provider or by explicit, tested rules. An issued invoice is never modified, and invoice numbers are sequential.
- Use only the provider's test mode. Creating live products, prices or charges, or any other external spending, is a human-approved step: never do it yourself.
- Tests cover upgrade, downgrade, cancellation, failed payment, grace period, quota reached and a replayed webhook.
