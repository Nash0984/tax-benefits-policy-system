#!/usr/bin/env bash
set -euo pipefail

# Google Cloud Run + Cloud SQL (PostgreSQL) + Cloud Storage (CMEK + WORM) deployment
# helper for tax-benefits-policy-system (v4.4.0).
#
# Usage:
#   PROJECT_ID=my-gcp-project REGION=us-east1 bash scripts/deploy_cloud_run.sh

PROJECT_ID="${PROJECT_ID:?Set PROJECT_ID to your Google Cloud project ID}"
REGION="${REGION:-us-east1}"
SERVICE_NAME="${SERVICE_NAME:-tax-benefits-policy-system}"
REPO_NAME="${REPO_NAME:-policy-system}"
SQL_INSTANCE="${SQL_INSTANCE:-policy-system-pg}"
DB_TIER="${DB_TIER:-db-f1-micro}"
DB_VERSION="${DB_VERSION:-POSTGRES_19}"
MIN_INSTANCES="${MIN_INSTANCES:-0}"
ENABLE_WALKTHROUGH_AUTH="${ENABLE_WALKTHROUGH_AUTH:-1}"
SA_NAME="${SA_NAME:-policy-navigator-sa}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
KMS_KEYRING="${KMS_KEYRING:-policy-navigator-ring}"
OP_KMS_KEY="operational-proofs-cmek"
FTI_KMS_KEY="fti-tax-vault-cmek"
OP_KMS_RESOURCE="projects/${PROJECT_ID}/locations/${REGION}/keyRings/${KMS_KEYRING}/cryptoKeys/${OP_KMS_KEY}"
FTI_KMS_RESOURCE="projects/${PROJECT_ID}/locations/${REGION}/keyRings/${KMS_KEYRING}/cryptoKeys/${FTI_KMS_KEY}"
OP_BUCKET="${GCS_BUCKET_OPERATIONAL_PROOFS:-${PROJECT_ID}-policy-operational-proofs}"
FTI_BUCKET="${GCS_BUCKET_FTI_TAX_DOCS:-${PROJECT_ID}-policy-fti-tax-vault}"
WORM_RETENTION="${WORM_RETENTION:-1095d}"
IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"

gcloud config set project "${PROJECT_ID}"
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
GCS_SERVICE_AGENT="service-${PROJECT_NUMBER}@gs-project-accounts.iam.gserviceaccount.com"

echo "1. Enabling required Google Cloud APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  sqladmin.googleapis.com \
  secretmanager.googleapis.com \
  storage.googleapis.com \
  cloudkms.googleapis.com \
  iamcredentials.googleapis.com

echo "2. Ensuring runtime Service Account '${SA_EMAIL}' exists with IAM signBlob + Cloud SQL roles..."
if ! gcloud iam service-accounts describe "${SA_EMAIL}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${SA_NAME}" \
    --display-name="Tax and Benefits Policy Navigator Cloud Run Runtime"
fi

for ROLE in roles/cloudsql.client roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" >/dev/null
done

gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/iam.serviceAccountTokenCreator" >/dev/null

echo "3. Ensuring Cloud KMS keyring '${KMS_KEYRING}' and segregated operational/FTI CMEK keys exist..."
if ! gcloud kms keyrings describe "${KMS_KEYRING}" --location="${REGION}" >/dev/null 2>&1; then
  gcloud kms keyrings create "${KMS_KEYRING}" --location="${REGION}"
fi

for KEY_NAME in "${OP_KMS_KEY}" "${FTI_KMS_KEY}"; do
  if ! gcloud kms keys describe "${KEY_NAME}" --keyring="${KMS_KEYRING}" --location="${REGION}" >/dev/null 2>&1; then
    gcloud kms keys create "${KEY_NAME}" \
      --keyring="${KMS_KEYRING}" \
      --location="${REGION}" \
      --purpose="encryption"
  fi
  gcloud kms keys add-iam-policy-binding "${KEY_NAME}" \
    --keyring="${KMS_KEYRING}" \
    --location="${REGION}" \
    --member="serviceAccount:${GCS_SERVICE_AGENT}" \
    --role="roles/cloudkms.cryptoKeyEncrypterDecrypter" >/dev/null
done

echo "4. Ensuring segregated GCS buckets with CMEK, public-access prevention, and ${WORM_RETENTION} retention..."
ensure_segregated_bucket() {
  local bucket_name="$1"
  local kms_resource="$2"
  if ! gcloud storage buckets describe "gs://${bucket_name}" >/dev/null 2>&1; then
    gcloud storage buckets create "gs://${bucket_name}" \
      --location="${REGION}" \
      --uniform-bucket-level-access \
      --public-access-prevention \
      --default-encryption-key="${kms_resource}" \
      --retention-period="${WORM_RETENTION}"
  fi
  gcloud storage buckets add-iam-policy-binding "gs://${bucket_name}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="roles/storage.objectAdmin" >/dev/null
}

ensure_segregated_bucket "${OP_BUCKET}" "${OP_KMS_RESOURCE}"
ensure_segregated_bucket "${FTI_BUCKET}" "${FTI_KMS_RESOURCE}"

echo "5. Ensuring Artifact Registry repository '${REPO_NAME}' exists..."
if ! gcloud artifacts repositories describe "${REPO_NAME}" --location="${REGION}" >/dev/null 2>&1; then
  gcloud artifacts repositories create "${REPO_NAME}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="Container images for tax-benefits-policy-system"
fi

echo "6. Ensuring Cloud SQL PostgreSQL instance '${SQL_INSTANCE}' exists..."
if ! gcloud sql instances describe "${SQL_INSTANCE}" >/dev/null 2>&1; then
  gcloud sql instances create "${SQL_INSTANCE}" \
    --database-version="${DB_VERSION}" \
    --tier="${DB_TIER}" \
    --region="${REGION}"
fi

for DB_NAME in policy_operational policy_fti; do
  if ! gcloud sql databases describe "${DB_NAME}" --instance="${SQL_INSTANCE}" >/dev/null 2>&1; then
    gcloud sql databases create "${DB_NAME}" --instance="${SQL_INSTANCE}"
  fi
done

ensure_secret_if_missing() {
  local secret_name="$1"
  local secret_val="$2"
  if ! gcloud secrets describe "${secret_name}" >/dev/null 2>&1; then
    printf "%s" "${secret_val}" | gcloud secrets create "${secret_name}" --data-file=-
  fi
}

echo "7. Creating signing key secrets in Secret Manager if missing..."
ORACLE_SEED="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
QC_HMAC_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
ensure_secret_if_missing "POLICY_SYSTEM_ORACLE_ED25519_SEED_HEX" "${ORACLE_SEED}"
ensure_secret_if_missing "POLICY_SYSTEM_QC_DIGEST_HMAC_KEY" "${QC_HMAC_KEY}"

SECRETS_SPEC="DATABASE_URL=DATABASE_URL:latest,FTI_DATABASE_URL=FTI_DATABASE_URL:latest,POLICY_SYSTEM_ORACLE_ED25519_SEED_HEX=POLICY_SYSTEM_ORACLE_ED25519_SEED_HEX:latest,POLICY_SYSTEM_QC_DIGEST_HMAC_KEY=POLICY_SYSTEM_QC_DIGEST_HMAC_KEY:latest"
OPTIONAL_SECRETS=(
  "CLERK_JWKS_URL"
  "OIDC_ISSUER_URL"
  "OIDC_AUDIENCE"
  "ANTHROPIC_API_KEY"
  "GEMINI_API_KEY"
  "OPENAI_API_KEY"
  "POLICY_OVERRIDE_HMAC_SECRET"
  "POLICY_STORAGE_HMAC_SECRET"
)
BOUND_OPTIONAL_SECRETS=()
SKIPPED_OPTIONAL_SECRETS=()

for OPT_SECRET in "${OPTIONAL_SECRETS[@]}"; do
  if gcloud secrets describe "${OPT_SECRET}" >/dev/null 2>&1; then
    SECRETS_SPEC="${SECRETS_SPEC},${OPT_SECRET}=${OPT_SECRET}:latest"
    BOUND_OPTIONAL_SECRETS+=("${OPT_SECRET}")
  else
    SKIPPED_OPTIONAL_SECRETS+=("${OPT_SECRET}")
  fi
done

echo "   Bound optional secrets: ${BOUND_OPTIONAL_SECRETS[*]:-none}"
echo "   Skipped missing optional secrets: ${SKIPPED_OPTIONAL_SECRETS[*]:-none}"
echo "   NOTE: Ensure DATABASE_URL and FTI_DATABASE_URL exist in Secret Manager and"
echo "   'policy-system db-sync' (migrations/001_schema.sql + 002_seed_programs.sql)"
echo "   has been applied to Cloud SQL before routing live traffic."

echo "8. Building container image via Cloud Build..."
gcloud builds submit --tag "${IMAGE_URI}" .

CONNECTION_NAME="$(gcloud sql instances describe "${SQL_INSTANCE}" --format='value(connectionName)')"

echo "9. Deploying Cloud Run service '${SERVICE_NAME}' (2Gi RAM, 2 vCPU, stateless GCS + Cloud SQL)..."
gcloud run deploy "${SERVICE_NAME}" \
  --image "${IMAGE_URI}" \
  --region "${REGION}" \
  --platform managed \
  --service-account "${SA_EMAIL}" \
  --memory 2Gi \
  --cpu 2 \
  --min-instances "${MIN_INSTANCES}" \
  --add-cloudsql-instances "${CONNECTION_NAME}" \
  --set-env-vars "POLICY_SYSTEM_STRICT_AUTH=1,POLICY_SYSTEM_ENABLE_WALKTHROUGH_AUTH=${ENABLE_WALKTHROUGH_AUTH},POLICY_SYSTEM_STORAGE_BACKEND=gcs,GCS_USE_IAM_SIGNBLOB=1,GCS_SERVICE_ACCOUNT_EMAIL=${SA_EMAIL},GCS_BUCKET_OPERATIONAL_PROOFS=${OP_BUCKET},GCS_BUCKET_FTI_TAX_DOCS=${FTI_BUCKET},GCS_KMS_KEY_OPERATIONAL=${OP_KMS_RESOURCE},GCS_KMS_KEY_FTI=${FTI_KMS_RESOURCE}" \
  --set-secrets "${SECRETS_SPEC}" \
  --allow-unauthenticated

echo "Deployment complete. Service URL:"
gcloud run services describe "${SERVICE_NAME}" --region "${REGION}" --format='value(status.url)'
