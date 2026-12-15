# TestPilot AI

TestPilot AI is an autonomous AI website testing platform combining read-only browser exploration (**TinyFish TinyAgent** + **Playwright DOM Inspector**), evidence-grounded test generation (**Google Gemini**), deterministic browser execution (**Playwright Chromium**), and persistent workspace history (**PostgreSQL / Neon** + **Next.js**).

## Architecture

```text
Next.js Frontend (frontend/, :3000)
        │  REST / JSON + image/png
        ▼
FastAPI Backend (backend/, :8000)
   ├── TinyFish TinyAgent     ── Read-only website exploration (public URLs only)
   ├── Playwright DOM Inspector── Same-origin explicit_dom + ARIA verification (DNS-pinned)
   ├── Google Gemini          ── Grounded TestPlan generation & failure-safe regeneration
   ├── Playwright Executor    ── Deterministic execution (up to 12 tests) + PNG screenshots
   └── SQLAlchemy / Alembic   ── Neon or local PostgreSQL persistence (+ JSON fallback)
```

## Implemented Features

- **Unified Exploration & Generation Workflows (`/`)**:
  - **Explore & Generate (Combined)**: Runs TinyFish exploration + Playwright DOM inspection, saves the exploration, and generates grounded test cases (`inspection_performed: true`). Partial generation failures still preserve the saved exploration for retry without re-running TinyFish.
  - **Explore Only**: Runs exploration + DOM inspection and saves site evidence so test plans can be generated afterward.
  - **URL-Only**: Generates proposed scenarios (`inspection_performed: false`, `execution_readiness: "proposed_only"`) from URL and scope alone without touching the target site; URL-only plans remain non-executable until grounded by an exploration.
- **Read-Only DOM Grounding & Safety**:
  - SSRF/DNS validation blocks private, loopback, link-local, internal suffixes, and embedded credentials.
  - Best-effort read-only Playwright DOM inspection extracts verified `explicit_dom` elements and ARIA heading names with Chromium host-resolver pinning and request/WebSocket blocking.
- **Deterministic Playwright Execution & Failure Screenshots**:
  - Executes up to 12 eligible `deterministic_executable` tests per run, tracks step-by-step assertions, distinguishes website failures from automation errors/blocks, captures PNG failure screenshots, and serves screenshots securely through `GET /api/executions/{execution_id}/evidence/{evidence_id}/content`.
  - Updates `verification_status` (`passed` / `failed`) only when assertions actually run to completion.
- **Failure-Safe Blocked-Test Regeneration (`/test-plans/[plan_id]`)**:
  - Repairs blocked, failed, error, or manual-review test cases in `evidence_only` or `gemini_assisted` mode while preserving passing tests, semantic test intent, and optimistic CAS concurrency checks.
- **Workspace Dashboard, Browsing & History**:
  - Real-data Overview dashboard (`GET /api/dashboard/summary`), Projects workspace (`/projects`, `/projects/[project_id]`), Saved Explorations & Resume (`/explorations`, `/explorations/[exploration_id]`), Saved Test Plans (`/test-plans`, `/test-plans/[plan_id]`), and Execution History & Detail (`/executions`, `/executions/[execution_id]`).

## Prerequisites

- **Python 3.13** (`python --version`)
- **Node.js 24+** (`node --version`) and **npm** (used for Next.js 16 and native TypeScript `node --test` test execution)
- **Playwright Chromium** browser binary (installed via `playwright install chromium`)
- **PostgreSQL** database: **Neon PostgreSQL** (recommended) or local **PostgreSQL 15+ / 18**
- **Google Gemini API key** (`GEMINI_API_KEY`)
- **TinyFish API key** (`TINYFISH_API_KEY`)

> **PostgreSQL note:** Projects, global saved explorations, test-plan browsing, execution history, dashboard metrics, blocked-test regeneration by UUID, and persisted failure screenshot delivery require `DATABASE_URL`. When `DATABASE_URL` is unset, `POST /api/explorations/run`, `POST /api/tests/generate-from-exploration`, and `POST /api/tests/execute` can still fall back to local JSON files under `backend/data/`, while database read/history/screenshot endpoints return HTTP `503`.

## Fresh-Clone Setup (Windows PowerShell)

### 1. Backend Setup

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
Copy-Item .env.example .env
```

Edit `backend\.env` with your local credentials (never commit `.env`):

```env
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require
GEMINI_API_KEY=your_gemini_api_key_here
TINYFISH_API_KEY=your_tinyfish_api_key_here
FRONTEND_URL=http://localhost:3000
```

#### Database Configuration (Neon PostgreSQL or Local PostgreSQL)

- **Neon PostgreSQL (recommended):** Create a project/database in Neon, copy its pooled or direct connection string into `DATABASE_URL` in `backend\.env` (include `?sslmode=require`). `backend/app/db/session.py` automatically normalizes `postgresql://` or `postgres://` URLs to `postgresql+psycopg://`.
- **Local PostgreSQL:** Start PostgreSQL on port `5432`, create the `testpilot_ai` database, and set `DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/testpilot_ai`.

Run Alembic schema migrations from `backend/` with the virtual environment activated:

```powershell
alembic upgrade head
```

### 2. Frontend Setup

Open a second PowerShell terminal at the repository root:

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
```

Confirm `frontend\.env.local` points to the backend URL:

```env
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

## Running the Application (Two Terminals)

**Terminal 1 — Backend API (`http://127.0.0.1:8000`):**

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python run.py
```

`run.py` configures Windows `ProactorEventLoop` so Playwright subprocesses work with Uvicorn reload. Interactive OpenAPI docs are available at http://127.0.0.1:8000/docs.

**Terminal 2 — Frontend Web App (`http://localhost:3000`):**

```powershell
cd frontend
npm run dev
```

Open http://localhost:3000 in your browser.

## End-to-End User Workflow

1. **Check Connectivity:** Confirm the topbar health indicator on `http://localhost:3000` shows API Online and Database Configured.
2. **Explore & Generate Tests:** On **Overview (`/`)**, select **Explore & Generate** (or **Explore Only** / **URL-Only**), enter a public `http://` or `https://` website URL and testing scope, and submit.
3. **Inspect Evidence & Generated Cases:** Review discovered pages, verified DOM elements, and generated `TestCase` items. You can also reopen any saved exploration later at `/explorations/[exploration_id]` to generate a plan without re-running TinyFish.
4. **Execute Tests & View Failure Screenshots:** Select up to 12 `deterministic_executable` test cases and run them in Playwright. Failed/runtime-blocked tests capture PNG screenshots displayed inline in execution results and on `/executions/[execution_id]`.
5. **Regenerate Blocked/Failed Tests:** Open a saved test plan at `/test-plans/[plan_id]` to safely regenerate blocked, failed, or manual-review test cases using saved exploration evidence.
6. **Review Dashboard, Projects & History:** Monitor global KPIs and recent runs on `/`, grouped websites on `/projects`, saved explorations on `/explorations`, saved plans on `/test-plans`, and persisted execution logs on `/executions`.

## Verification Commands

**Backend (from `backend/` with `venv` activated — mocks TinyFish and Gemini, uses isolated temp DB unless `TEST_DATABASE_URL` is set):**

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m unittest discover -s tests -v
python -m compileall -q app tests
```

**Frontend (from `frontend/`):**

```powershell
cd frontend
$tests = Get-ChildItem -Path src -Recurse -Filter "*.test.ts" | ForEach-Object { $_.FullName }
node --test --test-concurrency=4 $tests
npx tsc --noEmit
npm run lint
npm run build
```

## Documentation

- [Backend Documentation](backend/README.md) — API endpoints, environment variables, migrations, SSRF/DNS protections, and legacy JSON import.
- [Frontend Documentation](frontend/README.md) — Next.js routes, environment config, and frontend verification commands.
