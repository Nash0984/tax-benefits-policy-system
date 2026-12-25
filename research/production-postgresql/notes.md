# Research Notes: Production PostgreSQL Replacement

**Status:** complete
**Depth:** Quick

## Plan

- **Question:** Which production PostgreSQL target best balances low cost and easy access for this Railway-hosted app?
- **Scope:** Compare Railway PostgreSQL, Supabase, AWS RDS, and Google Cloud SQL using current official pricing and operations documentation. Exclude signup, migration, and production changes.
- **Audience:** The product owner; explain operational trade-offs in plain language.
- **Deliverable:** A concise sourced comparison and recommendation; no provider or database changes.

## Focus Areas

| # | Area | Status | Sources |
|---|---|---|---|
| 1 | Current cost and usage limits | done | 4 |
| 2 | Access, operations, backups, and recovery | done | 5 |
| 3 | Railway fit and migration implications | done | 4 |

## Coverage Checklist

- [x] What does each realistic target cost at its lowest production-suitable tier?
- [x] What usage limits or quota behavior could interrupt service?
- [x] Who handles backups, restore, patching, and availability?
- [x] How easy is it to connect from Railway and manage access?
- [x] Does replacing Neon reduce operational complexity or add another service?
- [x] What migration and cutover risks remain before choosing a provider?

## Findings Log

### Cost and usage limits

- Railway's Pro plan is $20 per workspace per month and includes $20 in usage credits across services. Hobby is $5 including $5 credits, but Railway describes Hobby as a side-project plan and says managed databases start on Hobby. Actual cost depends on the app and database's combined resource use. [@railway-pricing]
- Railway's hard usage ceiling takes workspace workloads offline when reached. A cheaper plan is therefore not automatically more accessible during a billing-limit event. [@railway-pricing]
- Supabase Pro starts at $25/month for a database-only project and includes a Micro database, 8 GB disk, 250 GB egress, and daily backups retained for seven days. Free projects can pause after a week of low activity; Pro projects do not pause. [@supabase-cost] [@supabase-backups]
- AWS RDS and Cloud SQL add separate compute, storage, backup, and network charges; a fair all-in comparison needs a region, availability level, size, and recovery policy. [@aws-rds-pricing] [@cloudsql-pricing]

### Operations and recovery

- Railway documents scheduled volume snapshots and point-in-time recovery. Its backup guide says daily snapshots stay six days, weekly one month, monthly three months, and point-in-time recovery covers roughly four weeks. Portable `pg_dump` copies are still needed to survive project or volume deletion; a restore drill verifies the actual recovery path. [@railway-backups]
- Supabase Pro includes daily backups kept seven days. Point-in-time recovery is an add-on priced by retention, starting at about $100/month for seven days; restoring the project makes it inaccessible during the restore. [@supabase-backups]
- AWS RDS supports automated backups and point-in-time recovery within a configured retention window, but users select retention and backup storage beyond the allowance can cost extra. [@aws-rds-backups]
- Cloud SQL supports scheduled and on-demand backups, configurable retention, and automated backup integrity checks; restore depends on compatible database versions and existing object owners. [@cloudsql-backups]

### Railway fit and migration implications

- Railway provides private service networking for an app and database in the same environment, avoiding public egress for the app connection; its migration guide covers dump/restore and logical replication. [@railway-migration]
- Supabase is standard PostgreSQL, but its migration guidance calls out manual recreation of roles, grants, row-level security status, and sequence state. [@supabase-migration]
- Connecting Railway to AWS RDS privately requires extra network services in Railway's documented approach. Connecting an app outside Google Cloud SQL's VPC requires an intermediary or VPN/Interconnect path, which adds operations. [@railway-rds-bridge] [@cloudsql-external-network]
- The strongest current fit for the stated cost and access criteria is Railway PostgreSQL, with the warning that a hard spend ceiling can stop both app and database. Supabase Pro is the next candidate if non-pausing managed operation is worth the higher base price.

## Conflicts & Open Questions

- “Accessibility” is interpreted as straightforward app and administrator access, not a statutory or user-interface accessibility requirement.
- The lowest total bill cannot be proven without current Railway workspace usage and the owner's maximum acceptable monthly spend.
- The Neon project and direct production connection both returned HTTP 402 for exceeded account/project quota. Production schema state could not be queried; no production migration ran.

## Gaps

- No independent uptime or recovery benchmark was found; provider availability statements are not an independent service-quality comparison.
- No live workload cost model or migration rehearsal was run.
