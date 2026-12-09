#!/usr/bin/env bash
# Deploy Keigo Coach public demo to Google Cloud Run with Secret Manager credentials.
# Never prints secret values. Reads NVIDIA_API_KEY (and optional LLMJP_API_KEY) from .env.local if present.
set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:-keigo-coach-demo}"
REGION="${GCP_REGION:-asia-northeast1}"
SERVICE="${CLOUD_RUN_SERVICE:-keigo-coach}"
ACCOUNT_ARGS=()
if [[ -n "${GCP_ACCOUNT:-}" ]]; then
  ACCOUNT_ARGS=(--account="$GCP_ACCOUNT")
fi

gcloud services enable \
  run.googleapis.com \
  secretmanager.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  --project="$PROJECT_ID" "${ACCOUNT_ARGS[@]}" --quiet

SA_NAME="keigo-coach-runner"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT_ID" "${ACCOUNT_ARGS[@]}" --quiet >/dev/null 2>&1; then
  gcloud iam service-accounts create "$SA_NAME" \
    --display-name="Keigo Coach Public Demo Runner" \
    --project="$PROJECT_ID" "${ACCOUNT_ARGS[@]}" --quiet
fi

ENV_FILE="${ENV_FILE:-.env.local}"
if [[ -f "$ENV_FILE" ]]; then
  python3 - "$ENV_FILE" "$PROJECT_ID" "${GCP_ACCOUNT:-}" <<'PY'
import pathlib, subprocess, sys

env_path, project_id, account = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
extra = [f"--account={account}"] if account else []
values = {}
for raw_line in env_path.read_text(encoding="utf-8").splitlines():
    line = raw_line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    k = k.strip()
    v = v.strip().strip("'\"")
    if k == "NVIDIA" and "NVIDIA_API_KEY" not in values and v:
        values["NVIDIA_API_KEY"] = v
    elif k in {"NVIDIA_API_KEY", "LLMJP_API_KEY"} and v:
        values[k] = v

for secret_name, secret_val in values.items():
    desc = subprocess.run(
        ["gcloud", "secrets", "describe", secret_name, f"--project={project_id}", *extra, "--quiet"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    if desc.returncode != 0:
        subprocess.run(
            ["gcloud", "secrets", "create", secret_name, "--replication-policy=automatic",
             f"--project={project_id}", *extra, "--quiet"],
            check=True,
        )
    subprocess.run(
        ["gcloud", "secrets", "versions", "add", secret_name, "--data-file=-",
         f"--project={project_id}", *extra, "--quiet"],
        input=secret_val.encode("utf-8"),
        stdout=subprocess.DEVNULL,
        check=True,
    )
    print(f"Synced secret version for {secret_name} in Secret Manager.")
PY
fi

SECRETS_BIND=()
for SECRET_NAME in NVIDIA_API_KEY LLMJP_API_KEY; do
  if gcloud secrets describe "$SECRET_NAME" --project="$PROJECT_ID" "${ACCOUNT_ARGS[@]}" --quiet >/dev/null 2>&1; then
    gcloud secrets add-iam-policy-binding "$SECRET_NAME" \
      --member="serviceAccount:${SA_EMAIL}" \
      --role="roles/secretmanager.secretAccessor" \
      --project="$PROJECT_ID" "${ACCOUNT_ARGS[@]}" --quiet >/dev/null
    SECRETS_BIND+=("${SECRET_NAME}=${SECRET_NAME}:latest")
  fi
done

if [[ "${#SECRETS_BIND[@]}" -eq 0 ]]; then
  echo "Error: Neither NVIDIA_API_KEY nor LLMJP_API_KEY exists in Secret Manager for $PROJECT_ID." >&2
  exit 1
fi

SECRET_ARG="$(IFS=,; echo "${SECRETS_BIND[*]}")"
ENV_VARS="KEIGO_PUBLIC_DEMO=1,NVIDIA_MODEL=${NVIDIA_MODEL:-z-ai/glm-5.3-flash}"
if [[ -n "${LLMJP_ENDPOINT:-}" ]]; then
  ENV_VARS="${ENV_VARS},LLMJP_ENDPOINT=${LLMJP_ENDPOINT}"
fi
if [[ -n "${LLMJP_MODEL:-}" ]]; then
  ENV_VARS="${ENV_VARS},LLMJP_MODEL=${LLMJP_MODEL}"
fi

gcloud run deploy "$SERVICE" \
  --source=. \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --service-account="$SA_EMAIL" \
  --allow-unauthenticated \
  --min-instances=0 \
  --max-instances=2 \
  --memory=256Mi \
  --cpu=1 \
  --concurrency=16 \
  --timeout=300 \
  --set-env-vars="$ENV_VARS" \
  --set-secrets="$SECRET_ARG" \
  "${ACCOUNT_ARGS[@]}" \
  --quiet
