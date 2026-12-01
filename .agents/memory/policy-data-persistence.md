---
name: Policy-data persistence
description: Owner decisions about Neon storage scope and audit logging.
---

Use the Neon project `tax-benefits-policy-system` in `aws-us-east-1` for policy and program data only. Do not persist household or case records. Audit logging is disabled by default, but keep its existing code and schema because it may be useful for another purpose.

**Why:** The owner chose Neon for rules/program data, said not to store personally identifying information, and asked to turn off logging rather than remove a capability that may be useful later.

**How to apply:** Keep audit logging off unless the owner explicitly reauthorizes it; current audit payloads can include case and chat content. Use a least-privileged, password-manager-generated app credential stored as `POLICY_SYSTEM_DATABASE_URL` on Replit; standard `DATABASE_URL` remains supported elsewhere. Never put the connection string in source or chat.
