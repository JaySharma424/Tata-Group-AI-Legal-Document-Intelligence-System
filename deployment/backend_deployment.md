# Deployment guide

The application no longer requires Redis or an RQ worker. Document processing
runs as a FastAPI background task, and progress events are stored in PostgreSQL.
An API process restart can interrupt an in-flight job; use Cloud Tasks or another
durable queue if restart-safe processing is required.

Uploads accept PDF, DOCX, TXT, CSV, PNG, and JPEG files up to 15 MB. PDFs are
read page-by-page, with OCR fallback for scanned pages; DOCX paragraphs and
tables are extracted before section-aware overlapping chunks are analyzed.
Retrieval combines Qdrant semantic candidates with BM25 keyword matches, then
reranks the fused results. If a batched model response omits sections, the
pipeline retries those sections individually rather than marking partial output
as complete.

## Deploy to Google Cloud Run

### 1. Prepare the Google Cloud project

Select the intended project in Google Cloud Console, then enable Cloud Run,
Cloud Build, Artifact Registry, Secret Manager, and Cloud SQL Admin APIs. Enabling
APIs does not create the services themselves; Cloud SQL and other provisioned
resources can incur charges.

```powershell
$PROJECT_ID = "YOUR_PROJECT_ID"
$REGION = "us-central1"
gcloud config set project $PROJECT_ID
gcloud services enable `
  run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  secretmanager.googleapis.com sqladmin.googleapis.com generativelanguage.googleapis.com `
  --project $PROJECT_ID
```

The backend requires PostgreSQL. Create or select a PostgreSQL database reachable
from Cloud Run. For Cloud SQL, note its instance connection name and configure
the `DATABASE_URL` secret to use the Cloud SQL Unix socket, for example:

```text
postgresql://DB_USER:DB_PASSWORD@/DB_NAME?host=/cloudsql/PROJECT_ID:REGION:INSTANCE
```

Add these secret names in Secret Manager and enter their values there, not in the
repository or command history:

* `DATABASE_URL` — already present in the project at the last name-only check;
  verify that it points to the intended PostgreSQL database.
* `JWT_SECRET` — required for signing and verifying authentication tokens.
* `GEMINI_API_KEY` — the Cloud Run default for Gemini-powered document analysis when no business-unit provider override is active. The GitHub Actions workflow sets `GEMINI_EMBEDDING_PROVIDER=api_key` and attaches the latest
`GEMINI_API_KEY` Secret Manager version to the backend. This key is used only
for Gemini embeddings; it is independent of the NVIDIA (or other) reasoning
provider key saved in the Admin portal. Do not copy the NVIDIA key into
`GEMINI_API_KEY`. The Admin-panel provider key continues to control clause
reasoning and risk classification.
* `GEMINI_LLM_MODEL` — optional default model override; use `gemini-3.8-flash` unless a business-unit provider has its own model saved in the Admin portal.
* `LLM_CONFIG_ENCRYPTION_KEY` — recommended dedicated secret for encrypting
  business-unit provider keys stored in PostgreSQL. If omitted, the backend
  derives an encryption key from `JWT_SECRET`; keep that secret stable while
  encrypted provider keys exist.

`NVIDIA_API_KEY` is optional. For hosted vector search, set `QDRANT_URL` and
`QDRANT_API_KEY` in Secret Manager. Create a dedicated runtime identity and
grant it access to the required secrets:

```powershell
$RUNTIME_SERVICE_ACCOUNT = "tata-ai-cloudrun@$PROJECT_ID.iam.gserviceaccount.com"
gcloud iam service-accounts create tata-ai-cloudrun --project $PROJECT_ID
foreach ($SECRET_NAME in @("DATABASE_URL", "JWT_SECRET", "GEMINI_API_KEY", "LLM_CONFIG_ENCRYPTION_KEY", "QDRANT_URL", "QDRANT_API_KEY")) {
  gcloud secrets add-iam-policy-binding $SECRET_NAME `
    --member="serviceAccount:$RUNTIME_SERVICE_ACCOUNT" `
    --role="roles/secretmanager.secretAccessor" --project $PROJECT_ID
}
```

If the service account already exists, skip its creation. If using Cloud SQL,
also grant it the `Cloud SQL Client` role. If a database username or password
contains URL-reserved characters, URL-encode them in `DATABASE_URL`.

For GitHub Actions deployments, grant the deployer service account
`tata-ai-deployer@$PROJECT_ID.iam.gserviceaccount.com` the **Secret Manager Viewer**
role (`roles/secretmanager.viewer`) on the `GEMINI_API_KEY` secret so it can
inspect secret metadata during deployment. The Cloud Run runtime service account
above separately needs **Secret Manager Secret Accessor**
(`roles/secretmanager.secretAccessor`) on the same secret to read its value at
runtime. Do not grant the deployer account Secret Accessor merely to deploy.

In Google Cloud Console, open **Secret Manager → GEMINI_API_KEY → Permissions** and add:
- `tata-ai-deployer@$PROJECT_ID.iam.gserviceaccount.com` as **Secret Manager Viewer**.
- `tata-ai-cloudrun@$PROJECT_ID.iam.gserviceaccount.com` as **Secret Manager Secret Accessor**.

The deployment workflow only checks metadata access; it does not attempt to
change Secret Manager IAM policies itself.

### Migrate the existing Render database

Do not use the Render internal hostname from the current `DATABASE_URL`; it is
private to Render and cannot be resolved by Cloud Run. In the Render Dashboard,
retrieve the database's **external** connection details, then use Google Cloud
Database Migration Service to create a PostgreSQL source profile and migrate to
the Cloud SQL instance. Enter source credentials directly in the Google Cloud
Console; do not paste them into chat or commit them.

After the migration, create a Cloud SQL application user and add a new
`DATABASE_URL` secret version using the Cloud SQL socket form shown above. Keep
the existing secret version until the migrated database has been verified.

### 2. Build and deploy the backend

Run these commands in PowerShell from the repository root. Set `$PROJECT_ID` to
the selected project ID and `$INSTANCE_CONNECTION_NAME` to the Cloud SQL
connection name. Create a Google OAuth client ID for a **Web application** in
Google Cloud Console. Add the exact frontend Cloud Run origin as an authorized
JavaScript origin; this sign-in flow does not use a redirect URI or client
secret. The client ID is public configuration, but should still be set only for
the intended application origin.

```powershell
$REPOSITORY = "tata-ai-images"
$RUNTIME_SERVICE_ACCOUNT = "tata-ai-cloudrun@$PROJECT_ID.iam.gserviceaccount.com"
$INSTANCE_CONNECTION_NAME = "PROJECT_ID:REGION:INSTANCE"
$GOOGLE_CLIENT_ID = "YOUR_WEB_OAUTH_CLIENT_ID.apps.googleusercontent.com"
$BACKEND_IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/backend:latest"

gcloud config set project $PROJECT_ID
gcloud artifacts repositories create $REPOSITORY `
  --repository-format=docker --location=$REGION
gcloud builds submit --tag $BACKEND_IMAGE .
gcloud run deploy tata-ai-backend `
  --image $BACKEND_IMAGE --region $REGION --allow-unauthenticated `
  --port 8080 --service-account $RUNTIME_SERVICE_ACCOUNT `
  --min 1 --no-cpu-throttling `
  --add-cloudsql-instances $INSTANCE_CONNECTION_NAME `
  --update-env-vars "GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID" `
  --set-secrets "DATABASE_URL=DATABASE_URL:latest,JWT_SECRET=JWT_SECRET:latest,GEMINI_API_KEY=GEMINI_API_KEY:latest,LLM_CONFIG_ENCRYPTION_KEY=LLM_CONFIG_ENCRYPTION_KEY:latest"
```

If the Artifact Registry repository already exists, skip its creation. If no
Cloud SQL instance is used, remove the `--add-cloudsql-instances` line. The
`--min 1 --no-cpu-throttling` flags keep a CPU-available instance for in-process
background jobs and create continuous instance charges. Remove them only if the
app is a short-lived demo and interrupted document processing is acceptable.

Attach the hosted vector-store secrets to the backend without placing their
values in the command or repository:

```powershell
gcloud run services update tata-ai-backend `
  --region $REGION `
  --update-env-vars "QDRANT_COLLECTION=tata_legal_knowledge_v4" `
  --update-secrets "QDRANT_URL=QDRANT_URL:latest,QDRANT_API_KEY=QDRANT_API_KEY:latest"
```

The sign-in endpoint accepts any Google account whose ID token Google verifies
and whose email is verified; it does not restrict email domains. In the Google
Auth Platform, set the OAuth audience to **External** and publish the app to
**In production** to allow users beyond the configured test-user list. Keep the
requested scopes limited to `openid`, `email`, and `profile`.

Admin access is enforced by backend roles and an exact email allowlist in
`backend/api/v1/admin_auth.py`; a display name or email substring containing
`admin` does not grant privileges. The supplied admin-screen example's
`legal.admin@tata.com` address is explicitly allowlisted. The designated account
owner, `dhananjayraj8210@gmail.com`, is bootstrapped as an administrator on
verified Google sign-in.

All other newly registered password and Google accounts remain pending and
cannot sign in or access protected endpoints until the owner approves them in
the Admin portal. The owner chooses each account's role during approval,
including whether to grant administrator privileges. Existing database users
are migrated as approved to preserve their current access.

Administrators configure one or more provider keys per business unit in the
Admin portal. Keys are encrypted before storage; saving a provider activates it
for that business unit and its saved model/key become the effective override. If
no provider override is active, the backend uses the Cloud Run `GEMINI_API_KEY`
and `GEMINI_LLM_MODEL` defaults. The Admin portal also provides a “Use GCP
Default” action that deactivates overrides without deleting their saved keys.
Uploads are restricted to the signed-in user's business unit.

### 2a. Seed and verify Qdrant

The application reads the existing PostgreSQL policy rows and the checked-in
approved policy files, then idempotently upserts them into
`tata_legal_knowledge_v4`. Run the sync as a Cloud Run Job using the same image,
database connection, service account, and secrets as the backend:

```powershell
$SYNC_JOB = "tata-ai-qdrant-sync"
gcloud run jobs create $SYNC_JOB `
  --image $BACKEND_IMAGE --region $REGION `
  --service-account $RUNTIME_SERVICE_ACCOUNT `
  --set-cloudsql-instances $INSTANCE_CONNECTION_NAME `
  --set-secrets "DATABASE_URL=DATABASE_URL:latest,GEMINI_API_KEY=GEMINI_API_KEY:latest,QDRANT_URL=QDRANT_URL:latest,QDRANT_API_KEY=QDRANT_API_KEY:latest" `
  --set-env-vars "QDRANT_COLLECTION=tata_legal_knowledge_v4" `
  --command python --args "-m,backend.scripts.sync_qdrant"
gcloud run jobs execute $SYNC_JOB --region $REGION --wait
gcloud run services update tata-ai-backend --region $REGION `
  --update-env-vars "QDRANT_COLLECTION=tata_legal_knowledge_v4" `
  --update-secrets "QDRANT_URL=QDRANT_URL:latest,QDRANT_API_KEY=QDRANT_API_KEY:latest"
```

The job reports record and point counts only. Check the Cloud Run job execution
and the authenticated `/api/v1/monitoring/telemetry` response for Qdrant
connection status and point count. Re-run the job after approved policy changes.
The LangGraph dashboard uses sanitized node names, status, duration, and item
counts persisted to PostgreSQL; it does not send document contents to LangSmith.
The deployment can use Vertex AI for Gemini embeddings by setting
`GEMINI_EMBEDDING_PROVIDER=vertexai`, `GOOGLE_CLOUD_PROJECT`, and
`GOOGLE_CLOUD_LOCATION` on the backend and Qdrant sync job. Grant the runtime
service account `roles/aiplatform.user` and enable `aiplatform.googleapis.com`.
This uses Application Default Credentials for embeddings; Vertex AI quotas still
apply. The regular Gemini API key remains available for document analysis.

### 3. Build and deploy the frontend

Use the backend URL returned by Cloud Run and the same Google OAuth client ID.
The frontend build embeds both values, so rebuild it if either changes.

```powershell
$BACKEND_URL = "YOUR_BACKEND_CLOUD_RUN_URL"
$FRONTEND_IMAGE = "$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/frontend:latest"

gcloud builds submit `
  --config cloudbuild-frontend.yaml `
  --substitutions "_IMAGE=$FRONTEND_IMAGE,_VITE_API_BASE_URL=$BACKEND_URL/api/v1,_VITE_GOOGLE_CLIENT_ID=$GOOGLE_CLIENT_ID" .
gcloud run deploy tata-ai-frontend `
  --image $FRONTEND_IMAGE --region $REGION --allow-unauthenticated --port 8080
```

Set the backend's `FRONTEND_ORIGIN` environment variable to the frontend Cloud Run
URL so the API allows browser requests from that origin:

```powershell
$FRONTEND_URL = "YOUR_FRONTEND_CLOUD_RUN_URL"
gcloud run services update tata-ai-backend `
  --region $REGION --update-env-vars "FRONTEND_ORIGIN=$FRONTEND_URL"
```

### 4. Verify

Open the frontend URL and check that the backend health endpoint responds at
`YOUR_BACKEND_CLOUD_RUN_URL/`. Upload a small test document and confirm that
processing progress and the final status appear in the app.

For GitHub Actions deployment, configure Workload Identity Federation and the
repository variables documented in [ci_cd_setup.md](ci_cd_setup.md).

## Render alternative

The root `render.yaml` remains available for Render. It now provisions the
backend, PostgreSQL, and frontend only; it no longer provisions Redis or an RQ
worker. The same in-process background-task restart limitation applies.
