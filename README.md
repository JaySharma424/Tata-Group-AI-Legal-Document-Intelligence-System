# Tata Group AI Legal Document Intelligence System

<div align="center">

<img src="frontend/public/favicon.svg" width="76" alt="Tata AI Legal Intelligence" />

### AI-assisted contract review · Policy-grounded RAG · Human-controlled decisions

<a href="https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System/actions/workflows/ci-cd.yml"><img src="https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System/actions/workflows/ci-cd.yml/badge.svg?branch=main" alt="CI/CD" /></a>
<img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" />
<img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=111827" />
<img src="https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white" />
<img src="https://img.shields.io/badge/RAG-Hybrid_Search-7657D5" />
<img src="https://img.shields.io/badge/Google_Cloud-Run-4285F4?logo=googlecloud&logoColor=white" />

[**Project Demo**](https://drive.google.com/file/d/1eA83tzfHt-yk__iCNbwww4Ht69fUWrT4/view?usp=sharing) ·
[Architecture](#-system-architecture) ·
[Features](#-platform-capabilities) ·
[Local Setup](#-run-locally) ·
[Documentation](#-documentation)

</div>

> **Human-in-the-loop by design:** the platform supports first-pass legal review. Authorised legal professionals retain responsibility for interpretation, approval, rejection and escalation.

---

## ⚖️ Overview

An AI-assisted legal document intelligence platform that processes contracts and business documents, extracts clauses, retrieves relevant policy knowledge, highlights potential risks and presents evidence to human reviewers.

The application combines a React and TypeScript workspace, FastAPI services, a LangGraph processing workflow, hybrid retrieval, configurable LLM providers and PostgreSQL-backed governance records.

## ✨ Platform capabilities

<table>
<tr>
<td width="50%" valign="top">

### 📄 Document intelligence
- Upload digital/scanned PDF, DOCX, TXT, CSV, PNG and JPG/JPEG.
- Extract text with page-aware references.
- Segment and normalize contract clauses.
- Track processing progress and extraction confidence.

</td>
<td width="50%" valign="top">

### 🧠 AI and retrieval
- Local MiniLM sentence embeddings.
- Qdrant semantic vector retrieval.
- BM25 lexical search and hybrid ranking.
- Structured clause risk analysis.
- Policy references and suggested remediation.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 🧑‍⚖️ Review and governance
- Accept, edit, reject or escalate clause findings.
- Role and business-unit access checks.
- Review history and audit records.
- Document register and governance views.

</td>
<td width="50%" valign="top">

### ⚙️ Administration and reporting
- Shared LLM provider and business-unit overrides.
- NVIDIA NIM, Gemini, OpenAI and Anthropic integrations.
- Provider connectivity testing.
- PDF reports, DOCX remediation outputs and CSV register export.

</td>
</tr>
</table>

<details>
<summary><strong>Explore the application modules</strong></summary>

| Workspace | Purpose |
|---|---|
| Overview dashboard | Document portfolio, risk distribution, review queue and activity |
| Document workspace | Upload, processing status, clause analysis, OCR and report downloads |
| Review history | Search and reopen previous document reviews |
| Aadhya legal assistant | Document-aware questions with retrieved policy context and references |
| Admin portal | Document register, user administration, provider settings and governance activity |
| Risk review | High-risk clause inspection and document-level intelligence |

</details>

## 🏗️ System architecture

<div align="center">

```mermaid
flowchart TB
    USER[Legal / Compliance Reviewer] --> WEB[React + TypeScript UI]
    ADMIN[Administrator] --> WEB
    WEB --> API[FastAPI API]
    WEB <--> STATUS[Pipeline status updates]
    STATUS --> API
    API --> AUTH[Authentication and access control]
    API --> INTAKE[Document intake]
    INTAKE --> WORKER[Background processing]
    WORKER --> GRAPH[LangGraph workflow]
    GRAPH --> EXTRACT[Text extraction and OCR]
    EXTRACT --> CHUNK[Page-aware clause segmentation]
    CHUNK --> RETRIEVE[Hybrid policy retrieval]
    RETRIEVE <--> QDRANT[(Qdrant)]
    RETRIEVE <--> BM25[BM25 lexical ranking]
    RETRIEVE --> REASON[Configured LLM]
    REASON --> SAVE[Persist analysis and events]
    SAVE --> DB[(PostgreSQL)]
    SAVE --> REVIEW[Human review and audit]
    REVIEW --> REPORT[PDF / DOCX reports]
```

</div>

<details>
<summary><strong>View document-processing sequence</strong></summary>

```mermaid
sequenceDiagram
    actor Reviewer
    participant UI as React UI
    participant API as FastAPI
    participant Flow as LangGraph worker
    participant RAG as Hybrid retrieval
    participant LLM as Configured model
    participant DB as PostgreSQL

    Reviewer->>UI: Upload document and metadata
    UI->>API: Submit document
    API->>DB: Create document/job record
    API-->>UI: Return job identifier
    API->>Flow: Start processing
    Flow->>Flow: Extract, segment and normalize clauses
    loop Clause batches
        Flow->>RAG: Retrieve policy context
        RAG-->>Flow: Ranked policy matches and references
        Flow->>LLM: Request structured clause analysis
        LLM-->>Flow: Risk, rationale and remediation
    end
    Flow->>DB: Save analysis and pipeline events
    UI->>API: Read processing status
    API-->>UI: Progress and completed results
    Reviewer->>UI: Review or escalate finding
    UI->>API: Submit review action
    API->>DB: Save decision and audit event
```

</details>

## 🔎 Hybrid RAG and policy grounding

The retrieval pipeline combines semantic similarity with lexical matching to support both paraphrased concepts and exact legal terminology.

| Component | Implementation |
|---|---|
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` |
| Embedding dimensions | 384 |
| Vector store | Qdrant |
| Dense similarity | Cosine similarity |
| Lexical retrieval | BM25 (`k1=1.5`, `b=0.75`) |
| Chunk target / overlap | 900 / 120 characters |
| Relevance floor | 0.48 |
| Default collection | `tata_legal_knowledge_v5_minilm_l6_v2` |

Policy chunks retain metadata such as title, category, reference ID and jurisdiction. Dense and lexical retrieval operate on equivalent context-aware chunks; the combined results are ranked and deduplicated by policy reference.

<details>
<summary><strong>How policy grounding and missing matches work</strong></summary>

- Matches that clear the configured relevance floor can provide policy text and reference metadata to ground clause analysis.
- If no result clears the floor, the clause can be marked `MISSING-POLICY` for human review.
- A retrieval score is a ranking signal, not a legal probability or a verdict on whether a clause is legally correct.
- Retrieval quality depends on the completeness, currency, jurisdiction and approval status of the indexed knowledge base.

Rebuild/synchronise the Qdrant policy index from the repository root:

```bash
python -m backend.scripts.sync_qdrant
```

</details>

## 🤖 LLM provider configuration

Supported provider families:

- NVIDIA NIM
- Google Gemini
- OpenAI
- Anthropic Claude

Administrators can configure a shared default provider and optional business-unit overrides. The active unit override takes precedence over the shared default. Provider credentials are handled by the backend and encrypted before database storage; they are not returned to the frontend after saving.

The local MiniLM embedding model runs independently of hosted embedding APIs. The configured LLM provider is used for clause reasoning and related model tasks.

## 🧰 Technology stack

<div align="center">

<img src="https://skillicons.dev/icons?i=python,fastapi,react,ts,vite,tailwind,postgres,docker,gcp,githubactions&theme=dark" alt="Technology stack icons" />

</div>

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, Axios |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic |
| Workflow | LangGraph |
| LLMs | NVIDIA NIM, Gemini, OpenAI, Anthropic |
| Embeddings | Sentence Transformers, all-MiniLM-L6-v2 |
| Retrieval | Qdrant, BM25, hybrid ranking |
| Database | PostgreSQL, SQLAlchemy |
| Document processing | PyMuPDF, Tesseract, Pillow, python-docx, pdfplumber |
| NLP and evaluation | spaCy, RAGAS, LangSmith integration |
| Reporting | ReportLab, python-docx |
| Testing and delivery | Pytest, GitHub Actions |
| Deployment | Google Cloud Run, Artifact Registry, Secret Manager, Cloud SQL connectivity |

## 🖥️ Run locally

### Prerequisites

- Python 3.12
- Node.js 22 or compatible supported version
- PostgreSQL
- Qdrant (cloud or local)
- API key for one supported LLM provider

### 1. Clone

```bash
git clone https://github.com/JaySharma424/Tata-Group-AI-Legal-Document-Intelligence-System.git
cd Tata-Group-AI-Legal-Document-Intelligence-System
```

### 2. Configure environment

Create a local `.env` file in the repository root:

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE_NAME
JWT_SECRET=replace-with-a-long-random-secret
QDRANT_URL=https://YOUR-QDRANT-ENDPOINT
QDRANT_API_KEY=your-qdrant-api-key
```

Provider settings can be managed in the Admin portal. Configure any additional environment variables required by your chosen provider and deployment setup. Never commit real credentials or expose provider keys in frontend variables.

### 3. Start the backend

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

API docs: [http://localhost:8000/docs](http://localhost:8000/docs)

### 4. Start the frontend

Open another terminal:

```bash
cd frontend
npm ci
npm run dev
```

Vite normally serves the app at [http://localhost:5173](http://localhost:5173). Configure the supported frontend API base URL to point to your local backend.

### 5. Test and build

From the repository root:

```bash
python -m pytest tests/test_rag_qdrant.py tests/test_admin_authorization.py -q
```

Then build the frontend:

```bash
cd frontend
npm ci
npm run build
```

## 📁 Repository map

```text
.
├── backend/
│   ├── api/v1/                 # Auth, documents, chat, review, admin and telemetry APIs
│   ├── data/                   # Evaluation data and policy knowledge base
│   ├── document_pipeline/
│   │   ├── clause_extraction/  # Clause reasoning and normalization
│   │   ├── ocr/                # OCR and document text extraction
│   │   ├── parsing/            # Page-aware parsing
│   │   ├── reporting/          # PDF and DOCX reports
│   │   └── workers/            # LangGraph processing worker
│   ├── scripts/                # Qdrant knowledge-index sync
│   ├── services/               # RAG, provider configuration and evaluation
│   ├── database.py
│   ├── main.py
│   └── models.py
├── frontend/
│   ├── public/                 # Static assets
│   └── src/
│       ├── component/          # Dashboard, workspace, admin and chat UI
│       ├── config/
│       └── App.tsx
├── tests/                      # Backend, functional and edge-case tests
├── docs/                       # Architecture, API, demo, security and UI docs
├── deployment/                 # Deployment and environment guides
├── .github/workflows/          # CI and Cloud Run deployment
├── Dockerfile
├── docker-compose.yml
└── README.md
```

## 📚 Documentation

- [Architecture notes](docs/architecture.md)
- [API documentation](docs/api_documentation.md)
- [Demo walkthrough](docs/demo_script.md)
- [Security notes](docs/security_notes.md)
- [Backend deployment guide](deployment/backend_deployment.md)
- [CI/CD setup](deployment/ci_cd_setup.md)
- [Environment setup](deployment/environment_setup.md)
- [Frontend setup](frontend/README.md)

## ☁️ CI/CD and deployment

The GitHub Actions workflow is configured to validate pull requests and deploy pushes to `main` to Google Cloud using GitHub OIDC / Workload Identity Federation.

At a high level, the pipeline runs backend checks and the frontend build, authenticates to Google Cloud, publishes container images to Artifact Registry and deploys the configured Cloud Run services and Qdrant sync job.

**Deployment status must be verified from the deployment job and Cloud Run health.** A successful validation job by itself does not establish that production is deployed.

## 🔐 Security and responsible use

- Authenticated API access and role-based authorization.
- Business-unit checks for document access and review actions.
- Owner-only account approval operations.
- Provider credentials encrypted before database storage.
- Backend-only handling of provider secrets.
- Audit records for review and governance activity.

The designated project-owner/admin identity is `dhananjayraj8210@gmail.com`; owner authorization is enforced by backend checks.

### Known limitations

- OCR accuracy depends on scan quality, page orientation and layout; low-confidence pages require review.
- Retrieval can only ground analysis in knowledge-base content that has been indexed and maintained.
- A retrieval score does not establish legal correctness.
- LLM output can be incomplete or invalid; schema validation and retry handling reduce but do not eliminate this risk.
- The current document worker uses the API background-task flow rather than a separately provisioned durable queue such as Celery or Pub/Sub.
- AI-generated risk analysis and remediation wording must be reviewed by an authorised professional before reliance.

## 🛣️ Future improvements

- Durable task queue and worker autoscaling for long-running document jobs.
- Labelled legal-policy benchmark and citation-accuracy evaluation.
- Policy freshness, approval-state and jurisdiction-aware retrieval filters.
- More robust clause-boundary detection for tables, schedules and annexures.
- End-to-end tests for provider changes, uploads, review permissions and report exports.
- Operational dashboards for latency, retrieval coverage, provider failures and reviewer corrections.

## 👥 Project contributors

- **Dhananjay Kumar Sharma** — project owner and maintainer ([GitHub](https://github.com/JaySharma424), [Email](mailto:dhananjayraj8210@gmail.com)).
- **student-tripti** — project contributor ([GitHub](https://github.com/student-tripti)).

---

<div align="center">

**Built to make legal review more structured, traceable and reviewable — with people making the decisions.**

[Back to top ↑](#tata-group-ai-legal-document-intelligence-system)

</div>
