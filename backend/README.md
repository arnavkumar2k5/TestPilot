# TestPilot AI — Backend

FastAPI backend for **TestPilot AI**, an autonomous website testing platform combining read-only website exploration (**TinyFish TinyAgent** + **Playwright DOM Inspector**), evidence-grounded test generation (**Google Gemini**), deterministic execution (**Playwright Chromium**), and persistent storage (**PostgreSQL / Neon** + SQLAlchemy 2.0 + Alembic).

> **Verification Distinction:**
> - `POST /api/tests/generate` generates AI-proposed test scenarios from the URL and scope alone (`inspection_performed: false`, `status: "proposed"`).
> - `POST /api/explorations/run` runs a **read-only** TinyFish exploration followed by best-effort read-only Playwright DOM inspection (`inspect_exploration_dom`) and returns factual discovered site data (`inspection_performed: true`).
> - `POST /api/tests/inspect-and-generate` runs TinyFish exploration + Playwright DOM inspection first, persists the exploration, and feeds those grounded facts into Gemini (`inspection_performed: true`, `status: "proposed"` — elements were discovered, not yet executed by Playwright).

## Project Structure

```text
backend/
├── alembic/
│   ├── env.py                        # Dynamic DATABASE_URL Alembic runner
│   ├── script.py.mako
│   └── versions/
│       └── 20261210_0001_initial_schema.py
├── alembic.ini
├── app/
│   ├── __init__.py
│   ├── config.py                     # Environment & .env settings (Settings / get_settings)
│   ├── main.py                       # FastAPI app, CORS, structured logging, and routes
│   ├── runtime.py                    # Windows ProactorEventLoop helpers for Playwright
│   ├── db/
│   │   ├── __init__.py
│   │   ├── base.py                   # SQLAlchemy 2.0 DeclarativeBase & JSONB type
│   │   ├── models.py                 # Project, Exploration, TestPlan, Execution, Step, Evidence
│   │   ├── session.py                # Engine cache & FastAPI get_db / get_db_optional
│   │   ├── repository.py             # Transactional persistence, aggregates, CAS updates, scoped queries
│   │   └── import_legacy_json.py     # Idempotent legacy JSON importer CLI
│   ├── schemas/
│   │   ├── __init__.py               # Combined schemas incl. InspectAndGenerateResponse
│   │   ├── exploration.py            # WebsiteExploration, PageInfo, provenance & DOM schemas
│   │   ├── persistence.py            # Dashboard, paginated, and detailed read response schemas
│   │   └── test.py                   # TestCase, TestPlan, ExecutionSummary, regeneration + SSRF/DNS validation
│   └── services/
│       ├── __init__.py
│       ├── dom_inspector.py          # DNS-pinned best-effort read-only Playwright DOM & ARIA inspector
│       ├── exploration_store.py      # Local JSON exploration store (fallback & legacy compatibility)
│       ├── test_plan_store.py        # Local JSON test plan store with advisory file locking
│       ├── gemini.py                 # Async Google Gemini generation & constrained regeneration service
│       ├── step_grounding.py         # Evidence grounding, readiness, intent preservation & step compiler
│       ├── playwright_executor.py    # Deterministic Playwright runner + failure screenshot capture
│       └── tinyfish.py               # Async TinyFish TinyAgent read-only exploration service
├── tests/
│   ├── __init__.py
│   ├── test_api_and_services.py
│   ├── test_dashboard_summary_api.py
│   ├── test_phase4_execution.py
│   ├── test_phase43_generation.py
│   ├── test_phase431_headings.py
│   ├── test_phase432_headings.py
│   ├── test_phase433_elements.py
│   ├── test_phase44_database.py
│   ├── test_phase451_reliability.py
│   ├── test_phase452_dom_inspector.py
│   ├── test_phase453_grounding_regeneration.py
│   ├── test_step51_explorations_api.py
│   └── test_step92_evidence_content.py
├── .env.example                      # Environment template
├── .gitignore
├── README.md
├── requirements.txt
└── run.py                            # Windows-safe Uvicorn launcher
```

## Exploration & DOM Inspection Workflow

When `POST /api/explorations/run` or `POST /api/tests/inspect-and-generate` runs:

1. **URL & SSRF validation** verifies public `http://` / `https://` targets and performs DNS checks (`verify_public_dns_resolution`).
2. **TinyFish TinyAgent** (`app/services/tinyfish.py`) calls `POST {TINYFISH_BASE_URL}/v1/automation/run` with `X-API-Key: <TINYFISH_API_KEY>` in read-only mode across up to `MAX_EXPLORED_PAGES` (default **3** pages).
   - Never submits forms, enters credentials, or executes destructive actions.
   - Timeouts return HTTP `504` without blind retries so metered TinyFish credits are never spent twice.
   - If exploration succeeds inside `inspect-and-generate` and downstream Gemini generation fails, the response returns `success: false` alongside the preserved `exploration_id` and `exploration`.
3. **Playwright DOM Inspector** (`app/services/dom_inspector.py`, enabled via `PLAYWRIGHT_DOM_INSPECTION_ENABLED=true`) visits only the pre-approved same-origin URLs from `exploration.url` and `exploration.pages[*].url` using Chromium host-resolver IP pinning, strict GET/HEAD asset allowlisting, WebSocket blocking, and fail-closed `response.server_addr()` verification to enrich `explicit_dom` element and ARIA heading evidence (`dom_inspection_status`).

## Prerequisites & Fresh Installation (Windows PowerShell)

- **Python 3.13**
- **PostgreSQL**: **Neon PostgreSQL** (recommended) or local **PostgreSQL 15+ / 18**
- **Google Gemini API key** (`GEMINI_API_KEY`)
- **TinyFish API key** (`TINYFISH_API_KEY`)

Create a fresh virtual environment, install dependencies, and install Chromium for Playwright:

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
```

> If PowerShell blocks script activation, run:
> `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`

## Configuration

Create `backend\.env` from the template:

```powershell
Copy-Item .env.example .env
```

Edit `backend\.env` (never commit `.env`):

```env
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require
DATABASE_ECHO=false
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_TIMEOUT_SECONDS=60
TINYFISH_API_KEY=your_tinyfish_api_key_here
TINYFISH_BASE_URL=https://agent.tinyfish.ai
TINYFISH_TIMEOUT_SECONDS=180
MAX_EXPLORED_PAGES=3
PLAYWRIGHT_HEADLESS=true
PLAYWRIGHT_TIMEOUT_MS=10000
FRONTEND_URL=http://localhost:3000
```

| Variable | Description | Default | Valid Range / Values |
| --- | --- | --- | --- |
| `DATABASE_URL` | PostgreSQL connection URL (`postgresql+psycopg://...`, `postgresql://...`, or `sqlite://...`) | *(empty)* | Required for DB persistence & read APIs |
| `DATABASE_ECHO` | Enable SQLAlchemy SQL statement echo | `false` | `true` / `false` |
| `GEMINI_API_KEY` | Google Gemini API key (server-side only) | *(empty)* | Required for test generation & `gemini_assisted` regeneration |
| `GEMINI_MODEL` | Gemini model ID | `gemini-3.5-flash-lite` | Non-empty string |
| `GEMINI_TIMEOUT_SECONDS` | Gemini generation request timeout (seconds) | `60` | `1`–`300` |
| `TINYFISH_API_KEY` | TinyFish TinyAgent API key (server-side only) | *(empty)* | Required for live exploration |
| `TINYFISH_BASE_URL` | TinyFish API base URL | `https://agent.tinyfish.ai` | `http://` or `https://` URL |
| `TINYFISH_TIMEOUT_SECONDS` | TinyFish exploration request timeout (seconds) | `180` | `5`–`600` |
| `MAX_EXPLORED_PAGES` | Maximum pages to inspect per exploration | `3` | `1`–`20` |
| `EXPLORATION_STORE_DIR` | Local JSON folder for fallback exploration persistence | `backend/data/explorations` | Directory path |
| `TEST_PLAN_STORE_DIR` | Local JSON folder for fallback test plan persistence | `backend/data/test_plans` | Directory path |
| `EXECUTION_ARTIFACTS_DIR` | Root directory for Playwright failure screenshot PNGs | `backend/data/executions` | Directory path |
| `PLAYWRIGHT_HEADLESS` | Run headless Chromium | `true` | `true` / `false` |
| `PLAYWRIGHT_TIMEOUT_MS` | Per-action/navigation Playwright execution timeout (ms) | `10000` | `1000`–`60000` |
| `PLAYWRIGHT_DOM_INSPECTION_ENABLED` | Enable read-only Playwright DOM inspection after TinyFish | `true` | `true` / `false` |
| `DOM_INSPECTION_PAGE_TIMEOUT_MS` | Per-page timeout for DOM inspection (ms) | `8000` | `1000`–`30000` |
| `DOM_INSPECTION_TOTAL_TIMEOUT_SECONDS` | Total budget for DOM inspection across pages (seconds) | `30.0` | `2.0`–`120.0` |
| `FRONTEND_URL` | Allowed frontend origin for CORS | `http://localhost:3000` | Origin URL |

## PostgreSQL Setup & Migrations

### Option A — Neon PostgreSQL (Recommended)

1. Create a database in [Neon](https://neon.tech) and copy its connection string (with `?sslmode=require`).
2. Set `DATABASE_URL` in `backend\.env`. (`app/db/session.py` automatically normalizes `postgres://` and `postgresql://` prefixes to `postgresql+psycopg://`.)

### Option B — Local PostgreSQL (Windows)

1. Ensure PostgreSQL 15+ (or 18) is running on port `5432`.
2. Create the database:
   ```powershell
   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -c "CREATE DATABASE testpilot_ai;"
   ```
3. Set `DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/testpilot_ai` in `backend\.env`.

### Run Alembic Migrations

Run schema migrations from `backend/`:

```powershell
cd backend
.\venv\Scripts\Activate.ps1
alembic upgrade head
```

Useful migration checks:

```powershell
alembic current
alembic downgrade base
```

### Importing Legacy JSON Records (Optional)

Valid legacy JSON files in `backend/data/explorations/` and `backend/data/test_plans/` can be imported idempotently into PostgreSQL:

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m app.db.import_legacy_json --dry-run
python -m app.db.import_legacy_json
```

## Running the Server (Windows PowerShell)

On Windows, Playwright requires `ProactorEventLoop` for subprocess transport (`uvicorn --reload` defaults to `SelectorEventLoop` when reload is enabled). Start the server with `run.py` or explicitly pass `--loop app.runtime:create_proactor_event_loop`:

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python run.py
# or:
uvicorn app.main:app --reload --loop app.runtime:create_proactor_event_loop --port 8000
# or without reload:
uvicorn app.main:app --port 8000
```

Interactive API docs:
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

## API Endpoints

### General, Health & Dashboard
- `GET /` — API welcome message and metadata.
- `GET /health` — Health check (`database_configured`, `gemini_configured`, `gemini_model`, `tinyfish_configured`).
- `GET /api/dashboard/summary` — Global SQL aggregates (`total_projects`, `total_explorations`, `total_test_plans`, `total_test_cases`, `total_executions`, `execution_runs_by_status`, `test_case_outcomes`) and 5 most recent explorations/executions. Requires PostgreSQL (`503` if unavailable).

### Exploration, Generation, Regeneration & Execution (Write)
- `POST /api/tests/generate` — Generates 5–8 URL-only proposed `TestCase` items (`inspection_performed: false`) and persists when `DATABASE_URL` is configured.
- `POST /api/explorations/run` — Runs read-only TinyFish exploration + Playwright DOM inspection (`inspect_exploration_dom`), persists exploration/project/evidence records, and returns `WebsiteExploration`.
- `POST /api/tests/inspect-and-generate` — Runs TinyFish exploration + Playwright DOM inspection, persists the exploration, generates grounded Gemini `TestPlan`, and returns `InspectAndGenerateResponse` (`exploration_id`, `test_plan_id`, `exploration`, `test_plan`, `error`). Preserves the saved exploration if Gemini generation fails.
- `POST /api/tests/generate-from-exploration` — Generates grounded Gemini test cases from an existing `exploration_id` without re-calling TinyFish.
- `POST /api/tests/regenerate-blocked` — Safely repairs/regenerates blocked, failed, error, or targeted test cases on a saved plan (`test_plan_id` UUID in PostgreSQL mode; `mode`: `"evidence_only"` or `"gemini_assisted"`) while preserving passing tests, semantic intent, and optimistic CAS concurrency.
- `POST /api/tests/execute` — Runs up to 12 selected `deterministic_executable` tests in Playwright, captures failure screenshot PNGs under `EXECUTION_ARTIFACTS_DIR`, persists execution/step/evidence rows in PostgreSQL (or updates verification statuses in JSON fallback), and returns `ExecutionSummary`.

### Projects, Explorations, Test Plans, Executions & Screenshots (Read)
All read APIs below require PostgreSQL (`DATABASE_URL`):
- `GET /api/projects?limit=20&offset=0` — Paginated list of website testing projects.
- `GET /api/projects/{project_id}` — Single project summary/detail (`UUID`).
- `GET /api/projects/{project_id}/explorations?limit=20&offset=0` — Paginated explorations for a project.
- `GET /api/explorations?project_id=&status=&limit=20&offset=0` — Global paginated explorations list with optional `project_id` UUID and `status` filters.
- `GET /api/explorations/{exploration_id}` — Full stored exploration (`exp_...` or `UUID`).
- `GET /api/test-plans?project_id=&exploration_id=&limit=20&offset=0` — Paginated list of saved test plans.
- `GET /api/test-plans/{plan_id}` — Full saved test plan (`UUID` or `exp_...`).
- `GET /api/executions?project_id=&exploration_id=&status=&limit=20&offset=0` — Paginated execution history runs.
- `GET /api/executions/{execution_id}` — Detailed execution summary, ordered step results, and `EvidenceMetadataItem[]` (`exec_...` or `UUID`).
- `GET /api/executions/{execution_id}/evidence/{evidence_id}/content` — Securely serves `failure_screenshot` (`image/png`) bytes scoped to the requested execution and confined inside `EXECUTION_ARTIFACTS_DIR` (rejects traversal/symlinks with `404`; returns `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`).

## URL Validation & SSRF Protections

`WebsiteRequest` validates URLs and enforces SSRF protections before calling TinyFish, Playwright DOM Inspector, or Gemini:
- Allows only `http://` and `https://` without embedded credentials or backslashes
- Rejects `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.intranet`, `*.corp`, `*.home`, `*.lan`, `*.arpa`, and single-label hostnames
- Rejects loopback, private, link-local (`169.254.169.254`), multicast, reserved, unspecified, shorthand IPv4, and IPv4-mapped IPv6 addresses
- Performs non-blocking DNS resolution (`verify_public_dns_resolution`) prior to TinyFish calls and pins resolved public IPs in Playwright Chromium
- Disables automatic HTTP redirects on TinyFish calls so `X-API-Key` is never forwarded, and blocks redirects/WebSockets/XHR/fetch/subframes inside the DOM inspector

## Error Handling

| HTTP Status | Meaning |
| --- | --- |
| `402` | TinyFish account has insufficient credits (`INSUFFICIENT_CREDITS`) |
| `404` | Requested project, exploration, test plan, execution, or screenshot artifact not found |
| `409` | Concurrent modification / duplicate in-flight exploration or plan regeneration conflict |
| `422` | Invalid request payload, malformed ID/UUID, disallowed URL, or SSRF/private DNS target |
| `429` | Upstream TinyFish or Gemini rate limit exceeded |
| `502` | Upstream invalid API key, inaccessible target website, failed run, or malformed structured output |
| `503` | Missing API keys, PostgreSQL unconfigured/unavailable, or upstream service unavailable |
| `504` | Exploration or generation timed out |

## Verification & Automated Tests

Run from `backend/` with `venv` activated (tests mock TinyFish and Gemini so **zero** paid credits are spent, and default to isolated temporary SQLite databases unless `TEST_DATABASE_URL` is set):

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python -m unittest discover -s tests -v
python -m compileall -q app tests
```

Optional: run DB tests against a dedicated PostgreSQL test database:

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/testpilot_test"
python -m unittest tests.test_phase44_database -v
```
