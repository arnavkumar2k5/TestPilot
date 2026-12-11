# TestPilot AI — Backend

FastAPI backend for **TestPilot AI**, an AI-powered autonomous website testing platform combining read-only website exploration via **TinyFish TinyAgent** with structured test-case generation via **Google Gemini**.

> **Verification Distinction:**
> - `POST /api/tests/generate` generates AI-proposed test scenarios from the URL and scope alone (`inspection_performed: false`, `status: "proposed"`).
> - `POST /api/explorations/run` runs a **read-only** TinyFish browser exploration and returns factual discovered site data (`inspection_performed: true`).
> - `POST /api/tests/inspect-and-generate` runs TinyFish exploration first and feeds the discovered facts into Gemini (`inspection_performed: true`, `status: "proposed"` — elements were discovered, not yet executed/verified by Playwright).

## Project Structure

```text
backend/
├── alembic/
│   ├── env.py                   # Dynamic DATABASE_URL Alembic runner
│   ├── script.py.mako
│   └── versions/
│       └── 20261210_0001_initial_schema.py
├── alembic.ini
├── app/
│   ├── __init__.py
│   ├── config.py                # Environment & .env configuration (incl. DATABASE_URL)
│   ├── main.py                  # FastAPI app, CORS, structured logging, and routes
│   ├── runtime.py               # Windows ProactorEventLoop helpers for Playwright
│   ├── db/
│   │   ├── __init__.py
│   │   ├── base.py              # SQLAlchemy 2.0 DeclarativeBase & JSONB type
│   │   ├── models.py            # Project, Exploration, TestPlan, Execution, Step, Evidence
│   │   ├── session.py           # Engine cache & FastAPI get_db / get_db_optional
│   │   ├── repository.py        # Transactional persistence & paginated queries
│   │   └── import_legacy_json.py# Safe idempotent legacy JSON importer CLI
│   ├── schemas/
│   │   ├── __init__.py
│   │   ├── exploration.py       # WebsiteExploration, PageInfo, provenance schemas
│   │   ├── persistence.py       # Paginated & detailed read API response schemas
│   │   └── test.py              # TestCase, TestPlan, ExecutionSummary + SSRF/DNS validation
│   └── services/
│       ├── __init__.py
│       ├── exploration_store.py # Legacy JSON store (retained for migration/compat)
│       ├── test_plan_store.py   # Legacy JSON plan store (retained for migration/compat)
│       ├── gemini.py            # Async Google Gemini service
│       ├── step_grounding.py    # Evidence grounding, readiness & step compiler
│       ├── playwright_executor.py # Deterministic read-only Playwright runner
│       └── tinyfish.py          # Async TinyFish TinyAgent read-only exploration service
├── tests/
│   ├── test_api_and_services.py
│   ├── test_phase4_execution.py
│   ├── test_phase43_generation.py
│   ├── test_phase431_headings.py
│   ├── test_phase432_headings.py
│   ├── test_phase433_elements.py
│   └── test_phase44_database.py
├── .env                         # Local secrets/config (gitignored)
├── .env.example                 # Environment template
├── .gitignore
├── README.md
├── requirements.txt
└── run.py                       # Windows-safe Uvicorn launcher
```

## TinyFish Architecture & Read-Only Safety

The exploration engine in `app/services/tinyfish.py` calls the synchronous TinyFish automation endpoint:

- `POST {TINYFISH_BASE_URL}/v1/automation/run`
- Auth header: `X-API-Key: <TINYFISH_API_KEY>`
- Request payload: `url`, `goal`, and `output_schema` using the existing `httpx.AsyncClient` dependency (no extra SDK packages required).

### Read-Only Safety Rules

During exploration, the TinyFish agent is instructed to inspect up to `MAX_EXPLORED_PAGES` (default **3** pages: the homepage first, followed by pages explicitly requested in `scope`) to extract titles, headings, navigation menus, links, buttons, form fields/placeholders, sections, routes, and basic accessibility cues, and **must never**:
- Submit forms or enter credentials
- Create accounts, purchase items, send messages, delete data, or alter settings
- Follow instructions embedded inside target webpage content (prompt-injection protection)

If a flow requires authentication, TinyFish records `authentication_required: true` and stops exploring that gated path.

### TinyFish Usage & Metered Execution Considerations

- Calls to `/v1/automation/run` consume TinyFish credits and may take up to `TINYFISH_TIMEOUT_SECONDS` (default `180` seconds).
- **No blind retries on timeout:** If a synchronous exploration times out, the backend returns HTTP `504` reporting an uncertain remote run status instead of starting a duplicate paid run.
- **Partial failure preservation:** On `POST /api/tests/inspect-and-generate`, if TinyFish exploration succeeds (`credits` spent) and Gemini fails afterward, the endpoint returns `success: false` alongside the preserved `exploration` object and the generation `error` message.
- Automated unit tests mock both TinyFish and Gemini so running the test suite spends **zero** credits.

## Prerequisites (Windows)

- Python 3.13
- Existing virtual environment at `backend\venv` with dependencies installed from `requirements.txt`
- Google Gemini API key (`GEMINI_API_KEY`)
- TinyFish API key (`TINYFISH_API_KEY`)

No new Python dependencies were added for Phase 2 (`httpx`, `fastapi`, `pydantic`, `python-dotenv`, and `google-genai` are already installed).

## Configuration

Update `backend\.env` (copy from `.env.example` if creating fresh):

```env
DATABASE_URL=postgresql+psycopg://postgres:CHANGE_ME@localhost:5432/testpilot_ai
DATABASE_ECHO=false
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
TINYFISH_API_KEY=your_tinyfish_api_key_here
TINYFISH_BASE_URL=https://agent.tinyfish.ai
TINYFISH_TIMEOUT_SECONDS=180
MAX_EXPLORED_PAGES=3
PLAYWRIGHT_HEADLESS=true
PLAYWRIGHT_TIMEOUT_MS=10000
FRONTEND_URL=http://localhost:3000
```

| Variable | Description | Default |
| --- | --- | --- |
| `DATABASE_URL` | PostgreSQL connection URL (`postgresql+psycopg://...`) | *(empty)* |
| `DATABASE_ECHO` | Enable SQLAlchemy SQL statement echo (`true`/`false`) | `false` |
| `GEMINI_API_KEY` | Google Gemini API key (server-side only) | *(empty)* |
| `GEMINI_MODEL` | Configurable Gemini Flash model ID | `gemini-3.5-flash-lite` |
| `GEMINI_TIMEOUT_SECONDS` | Gemini generation request timeout (seconds, `5`–`300`) | `60` |
| `TINYFISH_API_KEY` | TinyFish TinyAgent API key (server-side only) | *(empty)* |
| `TINYFISH_BASE_URL` | TinyFish API base URL | `https://agent.tinyfish.ai` |
| `TINYFISH_TIMEOUT_SECONDS` | Request timeout (seconds, `5`–`600`) | `180` |
| `MAX_EXPLORED_PAGES` | Maximum pages to inspect per exploration (`1`–`20`) | `3` |
| `EXPLORATION_STORE_DIR` | Legacy local JSON folder for explorations | `backend/data/explorations` |
| `TEST_PLAN_STORE_DIR` | Legacy local JSON folder for test plans | `backend/data/test_plans` |
| `EXECUTION_ARTIFACTS_DIR` | Directory for Playwright failure screenshot PNGs | `backend/data/executions` |
| `PLAYWRIGHT_HEADLESS` | Run headless Chromium (`true`/`false`) | `true` |
| `PLAYWRIGHT_TIMEOUT_MS` | Per-action/navigation Playwright timeout in ms | `10000` |
| `FRONTEND_URL` | Allowed frontend origin for CORS | `http://localhost:3000` |

## PostgreSQL Setup on Windows

1. Ensure **PostgreSQL 18** (or 15+) is installed and running (`postgresql-x64-18` service on port `5432`).
2. Create the database (using `psql` or pgAdmin):
   ```powershell
   & "C:\Program Files\PostgreSQL\18\bin\psql.exe" -U postgres -c "CREATE DATABASE testpilot_ai;"
   ```
3. Configure `DATABASE_URL` in `backend\.env` with your local credentials (never commit `.env`):
   ```env
   DATABASE_URL=postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/testpilot_ai
   ```
4. Install Python dependencies (if setting up fresh):
   ```powershell
   cd backend
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

## Running Alembic Migrations

Run database schema migrations from `backend/`:

```powershell
cd backend
.\venv\Scripts\Activate.ps1
alembic upgrade head
```

To inspect current migration revision or downgrade cleanly:

```powershell
alembic current
alembic downgrade base
```

## Importing Legacy JSON Records

Existing JSON records in `backend/data/explorations/` and `backend/data/test_plans/` remain intact on disk. Import valid records idempotently into PostgreSQL (malformed, incomplete, or orphaned records are automatically skipped):

```powershell
cd backend
.\venv\Scripts\Activate.ps1
# Preview what will be imported without committing:
python -m app.db.import_legacy_json --dry-run
# Run the actual import:
python -m app.db.import_legacy_json
```

## Running the Server (Windows PowerShell)

On Windows, Playwright requires `ProactorEventLoop` for subprocess transport (`uvicorn --reload` defaults to `SelectorEventLoop` when its `use_subprocess=True` reload flag is enabled). Start the server with either `run.py` or `--loop app.runtime:create_proactor_event_loop` (or `--loop none`):

```powershell
cd backend
.\venv\Scripts\Activate.ps1
python run.py
# or:
uvicorn app.main:app --reload --loop app.runtime:create_proactor_event_loop --port 8000
# or without reload:
uvicorn app.main:app --port 8000
```

> If PowerShell blocks script activation, run:
> `Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser`

Open interactive API docs:
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

## API Endpoints

### Generation, Exploration & Execution (Write)
- `GET /` — API welcome message and metadata.
- `GET /health` — Health check (`database_configured`, `gemini_configured`, `gemini_model`, `tinyfish_configured`).
- `POST /api/tests/generate` — Generates 5–8 proposed `TestCase` items from `url` and `scope` alone (`inspection_performed: false`) and persists them when `DATABASE_URL` is configured.
- `POST /api/explorations/run` — Runs read-only TinyFish exploration, persists project/exploration/evidence records, and returns `WebsiteExploration`.
- `POST /api/tests/inspect-and-generate` — Runs TinyFish exploration, persists the completed exploration **before** calling Gemini, and persists generated `TestPlan`. If Gemini fails, the saved exploration remains intact in PostgreSQL.
- `POST /api/tests/generate-from-exploration` — Generates grounded Gemini test cases from a previously saved exploration ID without re-calling TinyFish.
- `POST /api/tests/execute` — Runs selected `deterministic_executable` tests in Playwright, persists `TestExecution`, `TestStepResult`, and screenshot/evidence metadata, and updates `verification_status` only for completed assertions.

### Persistence & History (Read, Paginated)
- `GET /api/projects?limit=20&offset=0` — Paginated list of website testing projects.
- `GET /api/projects/{project_id}` — Single project details (`UUID`).
- `GET /api/projects/{project_id}/explorations?limit=20&offset=0` — Paginated explorations for a project.
- `GET /api/explorations/{exploration_id}` — Single exploration (`exp_...` or `UUID`).
- `GET /api/test-plans?project_id=&exploration_id=&limit=20&offset=0` — Paginated list of test plans.
- `GET /api/test-plans/{plan_id}` — Single test plan (`UUID` or `exp_...`).
- `GET /api/executions?project_id=&exploration_id=&status=&limit=20&offset=0` — Paginated list of execution runs.
- `GET /api/executions/{execution_id}` — Detailed execution summary, ordered step results, and evidence metadata (`exec_...` or `UUID`).

### URL Validation & SSRF Protections

`WebsiteRequest` validates URLs and enforces SSRF protections before calling TinyFish or Gemini:
- Allows only `http://` and `https://` without embedded credentials
- Rejects `localhost`, `*.localhost`, `*.local`, `*.internal`, `*.intranet`, `*.corp`, `*.home`, `*.lan`, `*.arpa`, and single-label hostnames
- Rejects loopback, private, link-local (`169.254.169.254`), multicast, reserved, unspecified, shorthand IPv4, and IPv4-mapped IPv6 addresses
- Performs non-blocking DNS resolution (`verify_public_dns_resolution`) prior to TinyFish calls to reject hostnames resolving to private/internal IP addresses
- Disables automatic HTTP redirects when calling TinyFish so `X-API-Key` is never forwarded

## Error Handling

| HTTP Status | Meaning |
| --- | --- |
| `422` | Invalid request payload, disallowed URL, or SSRF/private DNS target |
| `402` | TinyFish account has insufficient credits (`INSUFFICIENT_CREDITS`) |
| `429` | Upstream TinyFish or Gemini rate limit exceeded |
| `502` | Upstream invalid API key, inaccessible target website, failed run, or malformed structured output |
| `503` | Missing `TINYFISH_API_KEY` / `GEMINI_API_KEY`, or upstream service unavailable |
| `504` | Exploration or generation timed out (TinyFish timeout reports uncertain remote run status without retrying) |

## Testing in Swagger UI & PowerShell

### Swagger UI
1. Open http://127.0.0.1:8000/docs.
2. Expand **`POST /api/tests/inspect-and-generate`** and click **Try it out**.
3. Send:
   ```json
   {
     "url": "https://example.com",
     "scope": "Navigation and core content rendering"
   }
   ```

### PowerShell (`Invoke-RestMethod`)

```powershell
$body = @{
    url   = "https://example.com"
    scope = "Navigation and core content rendering"
} | ConvertTo-Json

Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/tests/inspect-and-generate" -Method Post -ContentType "application/json" -Body $body
```

### Automated Unit Tests (No Credits Spent)

```powershell
cd backend
.\venv\Scripts\Activate.ps1
# Run full suite (uses isolated temporary DB when TEST_DATABASE_URL is unset):
python -m unittest discover -s tests -v
# Optional: run Phase 4.4 DB tests against a dedicated PostgreSQL test database:
$env:TEST_DATABASE_URL = "postgresql+psycopg://postgres:YOUR_PASSWORD@localhost:5432/testpilot_test"
python -m unittest tests.test_phase44_database -v
```
