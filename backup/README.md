# Production database backups

The backup worker uses AWS S3, customer-managed KMS keys, and S3 Object Lock COMPLIANCE mode. It
does not run in the web process or add packages to the web application's Python environment. The
dedicated image contains PostgreSQL 18 client tools, `age`, Python's standard library, and AWS CLI
v2.

## Backup protections

- The job checks the AWS account, US region, bucket versioning, public-access block, KMS encryption,
  Object Lock default retention, and lifecycle rule before reading a database.
- `pg_dump` streams into `age`; only encrypted temporary files are written to disk. The job also
  requests SSE-KMS on upload and checks the uploaded object's key and COMPLIANCE retention.
- Keep the age private key offline in the organization's password manager or other approved key
  custody. Configure only its public recipient on Railway.
- The selected database-backup retention is **30 days**. This does not change the separate
  document-retention controls in the application. Object Lock COMPLIANCE prevents deletion or
  shortening retention until each object's retention date.
- Each worker handles exactly one database, bucket, KMS key, and AWS identity. The FTI worker uses
  its own service and credentials; a worker refuses to start if a second `FTI_DATABASE_URL` is
  present.
- The worker logs source, outcome, object key, and error stage only. It does not log database URLs,
  credentials, query results, or dump contents.

## Create the AWS storage resources

`aws-s3-backup.yaml` is a CloudFormation template for one backup domain. It creates a private,
versioned S3 bucket; a rotating customer-managed KMS key; 30-day COMPLIANCE retention; a matching
30-day lifecycle rule; a seven-day incomplete-multipart cleanup; and a least-privilege managed
policy for the backup worker. The template allows US regions only.

1. Review the template and choose an approved US region.
2. In AWS CloudFormation, create a stack from `backup/aws-s3-backup.yaml`. Set `BackupDomain` to
   `operational` and enter a globally unique bucket name.
3. Review the resources and charges before creating the stack. A customer-managed KMS key has a
   monthly charge plus request charges; S3 storage and requests also incur charges.
4. Attach the stack's `BackupWorkloadPolicyArn` output to a dedicated identity for this domain's
   scheduled worker. The policy does not grant object deletion or bucket-configuration changes.
5. Save the `BackupBucketName`, `BackupKmsKeyArn`, `AwsAccountId`, and `AwsRegion` outputs for the
   Railway variables below.
6. If a separate FTI database is later configured, create a second stack with `BackupDomain` set to
   `fti`, a different bucket name, and its own KMS key and workload and restore policies.

The bucket and KMS key have retain policies: deleting the CloudFormation stack does not delete them.
COMPLIANCE retention cannot be shortened for objects already stored. The template creates billable
AWS resources only when an account owner applies it; this workspace has not created AWS resources.
For recovery, attach `BackupRestorePolicyArn` to a separate restore identity. It can list and read
objects under the configured prefix and use the KMS key to decrypt SSE-KMS, but cannot write or
delete objects.

## Railway cron service

Create a separate production service from this repository with root directory `backup` and
Dockerfile path `Dockerfile`. This keeps application datasets and development environments out of
the backup image build context. Set the schedule to `0 8 * * *` (daily at 08:00 UTC). The command
must run once and exit; do not attach a volume. This worker receives only the operational database
URL, operational bucket and key, and operational AWS identity.

When an FTI database is configured, create a second service using the same image, the `fti` stack
outputs, and a separate AWS identity with only that stack's workload policy. Set `BACKUP_DOMAIN=fti`
and point that service's `DATABASE_URL` to the FTI database. Do not set both database URLs on one
service.

Set these values on the backup service only:

| Variable | Value |
| --- | --- |
| `BACKUP_DOMAIN` | `operational` for this worker; use `fti` only on the separate FTI worker |
| `DATABASE_URL` | Only this worker's PostgreSQL connection URL |
| `AWS_REGION` | Region where the S3 bucket and KMS key were created |
| `AWS_ACCOUNT_ID` | 12-digit account ID from the CloudFormation output |
| `BACKUP_BUCKET` | This worker's bucket name from CloudFormation |
| `BACKUP_KMS_KEY_ARN` | This worker's key ARN from CloudFormation |
| `AWS_ACCESS_KEY_ID` | Access key for the dedicated workload identity |
| `AWS_SECRET_ACCESS_KEY` | Secret access key stored as a Railway secret |
| `AWS_SESSION_TOKEN` | Optional session token for temporary access-key credentials |
| `AWS_ROLE_ARN` | Optional role ARN when web-identity credentials are available |
| `AWS_WEB_IDENTITY_TOKEN_FILE` | Optional token file paired with `AWS_ROLE_ARN` |
| `BACKUP_AGE_RECIPIENT` | Public age recipient corresponding to the offline private key |
| `BACKUP_PREFIX` | Prefix covered by the lifecycle rule; defaults to `production` |
| `BACKUP_RETENTION_DAYS` | Object Lock and lifecycle retention; defaults to `30` |
| `BACKUP_TIMEOUT_SECONDS` | Optional job timeout; defaults to four hours |

Configure exactly one AWS identity: `AWS_ACCESS_KEY_ID` with `AWS_SECRET_ACCESS_KEY`, or the
`AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE` pair. Keep AWS secrets in Railway's secret
variables; never paste them, database URLs, or the age private key into chat, source control, or the
container image. Use Railway's variable-reference syntax for the database URLs. Keep
`BACKUP_RETENTION_DAYS` at `30` unless the bucket's default Object Lock retention and lifecycle rule
are also changed to the same value. A mismatch makes the job stop before it reads a database.

## Restore drill

Restore into a new, empty PostgreSQL 18 database in an isolated environment containing the backup
image's `aws`, `age`, and `pg_restore` tools. Use read-only S3 access for restore. First run the
application's normal `policy-system db-sync` against the target using an approved administrative
connection so its roles and extensions exist. Set `BACKUP_OBJECT_KEY`, `BACKUP_CIPHERTEXT_FILE`,
`BACKUP_AGE_IDENTITY_FILE`, `BACKUP_DUMP_FILE`, and `RESTORE_DATABASE_URL` in that isolated
environment, then run:

```sh
aws --region "$AWS_REGION" s3 cp \
  "s3://$BACKUP_BUCKET/$BACKUP_OBJECT_KEY" "$BACKUP_CIPHERTEXT_FILE"
age --decrypt --identity "$BACKUP_AGE_IDENTITY_FILE" \
  --output "$BACKUP_DUMP_FILE" "$BACKUP_CIPHERTEXT_FILE"
pg_restore --exit-on-error --no-owner --no-acl \
  --dbname "$RESTORE_DATABASE_URL" "$BACKUP_DUMP_FILE"
```

Verify key tables, row counts, sequences, extensions, and application readiness before directing
traffic to a restored database. Separate operational and FTI dumps are not an atomic
cross-database snapshot.
