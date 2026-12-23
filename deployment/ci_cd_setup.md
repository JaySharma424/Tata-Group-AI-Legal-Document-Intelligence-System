# GitHub Actions CI/CD

The workflow in `.github/workflows/ci-cd.yml` runs the backend regression tests
and frontend production build on pull requests and pushes to `main`. A push to
`main` additionally builds both container images, publishes them to the
`tata-ai-images` Artifact Registry repository, and deploys the existing Cloud Run
services. GitHub authenticates to Google Cloud using Workload Identity
Federation; no service-account key is stored in GitHub or the repository.

The deploy job is restricted to this repository's `main` branch by the workload
identity provider condition. Its service account needs `roles/run.developer`,
`roles/serviceusage.serviceUsageConsumer`, and `roles/artifactregistry.writer`
(scope the registry role to the image repository), plus
`roles/iam.serviceAccountUser` on the backend runtime and frontend service
accounts.

Set these GitHub repository **Actions variables** (not secrets):

| Variable | Value |
| --- | --- |
| `GCP_PROJECT_ID` | Google Cloud project ID |
| `GCP_REGION` | Cloud Run and Artifact Registry region |
| `GCP_ARTIFACT_REPOSITORY` | Docker repository name |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full Workload Identity Provider resource name |
| `GCP_DEPLOYER_SERVICE_ACCOUNT` | Email of the GitHub deployer service account |
| `GCP_RUNTIME_SERVICE_ACCOUNT` | Email of the backend runtime service account |
| `GCP_BACKEND_URL` | Backend Cloud Run URL, without a trailing slash |
| `GOOGLE_CLIENT_ID` | Public OAuth web client ID used by the frontend build |

The workflow updates only the backend's embedding-provider environment
variables. Database and API credentials remain attached to Cloud Run through
Secret Manager and are not copied into GitHub Actions.
