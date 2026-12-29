# Production database backups

> **Production gate:** This Cloudflare R2 implementation is only a local prototype until the
> storage decision is resolved. The project README requires customer-managed KMS encryption and
> S3 Object Lock COMPLIANCE retention. [R2 manages its at-rest keys](https://developers.cloudflare.com/r2/reference/data-security/);
> [R2 bucket locks](https://developers.cloudflare.com/r2/buckets/bucket-locks/) prevent deletion or
> overwriting but are not documented as S3 Object Lock COMPLIANCE. Do not connect production
> database credentials to this R2 job.

The backup job is a separate Railway cron service. It does not run in the web process or add
packages to the web application's Python environment. Its image uses PostgreSQL 18 client tools,
the `age` command-line encryptor, Python's standard library, and AWS CLI v2 for Cloudflare R2's
S3-compatible API.

## Protection and retention

- `pg_dump` writes a custom-format dump into a pipe. `age` encrypts it before it reaches the
  temporary file or R2. The temporary file contains ciphertext only and is deleted when the job
  exits.
- Keep the age private key outside Railway and Cloudflare, in the organization's password manager
  or other approved offline key custody. Configure only the public `age1...` recipient on Railway.
- Configure the R2 bucket in the **US jurisdiction**, keep public access disabled, and scope the
  R2 API token to this bucket only.
- Add an R2 lifecycle rule for the configured `BACKUP_PREFIX/` prefix: expire objects after
  **30 days** and abort incomplete multipart uploads after **7 days**. Cloudflare lifecycle
  updates replace the bucket's entire lifecycle configuration; use a dedicated backup bucket or
  preserve existing rules when adding this one.
- The job logs the source label, timestamp, outcome, object key, and exit status only. It does not
  log database URLs, credentials, query results, or dump contents.

## One-time Cloudflare setup

Enable R2 for the Cloudflare account, then create a dedicated bucket in the **US jurisdiction**.
Keep public access disabled. Generate an R2 API token limited to this bucket with object read and
write permissions for the backup service. Use a separate read-only token limited to this bucket for
restore work.
Set the bucket lifecycle rule before enabling the schedule. The backup process
cannot enable R2, create account credentials, or change bucket lifecycle settings.

Use the full HTTPS S3 endpoint Cloudflare provides for the account's US jurisdiction. The job
rejects endpoints outside that jurisdiction. Set `BACKUP_PREFIX` to `production`; the expiration
rule must match `production/`.

## Railway cron service

Create a separate service in the production environment from this repository and set its Dockerfile
path to `backup/Dockerfile`. Set its schedule to `0 8 * * *` (daily at 08:00 UTC). The command
must run once and exit; do not attach a volume.

Set these variables on the backup service only:

| Variable | Value |
| --- | --- |
| `DATABASE_URL` | Production operational PostgreSQL connection URL |
| `FTI_DATABASE_URL` | Optional separate FTI database URL; leave unset when not configured |
| `R2_ENDPOINT_URL` | Full HTTPS endpoint for this account's US-jurisdiction bucket |
| `R2_BUCKET` | The dedicated US backup bucket name |
| `R2_ACCESS_KEY_ID` | R2 access key ID limited to this bucket |
| `R2_SECRET_ACCESS_KEY` | R2 secret access key limited to this bucket |
| `BACKUP_AGE_RECIPIENT` | Public age X25519 recipient corresponding to the offline private key |
| `BACKUP_PREFIX` | Object-key prefix covered by the 30-day lifecycle rule; use `production` |
| `BACKUP_TIMEOUT_SECONDS` | Optional job timeout; defaults to four hours |

Use Railway's variable-reference syntax for the database URLs instead of copying them into a file.
Never paste R2 credentials, the database URL, or the age private key into chat, source control, or
the container image.

## Restore drill

Restore into a new, empty PostgreSQL 18 database. First run the application's normal
`policy-system db-sync` against that target using the deployment's approved administrative
connection so the required database roles and extensions exist. Then download the chosen encrypted
object using read-only R2 credentials, decrypt it with the offline age private key, and restore it.
Set `BACKUP_OBJECT_KEY`, `BACKUP_CIPHERTEXT_FILE`, `BACKUP_AGE_IDENTITY_FILE`, `BACKUP_DUMP_FILE`,
and `RESTORE_DATABASE_URL` in the isolated restore environment:

```sh
aws --endpoint-url "$R2_ENDPOINT_URL" --region auto s3 cp \
  "s3://$R2_BUCKET/$BACKUP_OBJECT_KEY" "$BACKUP_CIPHERTEXT_FILE"
age --decrypt --identity "$BACKUP_AGE_IDENTITY_FILE" \
  --output "$BACKUP_DUMP_FILE" "$BACKUP_CIPHERTEXT_FILE"
pg_restore --exit-on-error --no-owner --no-acl \
  --dbname "$RESTORE_DATABASE_URL" "$BACKUP_DUMP_FILE"
```

The restore target should be isolated from production until checks pass. Verify key tables,
row counts, sequences, extensions, and application readiness before directing traffic to it. A
separate operational and FTI database is backed up as two objects; those two dumps are not an
atomic cross-database snapshot.
