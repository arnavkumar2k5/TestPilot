# TestPilot AI — Frontend

Next.js 16 (App Router) + React 19 + TypeScript + Tailwind CSS 4 web interface for **TestPilot AI**.

## Prerequisites

- **Node.js 24+** (`node --version`) and **npm**
- Running TestPilot AI FastAPI backend (default `http://127.0.0.1:8000`; see [Backend README](../backend/README.md))

## Environment Configuration

Create `frontend\.env.local` from `frontend\.env.example`:

```powershell
cd frontend
Copy-Item .env.example .env.local
```

Configure the backend base URL in `frontend\.env.local`:

```env
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

`src/lib/api/config.ts` strips trailing slashes from `NEXT_PUBLIC_API_BASE_URL` and falls back to `http://127.0.0.1:8000` when unset.

## Installation & Startup (Windows PowerShell)

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:3000 in your browser.

For a production build and local production server:

```powershell
npm run build
npm run start
```

## Implemented Routes

| Route | Purpose |
| --- | --- |
| `/` | Overview: unified **Explore & Generate**, **Explore Only**, and **URL-Only** workflows plus the real-data workspace dashboard (`GET /api/dashboard/summary`) |
| `/projects` | Paginated website testing projects browser |
| `/projects/[project_id]` | Project workspace showing project metadata alongside related explorations, test plans, and executions |
| `/explorations` | Paginated saved explorations list with status and `project_id` filtering |
| `/explorations/[exploration_id]` | Complete exploration evidence inspector and test-plan generation/overwrite resume |
| `/test-plans` | Paginated saved test plans list |
| `/test-plans/[plan_id]` | Saved test plan detail, Playwright test execution, and blocked/failed test regeneration |
| `/executions` | Paginated Playwright execution history with status and `project_id` filtering |
| `/executions/[execution_id]` | Persisted execution summary, step-level results, evidence metadata, and secure failure screenshot previews |

## Verification Commands

Run from `frontend/`:

```powershell
cd frontend
$tests = Get-ChildItem -Path src -Recurse -Filter "*.test.ts" | ForEach-Object { $_.FullName }
node --test --test-concurrency=4 $tests
npx tsc --noEmit
npm run lint
npm run build
```

Note: Client-side URL validation mirrors backend SSRF constraints for immediate UX feedback, while authoritative SSRF, DNS pinning, and screenshot authorization checks run on the backend.
