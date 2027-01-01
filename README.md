# Tata Group AI Legal Document Intelligence System

<div align="center">

<img src="https://capsule-render.vercel.app/api?type=waving&color=0:0F172A,50:334155,100:14B8A6&height=190&section=header&text=AI%20Legal%20Document%20Intelligence&fontSize=34&fontColor=F8FAFC&animation=fadeIn&fontAlignY=38&desc=Contract%20Review%20%7C%20Hybrid%20RAG%20%7C%20Human-in-the-Loop&descAlignY=60&descSize=15" alt="AI Legal Document Intelligence banner" />

<img src="frontend/public/favicon.svg" alt="Tata AI Legal Intelligence" width="64" />

<a href="https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System/actions/workflows/ci-cd.yml"><img src="https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System/actions/workflows/ci-cd.yml/badge.svg?branch=main" alt="CI and Cloud Run deployment" /></a>
<img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12" />
<img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=111827" alt="React 19" />
<img src="https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
<img src="https://img.shields.io/badge/RAG-Hybrid_Search-8B5CF6" alt="Hybrid RAG" />
<img src="https://img.shields.io/badge/Cloud-Google_Cloud_Run-4285F4?logo=googlecloud&logoColor=white" alt="Google Cloud Run" />

[**▶ Watch project demo**](https://drive.google.com/file/d/1eA83tzfHt-yk__iCNbwww4Ht69fUWrT4/view?usp=sharing) ·
[Architecture](#architecture) ·
[Features](#what-the-system-does) ·
[Setup](#local-development) ·
[Security](#data-and-security-model)

<img src="https://readme-typing-svg.demolab.com?font=Fira+Code&size=17&pause=1300&color=14B8A6&center=true&vCenter=true&width=720&lines=From+document+upload+to+clause-level+insight;Hybrid+semantic+%2B+lexical+policy+retrieval;AI-assisted+analysis%2C+human-led+decisions" alt="Project workflow summary" />

</div>


An AI-assisted legal document review platform for extracting contract clauses, retrieving relevant policy guidance, identifying potential risk, and supporting accountable human review.

> **Core principle:** AI supports legal professionals; authorised reviewers retain responsibility for legal interpretation, approval, rejection, and escalation.

## Project demonstration

<p align="center">
  <a href="https://drive.google.com/file/d/1eA83tzfHt-yk__iCNbwww4Ht69fUWrT4/view?usp=sharing">
    <img src="https://img.shields.io/badge/Watch-Demo_Video-0F766E?style=for-the-badge&logo=googledrive&logoColor=white" alt="Watch project demo video" />
  </a>
</p>

The video above demonstrates the project workflow and application interface.

## What the system does

The platform accepts legal and business documents, extracts their contents, identifies clause-sized sections, retrieves relevant policy knowledge, and produces structured clause analysis for a reviewer.

Main capabilities:

<div align="center">

| 📄 Document intelligence | 🧠 AI and retrieval |
|---|---|
| Multi-format upload and OCR | MiniLM semantic embeddings |
| Page-aware clause extraction | Qdrant vector search |
| Clause normalization | BM25 lexical retrieval |
| Processing status and history | Hybrid policy ranking |

| ⚖️ Human review | ⚙️ Administration |
|---|---|
| Accept, edit, reject and escalate | Shared and business-unit LLM settings |
| Audit history | NVIDIA NIM, Gemini, OpenAI and Anthropic |
| Risk rationale and remediation | Governance and reporting exports |
| Reviewer-controlled decisions | RAGAS evaluation metrics |

</div>

The system is an assistive review workflow. It is not a substitute for legal advice or a final autonomous legal decision.

<details>
<summary><strong>🧭 Explore the documentation</strong></summary>

| Section | Explore |
|---|---|
| 🎬 Demo | [Watch the project walkthrough](#project-demonstration) |
| 🧩 Capabilities | [What the system does](#what-the-system-does) |
| 🏗️ Architecture | [System design and processing sequence](#architecture) |
| 🔎 Retrieval | [Hybrid RAG and policy grounding](#hybrid-rag-and-policy-grounding) |
| 🖥️ Product | [Interface and user journeys](#product-interface-and-user-journeys) |
| 🛠️ Developer guide | [Local setup and tests](#local-development) |
| 🔐 Trust | [Security and responsible use](#data-and-security-model) |

</details>



## Architecture

### High-level system architecture

```mermaid
flowchart TB
    U[Legal / Compliance / Procurement User] --> UI[React + TypeScript Web App]
    A[Administrator] --> UI

    UI -->|HTTPS REST API| API[FastAPI API Layer]
    UI <-->|Progress events / stream ticket| WS[Pipeline Status WebSocket]
    WS --> API

    API --> AUTH[Authentication, Roles and Business-Unit Access]
    API --> DOC[Document Upload and Review APIs]
    API --> ADMIN[Admin and LLM Configuration APIs]

    DOC --> BG[Background Processing Task]
    BG --> GRAPH[LangGraph Document Pipeline]

    GRAPH --> OCR[Text Extraction and OCR]
    OCR --> SEG[Page / Heading-Aware Segmentation]
    SEG --> NORM[Clause Normalization]
    NORM --> RET[Hybrid Policy Retrieval]
    RET --> REASON[Structured Legal Reasoning]
    REASON --> SAVE[Persist Clauses, Results and Events]

    RET <--> EMB[Local MiniLM Embeddings]
    RET <--> QD[(Qdrant Vector Collection)]
    RET <--> BM25[BM25 Lexical Ranking]

    REASON <--> LLM[Configured LLM Provider]
    ADMIN --> CFG[(PostgreSQL LLM Configuration)]
    CFG --> LLM

    AUTH <--> DB[(PostgreSQL)]
    SAVE --> DB
    API --> DB

    SAVE --> REVIEW[Human Review and Governance]
    REVIEW --> AUDIT[(PostgreSQL Audit Records)]
    REVIEW --> EXPORT[PDF / DOCX Reports]
```

### Document-processing sequence

```mermaid
sequenceDiagram
    actor Reviewer
    participant Web as React UI
    participant API as FastAPI
    participant Worker as LangGraph Worker
    participant OCR as Extraction / OCR
    participant RAG as Hybrid Retrieval
    participant LLM as Configured LLM
    participant DB as PostgreSQL
    participant Qdrant

    Reviewer->>Web: Select file and enter review metadata
    Web->>API: Upload document
    API->>DB: Create document and job record
    API-->>Web: Return job identifier
    API->>Worker: Start background processing
    Worker->>OCR: Extract page text and confidence
    OCR-->>Worker: Page-aware text
    Worker->>Worker: Segment and normalize clauses
    loop For each clause batch
        Worker->>RAG: Search policy context
        RAG->>Qdrant: Dense vector search
        RAG->>RAG: BM25 lexical search and rank fusion
        Qdrant-->>RAG: Semantic candidates
        RAG-->>Worker: Ranked policy context and citations
        Worker->>LLM: Request structured clause analysis
        LLM-->>Worker: Risk, rationale and remediation JSON
    end
    Worker->>DB: Persist clauses, results and pipeline events
    Web->>API: Poll / subscribe to processing status
    API-->>Web: Progress and completed analysis
    Reviewer->>Web: Accept, edit, reject or escalate
    Web->>API: Submit review action
    API->>DB: Persist review and audit event
```

### Main pipeline stages

The LangGraph worker coordinates the following operations:

1. **Text extraction:** reads digital PDF text with PyMuPDF; scanned PDF pages use Tesseract OCR. DOCX paragraphs and tables are read in document order. Text and image formats supported by the upload endpoint are processed through their corresponding extraction paths.
2. **Segmentation:** detects numbered clauses and section headings, retains page references, and splits long sections into smaller context-aware chunks. The current default is 900 characters with 120 characters of overlap.
3. **Policy retrieval:** creates a retrieval query from the clause heading and text, then searches the policy knowledge base.
4. **Clause evaluation:** sends normalized clauses and retrieved policy context to the configured LLM in bounded batches. Invalid structured output can trigger clause-level retries; provider transport/authentication failures are surfaced separately.
5. **Persistence:** saves clause results and pipeline events so the workspace can show processing progress and the completed analysis.

## Hybrid RAG and policy grounding

The retrieval layer is designed to use both semantic similarity and exact legal terminology. Dense retrieval alone can miss specific words, identifiers, or obligations; lexical retrieval alone can miss paraphrases. The current implementation combines both.

### Retrieval components

| Component | Implementation |
|---|---|
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` |
| Embedding runtime | Local Sentence Transformers model, CPU by default |
| Vector size | 384 dimensions |
| Vector database | Qdrant |
| Dense similarity | Cosine similarity |
| Lexical retrieval | BM25, with (k_1=1.5) and (b=0.75) |
| Context-aware policy chunks | 900-character target, 120-character overlap |
| Relevance floor | 0.48 (48%) |
| Default collection | `tata_legal_knowledge_v5_minilm_l6_v2` |

Policy chunks carry their title, category, reference ID, and jurisdiction in the embedding text. The same context-aware chunks are used by BM25 and dense retrieval, so both methods compare equivalent units of policy content.

The hybrid score combines semantic similarity, normalized BM25 strength, and query-term coverage. Reciprocal-rank information is used as a tie-breaker. Results are then deduplicated by policy reference so multiple chunks from one policy do not crowd out other references.

### Citation and missing-policy behaviour

- When a policy result clears the configured relevance floor, the result includes its policy reference and matched policy text for grounding.
- When no policy result clears the floor, the system marks the clause as `MISSING-POLICY` and treats it as an unmapped exposure for human review.
- A low relevance score is not proof that a contract clause is legally wrong. It means the current approved knowledge base did not produce a sufficiently relevant match.
- Retrieval quality depends on the coverage, accuracy, jurisdiction, and approval status of the policy records loaded into the knowledge base.

### Rebuilding the Qdrant policy index

The repository includes a canonical sync command:

```bash
python -m backend.scripts.sync_qdrant
```

It reads the knowledge base, creates context-aware policy chunks, generates local MiniLM embeddings, and upserts the vectors into the configured Qdrant collection. The production workflow also defines a Cloud Run Job for this sync step after deploying the backend image.

## LLM provider configuration

The backend supports these provider families:

- NVIDIA NIM
- Google Gemini
- OpenAI
- Anthropic Claude

Administrators can configure a shared default provider for all business units and create unit-specific overrides. An active business-unit override takes precedence over the shared default. API keys are encrypted before storage in PostgreSQL and are not returned to the frontend after saving.

NVIDIA clause analysis uses the provider's OpenAI-compatible chat completion endpoint with Nemotron thinking disabled so the final message can contain the structured JSON expected by the clause-analysis validator.

The local MiniLM embedding model does not require a hosted embedding API key. The configured LLM provider is used for legal reasoning and related model tasks.

## Product interface and user journeys

The frontend is organised around the work legal, procurement, compliance and administrator teams perform. It is not a single upload form: each screen supports a distinct stage of the document lifecycle.

| Screen / component | What it supports |
|---|---|
| Authentication (AuthGate) | Account registration, email/password sign-in, Google sign-in when configured, business-unit selection and account recovery |
| Overview (LegalOpsDashboard) | Portfolio-level document totals, manual-review queue, OCR confidence, governance outcomes, indexed-policy status, risk distribution, recent activity and pipeline observability |
| Review history (DocumentHistorySidebar) | Personal review activity, searchable by filename, document ID, action or reviewer; selecting a record opens its document in the workspace |
| Document workspace (DocumentWorkspace) | Upload metadata, processing progress, clause analysis, page-level OCR, parsing output, RAGAS metrics, review decisions and report downloads |
| Pipeline visualiser (PipelineVisualizer) | Current processing stage, progress, status message and live WebSocket / polling transport feedback |
| Aadhya legal assistant (LegalChatWidget) | Document-aware questions, policy-grounded answers, cited references, retry handling and expandable chat |
| Admin portal (AdminPortal) | Document register, document inspection and deletion, account directory and status controls, pending-user approval, provider configuration and governance activity |
| Profile settings | Display-name and password updates, with session-aware sign-out |

### Document workspace tabs

- **Clause analysis:** extracted clause wording, clause type, risk level, rationale, policy references and proposed remediation.
- **Page-level OCR:** page text, page numbers and extraction-confidence information.
- **Parsing:** normalized and segmented document content used by downstream clause analysis.
- **RAGAS metrics:** evaluation results for faithfulness, answer relevancy, context precision and context recall. Metrics remain unavailable until a real evaluation result exists; the interface should not interpret missing values as zero-quality scores.

### Admin and governance capabilities

The administrator interface provides controls across the operational lifecycle:

- Inspect and filter the document register by business unit, review status and search terms.
- Export the filtered document register to CSV, including document identifiers, uploader, business unit, type, status, OCR confidence, page and clause counts, and creation time.
- Inspect analysed clauses and the associated document metadata.
- Permanently delete an analysed document and its database analysis records, pipeline events, audit entries and generated reports. Qdrant cleanup is restricted to points carrying the exact document job ID; policy knowledge vectors are not selected by this operation.
- The designated owner can permanently remove a user login account. The owner account itself is protected. Documents are retained and audit history is preserved with the original actor recorded in the audit note.
- Enable or disable managed accounts and approve pending registrations, subject to backend role checks.
- Configure the shared default LLM provider and business-unit-specific overrides, test provider connectivity and manage encrypted provider keys.
- Review governance activity with actor, action, document, notes, escalation status and timestamp filters.

**Decision authority:** ordinary reviewers can submit permitted review actions, but once a document has an ACCEPT or REJECT decision, the backend enforces administrator-only changes. The frontend is not the security boundary; the API performs the authorization check.

### Interface design and accessibility

The application uses a restrained enterprise visual system: deep navy navigation, warm neutral work surfaces, muted metallic accents and explicit semantic status colours. Layouts adapt across desktop and mobile widths. Interactive controls expose keyboard focus states, icon-only controls have accessible names, and loading, empty and recoverable error states are provided where the relevant screen supports them. The Aadhya assistant intentionally remains a separate dark work surface for visual focus.

All displayed operational timestamps are formatted for **Asia/Kolkata (IST)** in the relevant dashboard and review-history views. Database timestamps remain stored in the backend's timestamp format and are converted for display.

## Application and backend module map

| Module | API / implementation | Responsibility |
|---|---|---|
| Authentication and profile | backend/api/v1/auth.py, AuthGate.tsx, profile settings in App.tsx | Registration, email/password and Google sign-in, tokens, account status and profile updates |
| Authorization | backend/api/v1/admin_auth.py and route-level checks | Role-based access, owner-only actions and business-unit isolation |
| Document intake and history | backend/api/v1/documents.py, DocumentHistorySidebar.tsx | Upload, document metadata, processing status, history, document retrieval and report endpoints |
| Document processing | backend/document_pipeline/workers/document_worker.py | LangGraph orchestration, page extraction, segmentation, clause processing and persisted pipeline events |
| OCR and parsing | ocr/ocr_service.py, parsing/parsing_service.py, normalization/normalization_service.py | Text and image extraction, page-aware parsing and normalized clause text |
| Clause reasoning | clause_extraction/clause_service.py, reasoning_service.py | Provider selection, policy-grounded reasoning, risk classification and remediation suggestions |
| Retrieval and policy knowledge | backend/services/rag_service.py, backend/api/v1/knowledge_base.py, backend/scripts/sync_qdrant.py | MiniLM embeddings, Qdrant dense search, BM25 lexical retrieval, hybrid ranking and knowledge-base indexing |
| Human review | backend/api/v1/review.py, backend/api/v1/governance.py | Clause edits, accept/reject/escalate actions and review records |
| Risk intelligence | backend/api/v1/risk_review.py | High-risk clause console and document-level clause intelligence |
| Aadhya assistant | backend/api/v1/chat.py, LegalChatWidget.tsx | Document-aware RAG chat with policy references and provider-aware error handling |
| Administration | backend/api/v1/admin_routes.py, AdminPortal.tsx | Provider/key management, user administration, account/document deletion and activity records |
| Telemetry and evaluation | backend/api/v1/monitoring.py, backend/services/ragas_evaluator.py | Portfolio metrics, pipeline observability and RAGAS evaluation |
| Reporting | backend/document_pipeline/reporting/ and document report endpoints | PDF compliance reports and DOCX remediation/report outputs |


## Technology stack

<p align="center">
  <img src="https://skillicons.dev/icons?i=python,fastapi,react,ts,vite,tailwind,postgres,docker,gcp,githubactions&theme=dark" alt="Python, FastAPI, React, TypeScript, Vite, Tailwind CSS, PostgreSQL, Docker, Google Cloud and GitHub Actions" />
</p>

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, Axios |
| API | Python 3.12, FastAPI, Uvicorn, Pydantic |
| Workflow orchestration | LangGraph |
| LLM integration | OpenAI-compatible NVIDIA endpoint, Gemini, OpenAI, Anthropic integrations |
| Embeddings | Sentence Transformers, all-MiniLM-L6-v2 |
| Retrieval | Qdrant, BM25, hybrid ranking |
| Relational persistence | PostgreSQL, SQLAlchemy |
| PDF and document processing | PyMuPDF, Tesseract, Pillow, python-docx, pdfplumber |
| NLP | spaCy |
| Evaluation | RAGAS, LangSmith integration |
| Reporting | ReportLab, python-docx |
| Tests | Pytest |
| Production deployment | Google Cloud Run, Artifact Registry, Secret Manager, Cloud SQL connection, Qdrant |
| CI/CD | GitHub Actions, Google Workload Identity Federation |

## Data and security model

PostgreSQL stores operational application data, including users, documents, clauses, knowledge-base records, provider configuration, processing events, and audit records. Qdrant stores policy embeddings and metadata used by retrieval.

Security controls implemented in the application include:

- JWT-based authenticated API access.
- Role-based administrative endpoints.
- Business-unit checks when accessing documents and submitting review actions.
- Owner-only user approval operations.
- Encrypted LLM API keys in the database.
- Provider credentials kept on the backend rather than returned to the browser.
- Sanitized client-facing errors so raw provider responses and secrets are not intentionally exposed.

The designated project-owner/admin account is `dhananjayraj8210@gmail.com`. Owner-only approval privileges are enforced by the backend's exact-email authorization logic. Do not change this identity when modifying owner authorization.

## Production deployment architecture

The repository's GitHub Actions workflow is configured to validate pull requests and deploy pushes to `main` to Google Cloud.

```mermaid
flowchart LR
    G[GitHub main branch] --> CI[GitHub Actions validation]
    CI -->|Backend tests + frontend build pass| AUTH[Workload Identity Federation]
    AUTH --> AR[Artifact Registry]
    AR --> B[Backend container image]
    AR --> F[Frontend container image]
    B --> CRB[Cloud Run: tata-ai-backend]
    CRB --> JOB[Cloud Run Job: tata-ai-qdrant-sync]
    JOB --> Q[(Qdrant)]
    CRB --> SQL[(Cloud SQL / PostgreSQL)]
    CRB --> SM[Secret Manager]
    F --> CRF[Cloud Run: tata-ai-frontend]
    CRF -->|HTTPS API requests| CRB
```

The deployment workflow:

1. Installs backend test dependencies and runs the backend regression suite.
2. Installs frontend dependencies and builds the production frontend.
3. Authenticates to Google Cloud using GitHub OIDC / Workload Identity Federation.
4. Builds and pushes the backend image to Artifact Registry.
5. Deploys the backend service to Cloud Run with its runtime service account and Secret Manager references.
6. Executes the Qdrant sync Cloud Run Job against the new backend image.
7. Builds the frontend with the deployed backend API URL and deploys it to Cloud Run.

A successful GitHub validation job alone does not mean production is deployed. The deployment job must also complete successfully, and the deployed Cloud Run revisions and application health must be checked.

## Local development

### Prerequisites

- Python 3.12
- Node.js 22 or a compatible supported Node.js version
- PostgreSQL
- Qdrant (cloud or local)
- API key for one supported reasoning provider

### 1. Clone the repository

```bash
git clone https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System.git
cd Tata-Group-AI-Legal-Document-Intelligence-System
```

### 2. Configure backend environment

Create a local `.env` file in the repository root. At minimum, configure:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE_NAME
JWT_SECRET=replace-with-a-long-random-secret
QDRANT_URL=https://YOUR-QDRANT-ENDPOINT
QDRANT_API_KEY=your-qdrant-api-key
```

Provider configuration can be managed through the Admin portal. For a Cloud Run Gemini environment fallback, configure `GEMINI_API_KEY`. If you use a separate encryption secret for stored provider keys, configure `LLM_CONFIG_ENCRYPTION_KEY`.

Never commit real secrets or put provider keys in frontend environment variables.

### 3. Install and run the backend

From the repository root:

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

**Linux / macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

API documentation is available at:

`http://localhost:8000/docs`

### 4. Install and run the frontend

In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Vite normally serves the frontend at `http://localhost:5173`. Configure the frontend API base URL using the project's supported Vite configuration when running against a local backend.

### 5. Run tests and build

From the repository root:

```bash
python -m pytest tests/test_rag_qdrant.py tests/test_admin_authorization.py -q
```

Build the frontend:

```bash
cd frontend
npm ci
npm run build
```

## Repository layout

```text
.
├── backend/
│   ├── api/v1/                  # Auth, documents, chat, review, risk, telemetry and admin APIs
│   ├── data/
│   │   ├── evaluation/          # RAGAS evaluation dataset
│   │   └── knowledge_base/      # Approved legal and compliance policy sources
│   ├── document_pipeline/
│   │   ├── clause_extraction/   # Clause normalization and LLM reasoning
│   │   ├── normalization/       # Text and clause normalization
│   │   ├── ocr/                 # OCR and document text extraction
│   │   ├── parsing/             # Page-aware document parsing
│   │   ├── reporting/           # PDF and DOCX report generation
│   │   └── workers/             # LangGraph document-processing worker
│   ├── scripts/                 # Qdrant knowledge-index synchronisation
│   ├── services/                # LLM provider configuration, RAG and RAGAS evaluation
│   ├── database.py              # SQLAlchemy engine and session setup
│   ├── main.py                  # FastAPI application and schema checks
│   ├── models.py                # Relational data models
│   └── requirements.txt
├── frontend/
│   ├── public/                  # Brand assets and illustrations
│   ├── src/component/           # Auth, dashboard, workspace, history, admin and chat
│   ├── src/config/              # Frontend API configuration
│   ├── src/App.tsx              # Authenticated app shell and route handling
│   └── package.json
├── tests/
│   ├── ai_output_tests/         # AI and RAG evaluation checks
│   ├── document_processing_tests/
│   ├── edge_cases/
│   ├── functional_tests/
│   └── test_admin_authorization.py, test_chat_api.py, test_rag_qdrant.py
├── docs/                        # Architecture, API, demo, security and UI screenshots
├── deployment/                  # Backend, CI/CD and environment setup guides
├── scripts/                     # Pipeline evaluation utilities
├── .github/workflows/           # GitHub Actions CI and Cloud Run deployment
├── Dockerfile                   # Backend production image
├── docker-compose.yml           # Local multi-service development
├── cloudbuild-frontend.yaml     # Frontend Cloud Build configuration
├── seed_qdrant.py               # Knowledge-base seeding utility
└── README.md
```

## Additional project documentation

- [Architecture notes](docs/architecture.md)
- [API documentation](docs/api_documentation.md)
- [Demo walkthrough script](docs/demo_script.md)
- [Security notes](docs/security_notes.md)
- [Backend deployment guide](deployment/backend_deployment.md)
- [CI/CD setup](deployment/ci_cd_setup.md)
- [Environment setup](deployment/environment_setup.md)
- [Frontend setup notes](frontend/README.md)


## Known limitations and responsible use

- OCR quality depends on scan resolution, contrast, orientation, and document layout. Review low-confidence pages.
- Retrieval can only ground an answer in the policy records available in the knowledge base. Missing or outdated policy records can lead to `MISSING-POLICY` results or weak matches.
- A retrieval score is a ranking signal, not a legal probability or a guarantee of correctness.
- LLM output can be incomplete or invalid. Structured-output validation and retry handling reduce this risk but do not eliminate it.
- The document worker is launched through the API background-task flow in the current application; it is not a separately provisioned durable queue such as Celery or Pub/Sub.
- AI-generated clause analysis and remediation wording must be checked by an authorised legal reviewer before being relied upon.

## Future improvement areas

- Add a durable task queue and worker autoscaling for long-running document jobs.
- Expand retrieval evaluation with a labelled legal-policy benchmark and citation-accuracy tests.
- Add policy freshness, approval-state and jurisdiction-aware filtering to the retrieval ranking.
- Add more robust clause-boundary detection for complex tables, schedules and annexures.
- Add end-to-end production tests for real document uploads, provider changes, review permissions and report exports.
- Add operational dashboards for processing latency, retrieval coverage, provider errors and reviewer corrections.

## Project outcome

The intended outcome is a traceable workflow in which reviewers can inspect:

1. The source document and page location.
2. The extracted clause wording.
3. The policy context retrieved for that clause.
4. The relevance signal and any missing-policy status.
5. The AI-generated risk rationale and proposed redline.
6. The reviewer's final action and audit history.

The platform aims to make first-pass legal review more structured and easier to audit while keeping the final decision with people.

## Project contributors

- **Dhananjay Kumar Sharma** — project owner and maintainer ([GitHub](https://github.com/JaySharma424), [dhananjayraj8210@gmail.com](mailto:dhananjayraj8210@gmail.com)).
- **student-tripti** — project contributor ([GitHub](https://github.com/student-tripti)).

