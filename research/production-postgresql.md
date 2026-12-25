# Production PostgreSQL Replacement

**Research Date:** December 25, 2026
**Depth:** Quick
**Sources Consulted:** 13

## Executive Summary

**Recommendation: make Supabase Pro the leading database replacement candidate, but do not move production yet.** The owner wants lower cost, easy database access, and service continuity for users. Supabase Pro has a published $25/month starting price for a database-only project and does not pause; it offers a database dashboard and standard PostgreSQL access. That is a clearer continuity fit than relying on a free tier or a hard spend ceiling. It is not the lowest possible starting price, and its actual cost can rise with compute, storage, recovery, or usage.

Railway PostgreSQL remains the simpler, potentially lower-cost alternative because the app already runs there and can use private networking. But Railway's hard workspace spend limit can take services offline, so the database's failure could affect public users. Supabase Pro reduces dependence on that particular database quota, but the application itself still runs on Railway; this does not guarantee end-to-end uptime. Neither database choice makes the application's screens accessible to people with disabilities. AWS RDS and Google Cloud SQL add cross-provider networking and do not improve the fit for the stated priorities.

Neon remains the production database today. Its SQL service and the app's direct production connection both returned HTTP 402 for an exceeded quota, so production could not be inspected or changed. The approved migration ran only in development. A production data move needs a separate backup, compatibility check, rehearsal, and cutover approval.

## Background

The app runs on Railway and currently connects to external Neon PostgreSQL. The app uses ordinary PostgreSQL connections and the repository has an existing database-sync command, so a move does not require adopting a provider-specific database API. Railway's documentation supports placing the database beside the app and using private service networking; its migration guidance also covers dump-and-restore and logical replication.[1](https://docs.railway.com/guides/migrate-database-minimal-downtime)

The owner clarified that “accessibility” includes straightforward database access, service continuity for users, and accessibility of the public-facing application. Database-provider choice affects the first two only in part. It cannot ensure the app stays online because the app remains hosted on Railway, and it cannot make the user interface accessible to people with disabilities. Provider documentation is authoritative for its own prices and feature terms, but it is not independent evidence of actual availability or performance.

## Key Findings

### Cost and quota behavior

| Target | Published starting cost | What that price includes | Important cost or availability caveat |
|---|---|---|---|
| **Railway PostgreSQL** | Pro: $20/month per workspace, including $20 in usage credits across all workspace services. | Usage-based CPU, memory, volume, and network. The Pro plan is aimed at production teams. | The database shares credits with the app; usage above the credits costs more. A hard workspace usage limit takes services offline when reached.[2](https://railway.com/pricing) |
| **Supabase PostgreSQL** | Pro: $25/month for a database-only project before extra usage. | $10 of compute credits for Micro compute, 8 GB database storage, 250 GB egress, and seven days of daily backups. | Free projects can pause after a week of low activity; paid Pro projects do not pause. Extra compute, storage, and recovery features can raise the bill.[3](https://supabase.com/kb/faqs/platform/database-only-cost) [4](https://supabase.com/docs/guides/platform/backups) |
| **AWS RDS PostgreSQL** | No single comparable starting total in the published page. | Pay for the configured database instance and selected options. | Instance, storage, I/O, backup, and data transfer are separate cost components; backup retention and snapshot choices also affect the bill.[5](https://aws.amazon.com/rds/postgresql/pricing/) [6](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.html) |
| **Google Cloud SQL PostgreSQL** | No single comparable starting total in the published page. | Managed PostgreSQL with selectable editions, backup options, and availability modes. | Edition, compute, storage, networking, and backups all affect cost; a Railway app also needs a cross-provider network path.[7](https://cloud.google.com/sql/docs/postgres/pricing) [8](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/backups) [9](https://docs.cloud.google.com/sql/docs/postgres/availability) [10](https://docs.cloud.google.com/sql/docs/postgres/connect-to-instance-from-outside-vpc) |

Railway is the likely low-cost fit **only if** the shared app-and-database usage stays within the owner's acceptable budget. Its $20 plan credit is not a $20 database allowance. Railway also documents an email alert separate from its hard usage limit; using alerts before a carefully chosen limit can reduce surprise, but a hard cap still trades uptime for a spending ceiling.[2](https://railway.com/pricing)

Supabase Pro has a higher database-only starting price and a dedicated small compute size. The Free tier can pause; Pro does not. That makes Pro the better database choice when continuity is weighted with cost and access, but the published plan terms do not prove better measured uptime, and the Railway-hosted app remains a separate dependency.[3](https://supabase.com/kb/faqs/platform/database-only-cost) [4](https://supabase.com/docs/guides/platform/backups)

### Access, continuity, recovery, and operational burden

Railway's main advantage is that the app can reach its database over Railway's private network rather than through an internet-facing connection. Its database guide documents scheduled volume snapshots, point-in-time recovery, and portable PostgreSQL dumps. It recommends keeping a portable dump and testing a restore because in-platform volume backups do not survive deleting the project or volume.[1](https://docs.railway.com/guides/migrate-database-minimal-downtime) [11](https://docs.railway.com/guides/postgres-backups-restores)

Supabase provides a dashboard and standard PostgreSQL access. Pro includes daily backups kept for seven days; point-in-time recovery is an add-on, and restoration makes the project inaccessible while it runs. Supabase also requires manual recreation of some database roles, grants, row-level security settings, and sequence state during migration, so a connection-string change alone is insufficient.[3](https://supabase.com/kb/faqs/platform/database-only-cost) [4](https://supabase.com/docs/guides/platform/backups) [12](https://supabase.io/docs/guides/platform/migrating-to-supabase/postgres)

AWS RDS and Cloud SQL are mature managed PostgreSQL services, but they do not sit beside this Railway app. Railway's documented private AWS RDS approach adds an EC2 subnet router, Tailscale, and a Railway bridge service. Google documents an intermediary VM for external clients and recommends Cloud VPN or Interconnect for production connections that require high availability. Those extra components add configuration and ongoing responsibility, which conflicts with reducing cost and service sprawl.[13](https://docs.railway.app/tutorials/bridge-railway-to-rds-with-tailscale) [10](https://docs.cloud.google.com/sql/docs/postgres/connect-to-instance-from-outside-vpc)

Cloud SQL's higher-availability mode promotes a standby in another zone; its standalone mode needs manual recovery after a full-zone outage. Its backup retention and restore rules also need deliberate configuration, so the cheaper-looking configuration cannot be compared to a highly available target without matching those requirements.[9](https://docs.cloud.google.com/sql/docs/postgres/availability) [8](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/backups) [7](https://cloud.google.com/sql/docs/postgres/pricing)

### Migration and cutover risk

Railway documents both dump-and-restore and logical replication. A small database can use a planned maintenance window and a tested dump/restore; logical replication can reduce downtime but requires separate handling for schema changes and sequence values. The existing Neon data, roles, access grants, row-level security, and PostgreSQL extensions must be inventoried and validated before selecting either approach.[1](https://docs.railway.com/guides/migrate-database-minimal-downtime) [12](https://supabase.io/docs/guides/platform/migrating-to-supabase/postgres) [5](https://aws.amazon.com/rds/postgresql/pricing/)

The development database is not a safe substitute for production data. Since Neon currently rejects connections, the production catalog and its backup state could not be checked. Do not initialize a replacement from development or switch the live app until a production backup is obtained and a restore rehearsal passes.

## Analysis

Supabase Pro is the better database candidate after weighing all three meanings the owner gave for accessibility. Its paid plan does not pause, and it has a published database-only starting price and direct administrative dashboard. It also avoids keeping production data dependent on the Neon quota that is currently rejecting connections. It costs more than Railway's base plan and puts the database in a separate provider, so the app needs a secure cross-provider connection. Standard PostgreSQL keeps the application portable.

This does not establish that Supabase has better measured uptime. It also does not make the full application continuously available: the app still runs on Railway and can be affected by Railway outages or spending limits. For public-user accessibility in the disability-access sense, the application interface needs separate evaluation and changes; changing the database provider cannot address that.

Railway remains the alternative if minimizing incremental cost and keeping the app/database on one provider outweigh the hard-cap risk. The exact cheaper option cannot be proven without current Railway workspace usage and the owner's acceptable monthly budget. RDS and Cloud SQL may make sense under an organization that already operates those cloud networks, but that is not the setup evidenced here. Their extra bridge services make them weaker fits for this app's current host.

## Limitations

No exact monthly total can be calculated because the current Railway workspace usage, monthly budget, required database size, connection load, and recovery objectives were not supplied. Neon could not be queried after it returned HTTP 402, so its current data size, schema state, and backup status remain unverified. No production migration or restore drill was run. Provider pages are the strongest sources for their own price and feature terms, but this review did not measure real-world uptime or compare incident rates.

## Recommendations

1. **Use Supabase Pro as the leading database replacement candidate**, subject to confirming that its $25/month starting price and possible usage add-ons fit the budget.
2. **Keep Neon as the source of production data until a safe copy exists.** Restore Neon access or retrieve a verified production backup before any move; the development database is not the production source.
3. **Rehearse the migration before cutover.** Confirm required PostgreSQL extensions, roles, grants, row-level security, sequences, and data counts; restore into a separate Supabase project and run the application checks there.
4. **Set up recovery before go-live.** Keep a verified portable backup outside the database provider and run a restore drill. Supabase Pro's included daily backups last seven days; point-in-time recovery costs extra.
5. **Treat end-to-end uptime and interface accessibility as separate work.** Review Railway app hosting/spend limits for service continuity, and assess the public-facing interface against accessibility standards; a database move alone does neither.

**Research completeness:** 8/10. Current provider pricing and operational documentation were checked; an exact total-cost model and production rehearsal remain open.

## Sources

1. [Migrate a Production Database into Railway with Minimal Downtime](https://docs.railway.com/guides/migrate-database-minimal-downtime) — Publication date not stated; accessed 2026-12-25; Tier 3.
2. [Railway Pricing](https://railway.com/pricing) — Current pricing page; accessed 2026-12-25; Tier 3.
3. [How much does a database-only Supabase project cost?](https://supabase.com/kb/faqs/platform/database-only-cost) — Updated 2026-10-27; Tier 3.
4. [Database Backups | Supabase Docs](https://supabase.com/docs/guides/platform/backups) — Publication date not stated; accessed 2026-12-25; Tier 3.
5. [Amazon RDS for PostgreSQL Pricing](https://aws.amazon.com/rds/postgresql/pricing/) — Current pricing page; accessed 2026-12-25; Tier 3.
6. [Introduction to backups | Amazon Relational Database Service](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.html) — Publication date not stated; accessed 2026-12-25; Tier 3.
7. [Cloud SQL pricing | Google Cloud](https://cloud.google.com/sql/docs/postgres/pricing) — Current pricing page; accessed 2026-12-25; Tier 3.
8. [Cloud SQL backups overview | Cloud SQL for PostgreSQL](https://docs.cloud.google.com/sql/docs/postgres/backup-recovery/backups) — Publication date not stated; accessed 2026-12-25; Tier 3.
9. [Availability in Cloud SQL | Cloud SQL for PostgreSQL](https://docs.cloud.google.com/sql/docs/postgres/availability) — Publication date not stated; accessed 2026-12-25; Tier 3.
10. [Connect to a Cloud SQL instance from outside its VPC](https://docs.cloud.google.com/sql/docs/postgres/connect-to-instance-from-outside-vpc) — Publication date not stated; accessed 2026-12-25; Tier 3.
11. [Back Up and Restore Postgres | Railway](https://docs.railway.com/guides/postgres-backups-restores) — Updated 2026-11-24; Tier 3.
12. [Migrate from Postgres to Supabase](https://supabase.io/docs/guides/platform/migrating-to-supabase/postgres) — Publication date not stated; accessed 2026-12-25; Tier 3.
13. [Create a Bridge from Railway to AWS RDS with Tailscale](https://docs.railway.app/tutorials/bridge-railway-to-rds-with-tailscale) — Updated 2026-11-24; Tier 3.
