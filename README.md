# LIMITLESS AI 2.0
> **The AI That Learns How You Learn**
> *Understand Yourself. Learn Smarter. Become Limitless.*

**Limitless AI 2.0** is a multi-user, adaptive learning and cognitive engineering platform built from first principles: PostgreSQL relational modeling, JWT authentication, Pydantic-validated Google Gemini structured outputs, a custom Python RAG pipeline over FAISS, PyTorch LSTM Deep Knowledge Tracing (DKT) paired with Ebbinghaus retention decay, manual tool orchestration, a Model Context Protocol (MCP) server & stdio client, and Human-in-the-Loop (HITL) LangGraph coaching workflows.

---

## Architecture Overview (Phases 1–9)

```
[ React 19 + Vite / Nginx SPA ]   (/auth, /dashboard, /coach, /vault, /learn, /radar, ...)
               │  JWT Bearer Auth + /api/v1 proxy
               ▼
[ FastAPI /api/v1 Thin Routers ]
               │
               ├──► Pure-Python Services & Repositories (zero FastAPI imports)
               │        ├──► PostgreSQL 16 (users, profiles, skills, questions,
               │        │      student_interactions, user_skill_states, tasks,
               │        │      study_materials, document_chunks, workflow_runs,
               │        │      langgraph_checkpoints, langgraph_writes)
               │        ├──► PyTorch LSTM DKT + Ebbinghaus Spaced Revision Engine
               │        ├──► Custom Python RAG (PyMuPDF + atomic code chunking +
               │        │      all-MiniLM-L6-v2 + per-user FAISS IndexFlatIP)
               │        └──► Google Gemini Structured LLM + Deterministic Fallbacks
               │
               ├──► ToolRegistry & Manual Multi-Turn Orchestrator (/api/v1/assistant/chat)
               ├──► Pure-Python Stateful Engine & LangGraph HITL Checkpointer (/api/v1/workflows/*)
               └──► MCPServer (stdio JSON-RPC 2.0: python -m app.mcp.server) + Subprocess Client
```

### Completed Phases
- **Phase 1 — Backend & PostgreSQL Architecture**: Pydantic `Settings`, SQLAlchemy 2.0 + Alembic migrations, multi-user `bcrypt` + HS256 JWT isolation (`/api/v1/auth/*`), repositories & services.
- **Phase 2 — Gemini Structured Outputs & Honest Fallbacks**: Typed `GeminiStructuredClient` with exponential retry, prompt-injection XML delimiters, `@model_validator` MCQ invariants, persisted adaptive questions, and `deterministic_fallback` resilience.
- **Phase 3 — Custom Python RAG Pipeline**: `pymupdf` extraction, structure-aware chunker preserving fenced code blocks, pure NumPy L2 normalization, `FaissVectorStore` persistence per user, similarity gates, citation verification, and Hit@k / MRR evaluation.
- **Phase 4 — PyTorch Deep Knowledge Tracing (DKT)**: $(2K+1)$ interaction sequence encoding, causal `DeepKnowledgeTracingLSTM`, masked BCE loss, student-level train/val calibration (ROC-AUC & Brier score), and Ebbinghaus forgetting-curve revision planner (`GET /api/v1/learning-path/revisions`).
- **Phase 5 — Tool Registry & Manual Orchestration**: `ToolRegistry` isolating trusted `ToolExecutionContext` (`db`, `user_id`) from LLM args, plus `GeminiToolModelClient` manual loop (`AutomaticFunctionCallingConfig(disable=True)`) powering `POST /api/v1/assistant/chat`.
- **Phase 6 — MCP Server & Client (`mcp==2.4.0`)**: Stdio-clean `MCPServer("limitless-ai")` exposing 6 tools, 2 JSON resources (`limitless://curriculum/skills`, `limitless://student/summary`), and 1 prompt (`study_coaching_review`), bridged by `LimitlessMcpClient` + `run_mcp_tool_loop` over real `stdio` subprocesses.
- **Phase 7 — Pure-Python Stateful Workflow Engine**: Generic `WorkflowGraph`, cycle guard, persistent `workflow_runs` checkpoints, and HITL pause/resume (`POST /api/v1/workflows/coach/*`).
- **Phase 8 — LangGraph HITL & PostgreSQL Checkpointer**: `CoachingLangGraphState` (`operator.add` reducer), replay-safe `interrupt()` / `Command(resume=...)`, and multi-tenant `SqlAlchemyCheckpointSaver` (`POST /api/v1/workflows/langgraph/*`).
- **Phase 9 — React 19 UI, Nginx Proxy & Docker Stack**: JWT Auth Gate (`/auth`), **RAG Study Vault** (`/vault`), **AI Coach & LangGraph Studio** (`/coach`), Nginx 15 MB upload & SPA history config, and root `docker-compose.yml`.

---

## Local Development Setup

### Prerequisites
- Python 3.11+, Node.js 22+, and Docker Desktop (for PostgreSQL 16).

### 1. Start PostgreSQL & Setup Backend
```powershell
cd backend
docker compose up -d
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env   # Fill DATABASE_URL & JWT_SECRET_KEY (GEMINI_API_KEY optional)
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
*API Docs: `http://127.0.0.1:8000/docs`*

### 2. Optional ML / RAG Verification Scripts (from `backend/`)
```powershell
# Train and save PyTorch DKT LSTM checkpoint (data/dkt/dkt_checkpoint.pt)
.\.venv\Scripts\python.exe scripts/train_dkt.py

# Benchmark Hit@k and MRR across chunk sizes
.\.venv\Scripts\python.exe scripts/evaluate_rag.py

# Run complete backend test suite
.\.venv\Scripts\python.exe -m pytest -v
```

### 3. Start Frontend Dev Server
```powershell
cd frontend
npm install
npm run dev
```
*Frontend: `http://127.0.0.1:5173` (Vite proxies `/api/*` $\rightarrow$ `http://127.0.0.1:8000`)*

```powershell
# Lint & production build check
npm run lint
npm run build
```

---

## MCP `stdio` Server Usage

Run the Limitless MCP Server over `stdio` JSON-RPC 2.0 (logs routed strictly to `stderr`; SQL `echo` off by default):

```powershell
cd backend
$env:LIMITLESS_MCP_USER_EMAIL="student@university.edu"
.\.venv\Scripts\python.exe -m app.mcp.server
```

Or connect any MCP Host using:
- **Command**: `<repo>/backend/.venv/Scripts/python.exe`
- **Args**: `["-m", "app.mcp.server"]`
- **Cwd**: `<repo>/backend`
- **Env**: `LIMITLESS_MCP_USER_ID=<uuid>` (or `LIMITLESS_MCP_USER_EMAIL=<email>`)

---

## Production Docker Compose Deployment

Launch the full 3-service stack (**PostgreSQL 16** + **FastAPI** + **React/Nginx**) from the repository root:

```powershell
Copy-Item .env.example .env   # Recommended: set a strong JWT_SECRET_KEY & optional GEMINI_API_KEY
docker compose up --build -d
docker compose ps
```

- **App URL**: `http://localhost:5173` (or `${FRONTEND_PORT}`)
- **Health Probe**: `http://localhost:8000/api/v1/health`
- **Persistence Volumes**:
  - `limitless_pgdata` $\rightarrow$ `/var/lib/postgresql/data`
  - `limitless_data` $\rightarrow$ `/app/data` (preserves uploaded FAISS vector indexes and PyTorch DKT weights across container rebuilds)
