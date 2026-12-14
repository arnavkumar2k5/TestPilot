"""Phase 4.4 tests for SQLAlchemy 2.0 PostgreSQL models, Alembic migrations, repository layer, read APIs, and legacy JSON import."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.import_legacy_json import import_legacy_json_records  # noqa: E402
from app.db.models import (  # noqa: E402
    EvidenceRecord,
    ExplorationRecord,
    Project,
    TestExecutionRecord,
    TestPlanRecord,
    TestStepResultRecord,
)
from app.db.repository import PersistenceRepository, RecordNotFoundError  # noqa: E402
from app.db.session import get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    ButtonInfo,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import ExecutionSummary, TestCase, TestPlan  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _public_resolve(_hostname: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def _tinyfish_envelope(url: str = "https://the-internet.herokuapp.com/") -> dict:
    return {
        "run_id": "run_pg_001",
        "status": "COMPLETED",
        "num_of_steps": 6,
        "result": {
            "target_accessible": True,
            "title": "The Internet",
            "description": "Demo testing sandbox",
            "exploration_summary": "Inspected homepage and checkboxes.",
            "authentication_required": False,
            "pages": [
                {
                    "url": url,
                    "title": "The Internet",
                    "headings": ["Welcome to the-internet"],
                    "heading_items": [{"text": "Welcome to the-internet", "tag": "h1"}],
                    "links": [{"text": "Checkboxes", "url": "/checkboxes", "link_type": "internal"}],
                },
                {
                    "url": f"{url.rstrip('/')}/checkboxes",
                    "title": "The Internet",
                    "headings": ["Checkboxes"],
                    "heading_items": [{"text": "Checkboxes", "tag": "h3"}],
                    "interactive_elements": ["checkbox 1 (unchecked)", "checkbox 2 (checked)"],
                },
            ],
            "navigation": [{"text": "Checkboxes", "url": "/checkboxes", "link_type": "internal"}],
            "links": [{"text": "Checkboxes", "url": "/checkboxes", "link_type": "internal"}],
        },
    }


def _mock_httpx(response: httpx.Response):
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    return client


def _gemini_exploration_payload(url: str = "https://the-internet.herokuapp.com/") -> dict:
    return {
        "summary": "Generated proposed test cases grounded in homepage and checkboxes.",
        "test_cases": [
            {
                "test_id": "TC-001",
                "title": "Navigate from homepage to Checkboxes page",
                "description": "Click the Checkboxes link from homepage and verify destination URL.",
                "page_url": url,
                "category": "navigation",
                "priority": "high",
                "preconditions": [],
                "steps": [
                    f"Open {url}",
                    "Click 'Checkboxes' link",
                    f"Verify current URL is {url.rstrip('/')}/checkboxes",
                ],
                "expected_result": f"Navigates cleanly to {url.rstrip('/')}/checkboxes.",
                "locator_hints": ["a[href='/checkboxes']"],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
                "referenced_elements": ["Checkboxes", "/checkboxes"],
                "verification_instructions": "Click link and verify URL.",
                "assumptions": [],
            },
            {
                "test_id": "TC-002",
                "title": "Review checkboxes manually",
                "description": "Checkboxes state requires manual confirmation if order unknown.",
                "page_url": f"{url.rstrip('/')}/checkboxes",
                "category": "functional",
                "priority": "medium",
                "preconditions": [],
                "steps": [f"Open {url.rstrip('/')}/checkboxes", "Verify checkboxes render"],
                "expected_result": "Checkboxes page renders.",
                "locator_hints": ["input[type='checkbox']"],
                "execution_readiness": "manual_review_required",
                "manual_review_required": True,
                "manual_review_reason": "Verify checkbox labels manually.",
                "referenced_elements": ["checkbox"],
                "verification_instructions": "Inspect manually.",
                "assumptions": [],
            },
        ],
    }


def _mock_genai(payload: dict | Exception) -> MagicMock:
    mock_aio = MagicMock()
    if isinstance(payload, Exception):
        mock_aio.models.generate_content = AsyncMock(side_effect=payload)
    else:
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(payload))
        )
    mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
    mock_aio.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(aio=mock_aio)


def _mock_playwright_for_nav_and_failure(*, fail_nav: bool = False, launch_error: Exception | None = None):
    fake_page = MagicMock()
    fake_page.url = "https://the-internet.herokuapp.com/"
    fake_page.set_default_timeout = MagicMock()

    async def _goto(target: str, **_kwargs):
        fake_page.url = target
        return SimpleNamespace(status=200)

    async def _screenshot(*, path: str, **_kwargs):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake-shot")

    fake_page.goto = AsyncMock(side_effect=_goto)
    fake_page.wait_for_load_state = AsyncMock(return_value=None)
    fake_page.screenshot = AsyncMock(side_effect=_screenshot)

    link_loc = MagicMock()
    link_loc.count = AsyncMock(return_value=1)
    link_loc.is_visible = AsyncMock(return_value=True)
    link_loc.get_attribute = AsyncMock(return_value="/checkboxes")

    async def _click(**_kwargs):
        fake_page.url = (
            "https://the-internet.herokuapp.com/wrong"
            if fail_nav
            else "https://the-internet.herokuapp.com/checkboxes"
        )

    link_loc.click = AsyncMock(side_effect=_click)
    fake_page.locator = MagicMock(return_value=link_loc)

    ctx = MagicMock()
    ctx.new_page = AsyncMock(return_value=fake_page)
    ctx.close = AsyncMock(return_value=None)

    browser = MagicMock()
    browser.new_context = AsyncMock(return_value=ctx)
    browser.close = AsyncMock(return_value=None)

    pw = MagicMock()
    if launch_error is not None:
        pw.chromium.launch = AsyncMock(side_effect=launch_error)
    else:
        pw.chromium.launch = AsyncMock(return_value=browser)

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=pw)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


def _explicit_exploration(exp_id: str = "exp_phase44_test01", url: str = "https://the-internet.herokuapp.com/") -> WebsiteExploration:
    return WebsiteExploration(
        exploration_id=exp_id,
        url=url,
        status="completed",
        inspection_performed=True,
        title="The Internet",
        pages=[
            PageInfo(
                url=url,
                title="The Internet",
                headings=["Welcome to the-internet"],
                heading_items=[HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")],
                links=[
                    LinkInfo(
                        text="Checkboxes",
                        text_evidence="explicit_dom",
                        url=f"{url.rstrip('/')}/checkboxes",
                        href_evidence="explicit_dom",
                        link_type="internal",
                        page_url=url,
                    )
                ],
                forms=[
                    FormInfo(
                        form_name="login",
                        page_url=url,
                        fields=[
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="username",
                                name_evidence="explicit_dom",
                                type="text",
                                type_evidence="explicit_dom",
                            )
                        ],
                        submit_button_label="Login",
                        submit_button_tag="button",
                        submit_button_type="submit",
                        submit_evidence="explicit_dom",
                    )
                ],
                buttons=[
                    ButtonInfo(
                        text="Login",
                        text_evidence="explicit_dom",
                        tag="button",
                        tag_evidence="explicit_dom",
                        button_type="submit",
                        button_type_evidence="explicit_dom",
                    )
                ],
            ),
            PageInfo(
                url=f"{url.rstrip('/')}/checkboxes",
                title="The Internet",
                headings=["Checkboxes"],
                heading_items=[HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom")],
                interactive_elements=[
                    "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                    "[/checkboxes] Checkbox: checkbox 2 (checked)",
                ],
            ),
        ],
    )


class Phase44DatabasePersistenceTests(unittest.TestCase):
    """Tests covering Alembic schema, repositories, FK constraints, FastAPI read/write routes, restarts, and legacy JSON import."""

    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        env_test_db = os.getenv("TEST_DATABASE_URL", "").strip()
        if env_test_db:
            self.db_url = env_test_db
            self.using_live_postgres = True
        else:
            self.db_path = self._base / "testpilot_test.db"
            self.db_url = f"sqlite:///{self.db_path.as_posix()}"
            self.using_live_postgres = False

        self.settings = Settings(
            database_url=self.db_url,
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_dom_inspection_enabled=False,
        )
        self._run_alembic_upgrade()
        self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        reset_db_engines()
        self._temp_dir.cleanup()

    def _run_alembic_upgrade(self) -> None:
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")

    def _build_client(self) -> TestClient:
        test_app = create_app()
        test_app.dependency_overrides[get_settings] = lambda: self.settings
        return TestClient(test_app)

    def test_01_alembic_downgrade_upgrade_and_postgresql_ddl_compilation(self) -> None:
        pg_dialect = postgresql.dialect()
        compiled_ddls = [
            str(sa.schema.CreateTable(table).compile(dialect=pg_dialect))
            for table in Base.metadata.sorted_tables
        ]
        joined = "\n".join(compiled_ddls)
        for table_name in (
            "projects",
            "explorations",
            "test_plans",
            "test_executions",
            "test_step_results",
            "evidence",
        ):
            self.assertIn(f"CREATE TABLE {table_name}", joined)
        self.assertIn("JSONB", joined)
        self.assertIn("UUID", joined)

        inspector = sa.inspect(self.engine)
        self.assertTrue(
            {"projects", "explorations", "test_plans", "test_executions", "test_step_results", "evidence"}.issubset(
                set(inspector.get_table_names())
            )
        )

        # Verify downgrade & clean re-upgrade on Alembic revisions when using temporary test DB
        if not self.using_live_postgres:
            reset_db_engines()
            cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
            cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
            cfg.set_main_option("sqlalchemy.url", self.db_url)
            alembic_command.downgrade(cfg, "base")
            eng2, _ = get_engine_and_sessionmaker(self.db_url)
            self.assertEqual(set(sa.inspect(eng2).get_table_names()) - {"alembic_version"}, set())
            reset_db_engines()
            alembic_command.upgrade(cfg, "head")
            self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def test_02_repository_crud_upsert_and_foreign_key_constraints(self) -> None:
        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            exp = _explicit_exploration("exp_repo_crud_001")
            saved_exp = repo.save_exploration(exp, scope="homepage and checkboxes")

            # Upserting same exploration_id avoids duplicate records
            updated_exp = repo.save_exploration(exp, scope="updated scope")
            self.assertEqual(saved_exp.id, updated_exp.id)
            self.assertEqual(
                session.scalar(sa.select(sa.func.count()).select_from(ExplorationRecord)),
                1,
            )

            # Project deduplicates across paths sharing origin
            proj_a = repo.get_or_create_project("https://the-internet.herokuapp.com/login")
            proj_b = repo.get_or_create_project("https://the-internet.herokuapp.com/checkboxes")
            self.assertEqual(proj_a.id, proj_b.id)
            self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(Project)), 1)

            # Upserting TestPlan preserves single active exploration-backed plan
            plan = TestPlan(
                exploration_id="exp_repo_crud_001",
                url=exp.url,
                scope="nav",
                model="gemini-3.5-flash-lite",
                inspection_performed=True,
                exploration_status="completed",
                summary="Repository test plan summary text.",
                test_cases=[
                    TestCase(
                        test_id="TC-001",
                        title="Check link nav",
                        description="Navigate to /checkboxes",
                        page_url=exp.url,
                        category="navigation",
                        priority="high",
                        steps=[f"Open {exp.url}", "Click 'Checkboxes' link"],
                        expected_result="Navigates cleanly to /checkboxes.",
                        locator_hints=["a[href='/checkboxes']"],
                        execution_readiness="deterministic_executable",
                    )
                ],
            )
            p1 = repo.save_test_plan(plan, exploration_id="exp_repo_crud_001")
            p2 = repo.save_test_plan(plan, exploration_id="exp_repo_crud_001")
            self.assertEqual(p1.id, p2.id)
            self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(TestPlanRecord)), 1)

            # Missing lookup raises 404 RecordNotFoundError
            with self.assertRaises(RecordNotFoundError):
                repo.get_exploration("exp_does_not_exist")
            with self.assertRaises(RecordNotFoundError):
                repo.get_project(uuid4())

            # Foreign key violation on nonexistent parent project_id must fail
            orphan_exp = ExplorationRecord(
                project_id=uuid4(),
                exploration_id="exp_orphan_fk_fail",
                url="https://example.com/",
                scope="fk",
                status="completed",
                raw_payload={},
            )
            session.add(orphan_exp)
            with self.assertRaises(IntegrityError):
                session.flush()
            session.rollback()

    def test_03_api_persistence_across_restart_and_failed_gemini_preserves_exploration(self) -> None:
        client1 = self._build_client()
        # 1. Inspect-and-generate where TinyFish succeeds and Gemini fails -> exploration survives in DB
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch(
                "app.services.tinyfish.httpx.AsyncClient",
                return_value=_mock_httpx(httpx.Response(200, json=_tinyfish_envelope())),
            ),
            patch("app.services.gemini.genai.Client", return_value=_mock_genai(RuntimeError("upstream failure"))),
            patch("app.services.gemini.asyncio.wait_for", side_effect=TimeoutError("simulated 504")),
        ):
            r_partial = client1.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "navigation"},
            )
        self.assertEqual(r_partial.status_code, 200, r_partial.text)
        partial_body = r_partial.json()
        self.assertFalse(partial_body["success"])
        self.assertIsNone(partial_body["test_plan_id"])
        exp_id = partial_body["exploration_id"]
        self.assertIsNotNone(exp_id)

        # Simulate full backend restart by disposing engines and recreating FastAPI app/client
        client1.close()
        reset_db_engines()
        client2 = self._build_client()

        # Exploration is still retrievable and can generate a TestPlan without re-calling TinyFish
        r_get_exp = client2.get(f"/api/explorations/{exp_id}")
        self.assertEqual(r_get_exp.status_code, 200, r_get_exp.text)
        self.assertEqual(r_get_exp.json()["exploration_id"], exp_id)

        with patch("app.services.gemini.genai.Client", return_value=_mock_genai(_gemini_exploration_payload())):
            r_gen = client2.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": exp_id},
            )
        self.assertEqual(r_gen.status_code, 200, r_gen.text)
        gen_body = r_gen.json()
        self.assertTrue(gen_body["success"])
        self.assertIsNotNone(gen_body["test_plan_id"])
        r_get_gen_plan = client2.get(f"/api/test-plans/{gen_body['test_plan_id']}")
        self.assertEqual(r_get_gen_plan.status_code, 200, r_get_gen_plan.text)
        self.assertEqual(r_get_gen_plan.json()["id"], gen_body["test_plan_id"])
        self.assertEqual(r_get_gen_plan.json()["exploration_id"], exp_id)

        # URL-only /api/tests/generate also persists cleanly in test_plans
        url_only_payload = {
            "summary": "Proposed URL-only plan for example.com smoke checks.",
            "test_cases": [
                {
                    "title": f"Smoke check {i}",
                    "description": "Verify homepage loads cleanly over HTTPS.",
                    "category": "functional",
                    "priority": "medium",
                    "steps": ["Open homepage"],
                    "expected_result": "Homepage loads with HTTP 200.",
                }
                for i in range(1, 6)
            ],
        }
        with patch("app.services.gemini.genai.Client", return_value=_mock_genai(url_only_payload)):
            r_url_only = client2.post(
                "/api/tests/generate",
                json={"url": "https://example.org", "scope": "smoke"},
            )
        self.assertEqual(r_url_only.status_code, 200, r_url_only.text)
        self.assertNotIn("test_plan_id", r_url_only.json())

        # Restart again and verify projects + plans survived
        client2.close()
        reset_db_engines()
        client3 = self._build_client()
        r_plans = client3.get("/api/test-plans")
        self.assertEqual(r_plans.status_code, 200)
        self.assertEqual(r_plans.json()["total"], 2)
        client3.close()

    def test_04_execution_persistence_for_failed_blocked_and_automation_error(self) -> None:
        client = self._build_client()
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch(
                "app.services.tinyfish.httpx.AsyncClient",
                return_value=_mock_httpx(httpx.Response(200, json=_tinyfish_envelope())),
            ),
            patch("app.services.gemini.genai.Client", return_value=_mock_genai(_gemini_exploration_payload())),
        ):
            r_init = client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "navigation"},
            )
        self.assertEqual(r_init.status_code, 200)
        init_body = r_init.json()
        exp_id = init_body["exploration_id"]
        self.assertIsNotNone(init_body["test_plan_id"])
        r_plan = client.get(f"/api/test-plans/{init_body['test_plan_id']}")
        self.assertEqual(r_plan.status_code, 200, r_plan.text)
        self.assertEqual(r_plan.json()["exploration_id"], exp_id)

        # 1. Execute failed assertion + manual-review blocked test -> persists both, captures screenshot path, keeps TC-002 proposed
        cm_fail = _mock_playwright_for_nav_and_failure(fail_nav=True)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_fail),
        ):
            r_exec_fail = client.post(
                "/api/tests/execute",
                json={"exploration_id": exp_id, "test_ids": ["TC-001", "TC-002"]},
            )
        self.assertEqual(r_exec_fail.status_code, 200, r_exec_fail.text)
        exec_fail_id = r_exec_fail.json()["execution_id"]

        r_detail_fail = client.get(f"/api/executions/{exec_fail_id}")
        self.assertEqual(r_detail_fail.status_code, 200, r_detail_fail.text)
        detail = r_detail_fail.json()
        self.assertEqual(detail["status"], "failed")
        self.assertEqual(detail["failed_count"], 1)
        self.assertEqual(detail["blocked_count"], 1)
        self.assertEqual(len(detail["summary"]["results"]), 2)
        self.assertEqual(detail["summary"]["results"][0]["status"], "failed")
        self.assertEqual(detail["summary"]["results"][1]["status"], "blocked")
        # Screenshot metadata stores path and size without binary data
        shot_evs = [ev for ev in detail["evidence"] if ev["evidence_type"] == "failure_screenshot"]
        self.assertEqual(len(shot_evs), 1)
        self.assertTrue(shot_evs[0]["artifact_path"].endswith("TC-001.png"))
        self.assertGreater(shot_evs[0]["file_size_bytes"], 0)
        self.assertEqual(shot_evs[0]["mime_type"], "image/png")

        # 2. Execute automation error (browser launch exception) -> status='error', verification stays 'proposed'
        cm_err = _mock_playwright_for_nav_and_failure(launch_error=NotImplementedError("launch blocked"))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_err),
        ):
            r_exec_err = client.post(
                "/api/tests/execute",
                json={"exploration_id": exp_id, "test_ids": ["TC-001"]},
            )
        self.assertEqual(r_exec_err.status_code, 200)
        exec_err_id = r_exec_err.json()["execution_id"]

        r_detail_err = client.get(f"/api/executions/{exec_err_id}")
        self.assertEqual(r_detail_err.status_code, 200)
        err_detail = r_detail_err.json()
        self.assertEqual(err_detail["status"], "error")
        self.assertEqual(err_detail["automation_error_count"], 1)
        self.assertEqual(err_detail["summary"]["results"][0]["verification_status"], "proposed")
        self.assertEqual(err_detail["summary"]["results"][0]["failure_classification"], "automation_error")

        # Filter executions by status
        r_err_list = client.get("/api/executions", params={"status": "error"})
        self.assertEqual(r_err_list.status_code, 200)
        self.assertEqual(r_err_list.json()["total"], 1)
        client.close()

    def test_05_read_endpoints_and_pagination(self) -> None:
        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            for idx in range(1, 6):
                host = f"site{idx}.example.com"
                exp = _explicit_exploration(f"exp_pag_{idx:04d}", url=f"https://{host}/")
                repo.save_exploration(exp, scope=f"scope {idx}")

        client = self._build_client()
        page1 = client.get("/api/projects", params={"limit": 2, "offset": 0})
        self.assertEqual(page1.status_code, 200)
        p1 = page1.json()
        self.assertEqual(p1["total"], 5)
        self.assertEqual(len(p1["items"]), 2)
        self.assertTrue(p1["has_more"])

        page3 = client.get("/api/projects", params={"limit": 2, "offset": 4})
        self.assertEqual(page3.status_code, 200)
        p3 = page3.json()
        self.assertEqual(len(p3["items"]), 1)
        self.assertFalse(p3["has_more"])

        project_id = p1["items"][0]["id"]
        r_proj = client.get(f"/api/projects/{project_id}")
        self.assertEqual(r_proj.status_code, 200)
        self.assertEqual(r_proj.json()["id"], project_id)

        r_proj_exps = client.get(f"/api/projects/{project_id}/explorations", params={"limit": 1, "offset": 0})
        self.assertEqual(r_proj_exps.status_code, 200)
        self.assertEqual(r_proj_exps.json()["total"], 1)

        r_missing_proj = client.get(f"/api/projects/{uuid4()}")
        self.assertEqual(r_missing_proj.status_code, 404)
        r_missing_exec = client.get("/api/executions/exec_missing_0001")
        self.assertEqual(r_missing_exec.status_code, 404)
        client.close()

    def test_06_legacy_json_import_skips_malformed_is_idempotent_and_preserves_files(self) -> None:
        exp_dir = self._base / "legacy_exps"
        plan_dir = self._base / "legacy_plans"
        exp_dir.mkdir(parents=True, exist_ok=True)
        plan_dir.mkdir(parents=True, exist_ok=True)

        valid_exp = _explicit_exploration("exp_legacy_ok_001")
        valid_exp_file = exp_dir / "exp_legacy_ok_001.json"
        valid_exp_payload = {
            "exploration_id": "exp_legacy_ok_001",
            "scope": "legacy import",
            "saved_at": "2026-12-01T10:00:00+00:00",
            "exploration": valid_exp.model_dump(mode="json"),
        }
        valid_exp_file.write_text(json.dumps(valid_exp_payload), encoding="utf-8")

        malformed_exp_file = exp_dir / "broken.json"
        malformed_exp_file.write_text("{not valid json", encoding="utf-8")

        uninspected_exp_file = exp_dir / "uninspected.json"
        uninspected_exp_file.write_text(
            json.dumps(
                {
                    "exploration_id": "exp_uninspected_01",
                    "scope": "bad",
                    "saved_at": "2026-12-01T10:00:00+00:00",
                    "exploration": {
                        "url": "https://example.com/",
                        "inspection_performed": False,
                        "pages": [],
                    },
                }
            ),
            encoding="utf-8",
        )

        valid_plan_file = plan_dir / "exp_legacy_ok_001.json"
        valid_plan_payload = {
            "exploration_id": "exp_legacy_ok_001",
            "saved_at": "2026-12-01T10:01:00+00:00",
            "updated_at": "2026-12-01T10:02:00+00:00",
            "test_plan": {
                "exploration_id": "exp_legacy_ok_001",
                "url": "https://the-internet.herokuapp.com/",
                "scope": "legacy import",
                "model": "gemini-3.5-flash-lite",
                "inspection_performed": True,
                "exploration_status": "completed",
                "status": "proposed",
                "summary": "Legacy test plan imported cleanly into PostgreSQL.",
                "test_cases": [
                    {
                        "test_id": "TC-001",
                        "title": "Check link nav",
                        "description": "Click Checkboxes link on homepage.",
                        "page_url": "https://the-internet.herokuapp.com/",
                        "category": "navigation",
                        "priority": "high",
                        "steps": ["Open homepage", "Click 'Checkboxes' link"],
                        "expected_result": "Navigates to /checkboxes.",
                        "locator_hints": ["a[href='/checkboxes']"],
                        "execution_readiness": "deterministic_executable",
                    }
                ],
            },
        }
        valid_plan_file.write_text(json.dumps(valid_plan_payload), encoding="utf-8")

        orphan_plan_file = plan_dir / "exp_orphan_plan.json"
        orphan_plan_payload = json.loads(json.dumps(valid_plan_payload))
        orphan_plan_payload["exploration_id"] = "exp_missing_parent"
        orphan_plan_payload["test_plan"]["exploration_id"] = "exp_missing_parent"
        orphan_plan_file.write_text(json.dumps(orphan_plan_payload), encoding="utf-8")

        with self.session_factory() as session:
            dry_report = import_legacy_json_records(
                session,
                exploration_dir=exp_dir,
                test_plan_dir=plan_dir,
                dry_run=True,
            )
            self.assertEqual(dry_report.explorations_imported, 1)
            self.assertEqual(dry_report.explorations_skipped_malformed, 2)
            self.assertEqual(dry_report.test_plans_imported, 1)
            self.assertEqual(dry_report.test_plans_skipped_malformed, 1)
            self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(ExplorationRecord)), 0)

            first_report = import_legacy_json_records(
                session,
                exploration_dir=exp_dir,
                test_plan_dir=plan_dir,
            )
            self.assertEqual(first_report.explorations_imported, 1)
            self.assertEqual(first_report.test_plans_imported, 1)
            self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(ExplorationRecord)), 1)
            self.assertEqual(session.scalar(sa.select(sa.func.count()).select_from(TestPlanRecord)), 1)

            # Second run must be idempotent without duplicates
            second_report = import_legacy_json_records(
                session,
                exploration_dir=exp_dir,
                test_plan_dir=plan_dir,
            )
            self.assertEqual(second_report.explorations_imported, 0)
            self.assertEqual(second_report.explorations_skipped_existing, 1)
            self.assertEqual(second_report.test_plans_imported, 0)
            self.assertEqual(second_report.test_plans_skipped_existing, 1)

        # Verify source JSON files were never deleted or mutated
        self.assertTrue(valid_exp_file.is_file())
        self.assertTrue(malformed_exp_file.is_file())
        self.assertTrue(valid_plan_file.is_file())
        self.assertTrue(orphan_plan_file.is_file())


if __name__ == "__main__":
    unittest.main()
