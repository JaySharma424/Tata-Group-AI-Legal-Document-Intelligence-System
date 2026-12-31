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
* `GEMINI_API_KEY` — optional explicit Gemini reasoning fallback. It is not used for embeddings after the MiniLM migration. When NVIDIA is saved as the Admin global default or a business-unit override, NVIDIA handles clause reasoning and risk classification.
* `GEMINI_LLM_MODEL` — optional model used only when an administrator explicitly activates the GCP Gemini default for a business unit. New business units do not silently fall back to Gemini.
* `LLM_CONFIG_ENCRYPTION_KEY` — recommended dedicated secret for encrypting
  business-unit provider keys and the Admin global default stored in PostgreSQL.
  If omitted, the backend derives an encryption key from `JWT_SECRET`; keep that
  secret stable while encrypted provider keys exist.
* `QDRANT_URL` and `QDRANT_API_KEY` — required for managed vector search and the
  one-off MiniLM policy reindex job.

The backend uses the local `sentence-transformers/all-MiniLM-L6-v2` model for
embeddings (384 dimensions, CPU inference). The Docker build downloads the model
into the image cache so Cloud Run does not download weights at runtime. No
Gemini embedding key or Vertex AI embedding permission is needed.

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
role (`roles/secretmanager.viewer`) on `DATABASE_URL`, `QDRANT_URL`, and
`QDRANT_API_KEY` so it can inspect the references used by the Qdrant reindex job.
Grant the same role on `GEMINI_API_KEY` only if the optional Gemini fallback is
configured and attached. The Cloud Run runtime service account
above separately needs **Secret Manager Secret Accessor**
(`roles/secretmanager.secretAccessor`) on the same secret to read its value at
runtime. Do not grant the deployer account Secret Accessor merely to deploy.

In Google Cloud Console, open **Secret Manager → each required secret → Permissions** and add:
- `tata-ai-deployer@$PROJECT_ID.iam.gserviceaccount.com` as **Secret Manager Viewer** on `DATABASE_URL`, `QDRANT_URL`, and `QDRANT_API_KEY` (and `GEMINI_API_KEY` only if used).
- `tata-ai-cloudrun@$PROJECT_ID.iam.gserviceaccount.com` as **Secret Manager Secret Accessor** on `DATABASE_URL`, `QDRANT_URL`, and `QDRANT_API_KEY` (and other secrets the service uses).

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

Administrators can save one provider under **All Business Units (default)** in the
Admin portal. New business units inherit this encrypted default automatically.
A business unit can still have its own active override, which always takes
precedence. The “Make Global Default” action copies an already saved active
provider/key to the shared scope without revealing or re-entering the key. The
“Use GCP Default” action remains available for a specific unit and does not
remove its saved provider keys. A new business unit with no active local or
shared Admin provider stays unconfigured instead of accidentally invoking a
Gemini model that may be returning 503.
Uploads are restricted to the signed-in user's business unit.

### 2a. Seed and verify Qdrant

The application uses a versioned collection named
`tata_legal_knowledge_v5_minilm_l6_v2` with 384-dimensional normalized
`all-MiniLM-L6-v2` vectors. Context-aware chunking keeps section headings,
page ranges and overlapping text windows; retrieval combines Qdrant semantic
results with BM25 keyword scores and reciprocal-rank fusion.

After deploying the backend, GitHub Actions automatically deploys and executes
the `tata-ai-qdrant-sync` Cloud Run Job. The job loads all current PostgreSQL
knowledge-base policies and checked-in approved policy files, creates the new
384D collection and idempotently upserts every record. The existing
`tata_legal_knowledge_v4` collection is left untouched for rollback. No Gemini
embedding requests are made during this reindex.

To re-run the same sync manually:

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

The job reports source records, upserted points, embedding model and vector dimension. Check the Cloud Run job execution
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
