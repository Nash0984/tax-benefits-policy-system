Source: https://docs.cloud.google.com/sql/docs/postgres/availability
Title: Availability in Cloud SQL  |  Cloud SQL for PostgreSQL  |  Google Cloud Documentation
Fetched: 2026-12-25T00:26:53.052Z

# Availability in Cloud SQL    Stay organized with collections      Save and categorize content based on your preferences.

- On this page
- [Unplanned events and zonal outage](https://docs.cloud.google.com/sql/docs/postgres/availability#unplanned-events)
- [Planned operations](https://docs.cloud.google.com/sql/docs/postgres/availability#planned-operations)
- [Near-zero downtime](https://docs.cloud.google.com/sql/docs/postgres/availability#near-zero)
  - [Prerequisites and constraints](https://docs.cloud.google.com/sql/docs/postgres/availability#prereqs-constraints)
- [What's next](https://docs.cloud.google.com/sql/docs/postgres/availability#whats_next)

[MySQL](https://docs.cloud.google.com/sql/docs/mysql/availability "View this page for the MySQL database engine")  \|  PostgreSQL  \|  [SQL Server](https://docs.cloud.google.com/sql/docs/sqlserver/availability "View this page for the SQL Server database engine")

This page describes operations that impact availability in Cloud SQL.

Cloud SQL helps you maximize the uptime of your database without any
changes to your application. With a 99.99% uptime [SLA](https://cloud.google.com/sql/sla) and
near-zero downtime for several planned operations,
Cloud SQL Enterprise Plus edition offers greater resilience and business continuity for your
applications.

Maximizing uptime means reducing the downtime for your database.
Downtime is typically caused by both unplanned events and planned operations.

## Unplanned events and zonal outage

For applications that require high availability, we recommend configuring
the instance for regional availability, also referred to as the
high availability (HA) configuration in Cloud SQL.
For more information about configuring high availability in Cloud SQL, see
[About high availability (HA)](https://docs.cloud.google.com/sql/docs/postgres/high-availability).

For instances configured with regional availability, if the instance
encounters a failure, then Cloud SQL automatically brings up the
instance in the secondary zone with the same IP address and
no data loss so that applications can resume operations on the database.
This protects against unplanned events such as the failure of a single VM
host, or the failure of one or more infrastructure components that causes
the outage of an entire zone.

Cloud SQL high availability is available for both Cloud SQL Enterprise Plus edition and
Cloud SQL Enterprise edition.

If you don't configure regional availability for an instance, then the instance
is configured for zonal availability, also referred to as a
standalone instance.

Cloud SQL recovers standalone instances (instances configured with zonal availability)
from VM host failures automatically.
However, Cloud SQL doesn't recover standalone instances from a zonal
outage automatically. To re-establish a standalone instance in a healthy zone,
you must restore any standalone instances manually.
You can recover a standalone instance from a zonal outage manually by
performing either point-in-time-recovery or by promoting a read replica to
become the standalone instance. For more information, see
[Recovery options for standalone instances](https://docs.cloud.google.com/sql/docs/postgres/high-availability#recovery-options).

## Planned operations

For planned operations such as maintenance or some instance reconfigurations,
Cloud SQL Enterprise Plus edition offers [near-zero downtime](https://docs.cloud.google.com/sql/docs/postgres/availability#near-zero)
for primary instances with no application changes or proxy requirements.
With near-zero downtime, a planned operation typically causes less than a
second of downtime.

The following planned operations benefit from the near-zero downtime
on a Cloud SQL Enterprise Plus edition primary instance. These downtimes are applicable to
both standalone (zonal) and high availability (regional) instances.

- [Maintenance](https://docs.cloud.google.com/sql/docs/postgres/maintenance#downtime-ep), which includes the
following operations with sub-second downtime:

  - Automatic maintenance that Cloud SQL performs every quarter
  - Self-service maintenance that you can initiate at any time
  - Maintenance simulation that you can initiate to test the
    sub-second downtime behavior

- Minor version upgrade
  - Minor version upgrades are part of automatic maintenance and happen with
    sub-second downtime

- [Edition upgrade](https://docs.cloud.google.com/sql/docs/postgres/upgrade-cloud-sql-instance-to-enterprise-plus-in-place)

  - Perform an in-place upgrade to Cloud SQL Enterprise Plus edition
- Enable [data cache](https://docs.cloud.google.com/sql/docs/postgres/data-cache)

  - You can enable or disable data cache as frequently as needed
- Instance scaling

  - Scale-up: Increase the compute size (vCPU, memory) of your
    Cloud SQL instance as frequently as needed
  - Scale-down: Reduce the compute size (vCPU, memory) of your
    Cloud SQL instance infrequently

## Near-zero downtime

With near-zero downtime, a planned operation typically causes less than a
second of downtime for a Cloud SQL Enterprise Plus edition primary instance.

The operation typically takes a few minutes to complete, and your instance
stays available during that time. The downtime, meaning the period when the
database can't accept connections, is near-zero (less than one second),
and the process doesn't require you to change the endpoints that your
applications connect to.

### Prerequisites and constraints

- The near-zero downtime feature is only available with Cloud SQL Enterprise Plus edition.
For more information about Cloud SQL editions, see
[Introduction to\
Cloud SQL editions](https://docs.cloud.google.com/sql/docs/postgres/editions-intro).

- Near-zero downtime is not available on read replica instances.


- The feature requires Cloud SQL for PostgreSQL maintenance version R20240130
or later.

- The feature requires a free replication slot. To ensure that one
is available, the `max_wal_senders` and `max_replication_slots` flags must
both be set to values that are greater than the number of replicas.

- If you are using the [Cloud SQL Auth Proxy](https://docs.cloud.google.com/sql/docs/postgres/sql-proxy)
or [Cloud SQL Language Connectors](https://docs.cloud.google.com/sql/docs/postgres/language-connectors),
make sure that they're updated to their latest versions.


## What's next

- Learn [about high availability (HA)](https://docs.cloud.google.com/sql/docs/postgres/high-availability)

- [Enable or disable high availability (HA)](https://docs.cloud.google.com/sql/docs/postgres/configure-ha)

- Read [about disaster recovery (DR)](https://docs.cloud.google.com/sql/docs/postgres/intro-to-cloud-sql-disaster-recovery)

- View all the [Google Cloud services available in locations worldwide](https://cloud.google.com/about/locations).


Was this helpful?