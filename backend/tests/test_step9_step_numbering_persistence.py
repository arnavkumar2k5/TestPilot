"""Step 9 regression tests for unique step numbering across failed/skipped steps and DB persistence."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.models import EvidenceRecord, Project, TestStepResultRecord  # noqa: E402
from app.db.repository import PersistenceRepository  # noqa: E402
from app.db.session import get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    CheckboxInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import TestCase, TestPlan  # noqa: E402
from app.services.playwright_executor import execute_test_cases  # noqa: E402
from app.services.step_grounding import (  # noqa: E402
    build_evidence_index,
    compile_test_case_steps,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
SAMPLE_PNG = b"\x89PNG\r\n\x1a\nstep9-regression-png"


@dataclass
class _FakeElementState:
    count: int = 1
    visible: bool = True
    text: str = ""
    tag: str | None = None
    attrs: dict[str, str | None] = field(default_factory=dict)
    checked: bool = False
    click_url: str | None = None


class _FakeLocator:
    def __init__(self, page: _FakePage, selector: str) -> None:
        self._page = page
        self._selector = selector

    def nth(self, _index: int) -> _FakeLocator:
        return self

    def _state(self) -> _FakeElementState:
        return self._page.elements.get(self._selector, _FakeElementState(count=0, visible=False))

    async def count(self) -> int:
        return self._state().count

    async def is_visible(self) -> bool:
        return self._state().visible

    async def inner_text(self) -> str:
        return self._state().text

    async def evaluate(self, _script: str) -> str | None:
        return self._state().tag

    async def get_attribute(self, name: str) -> str | None:
        return self._state().attrs.get(name)

    async def is_checked(self) -> bool:
        return self._state().checked

    async def click(self, timeout: int | None = None) -> None:
        del timeout
        state = self._state()
        if state.click_url:
            self._page.url = state.click_url


class _FakePage:
    def __init__(self, pages_by_url: dict[str, dict[str, Any]]) -> None:
        self.url = "about:blank"
        self._pages_by_url = pages_by_url
        self.elements: dict[str, _FakeElementState] = {}

    def set_default_timeout(self, timeout: int) -> None:
        del timeout

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 10000):
        del wait_until, timeout
        cfg = self._pages_by_url.get(url)
        if cfg is None:
            self.url = url
            self.elements = {}
            return SimpleNamespace(status=404)
        self.url = cfg.get("final_url", url)
        self.elements = cfg.get("elements", {})
        return SimpleNamespace(status=cfg.get("status", 200))

    async def wait_for_load_state(self, state: str = "domcontentloaded", timeout: int = 10000) -> None:
        del state, timeout
        cfg = self._pages_by_url.get(self.url)
        if cfg is not None:
            self.elements = cfg.get("elements", {})

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    async def screenshot(self, *, path: str, full_page: bool = True) -> None:
        del full_page
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(SAMPLE_PNG)


def _mock_playwright(pages_by_url: dict[str, dict[str, Any]]):
    async def _new_page():
        return _FakePage(pages_by_url)

    async def _new_context():
        ctx = MagicMock()
        ctx.new_page = AsyncMock(side_effect=_new_page)
        ctx.close = AsyncMock(return_value=None)
        return ctx

    browser = MagicMock()
    browser.new_context = AsyncMock(side_effect=_new_context)
    browser.close = AsyncMock(return_value=None)

    playwright_obj = MagicMock()
    playwright_obj.chromium.launch = AsyncMock(return_value=browser)

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=playwright_obj)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


def _sample_exploration(exploration_id: str, origin: str) -> WebsiteExploration:
    home_url = f"{origin}/"
    checkbox_url = f"{origin}/checkboxes"
    return WebsiteExploration(
        exploration_id=exploration_id,
        url=home_url,
        status="completed",
        inspection_performed=True,
        title="The Internet",
        pages=[
            PageInfo(
                url=home_url,
                title="The Internet",
                headings=["Welcome to the-internet"],
                heading_items=[
                    HeadingInfo(
                        text="Welcome to the-internet",
                        tag="h1",
                        provenance="explicit_dom",
                        tag_evidence="explicit_dom",
                        accessible_name="Welcome to the-internet",
                        accessible_name_evidence="explicit_dom",
                    )
                ],
                links=[
                    LinkInfo(
                        text="Checkboxes",
                        url="/checkboxes",
                        link_type="internal",
                        provenance="explicit_dom",
                    )
                ],
            ),
            PageInfo(
                url=checkbox_url,
                title="Checkboxes",
                headings=["Checkboxes"],
                heading_items=[
                    HeadingInfo(
                        text="Checkboxes",
                        tag="h3",
                        provenance="explicit_dom",
                        tag_evidence="explicit_dom",
                        accessible_name="Checkboxes",
                        accessible_name_evidence="explicit_dom",
                    )
                ],
                checkbox_items=[
                    CheckboxInfo(
                        index=0,
                        label="checkbox 1",
                        checked=False,
                        provenance="explicit_dom",
                        order_evidence="explicit_dom",
                        checked_evidence="explicit_dom",
                    ),
                ],
            ),
        ],
    )


class Step9StepNumberingPersistenceTests(unittest.TestCase):
    """Ensure step_number uniqueness across failure/skip branches and PostgreSQL persistence."""

    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self._run_tag = uuid4().hex[:10]
        self._origin = f"https://step9-{self._run_tag}.example.com"
        self._created_project_ids: list[UUID] = []

        env_test_db = os.getenv("TEST_DATABASE_URL", "").strip()
        if env_test_db:
            self.db_url = env_test_db
        else:
            self.db_url = f"sqlite:///{(self._base / 'step9_steps.db').as_posix()}"

        self.settings = Settings(
            database_url=self.db_url,
            gemini_api_key="test-gemini-key",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_dom_inspection_enabled=False,
        )
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        self.engine, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        try:
            if self._created_project_ids:
                with self.session_factory() as session:
                    session.execute(
                        sa.delete(Project).where(Project.id.in_(self._created_project_ids))
                    )
                    session.commit()
        finally:
            self.engine.dispose()
            reset_db_engines()
            self._temp_dir.cleanup()

    def _seed_exploration(self, suffix: str) -> WebsiteExploration:
        exp = _sample_exploration(f"exp_{self._run_tag}_{suffix}", self._origin)
        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            row = repo.save_exploration(exp, scope="checkbox navigation")
            self._created_project_ids.append(row.project_id)
        return exp

    def _run_and_persist(
        self,
        exp: WebsiteExploration,
        tc: TestCase,
        pages: dict[str, dict[str, Any]],
    ):
        plan = TestPlan(
            exploration_id=exp.exploration_id,
            url=exp.url,
            scope="checkbox navigation",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            disclaimer="Proposed scenario for deterministic test execution.",
            summary="Step 9 regression test plan",
            test_cases=[tc],
        )
        cm = _mock_playwright(pages)
        with (
            patch(
                "app.services.playwright_executor.verify_public_dns_resolution",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "app.services.playwright_executor.async_playwright",
                return_value=cm,
            ),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exp,
                    plan,
                    [tc.test_id],
                    settings=self.settings,
                )
            )
        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            repo.save_execution(summary)
            detail = repo.get_execution(summary.execution_id)
        return summary, detail

    def test_compound_step_compilation_assigns_unique_sequential_step_numbers(self) -> None:
        exp = _sample_exploration(f"exp_{self._run_tag}_compile", self._origin)
        tc = TestCase(
            test_id="TC-COMPOUND",
            name="compound_step",
            title="Navigate and verify compound step",
            description="Compound step test",
            page_url=f"{self._origin}/",
            category="navigation",
            priority="high",
            steps=[
                f"Navigate to {self._origin}/",
                "Click navigation link 'Checkboxes'",
                f"Verify the resulting URL is {self._origin}/checkboxes and the heading 'Checkboxes' is visible",
            ],
            expected_result=f"Navigates to {self._origin}/checkboxes and shows Checkboxes heading.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exp)
        compiled = compile_test_case_steps(
            tc,
            exp,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        step_numbers = [step.step_number for step in compiled]
        self.assertEqual(step_numbers, [1, 2, 3, 4])
        self.assertEqual([s.action for s in compiled], ["navigate", "navigate_link", "assert_url", "assert_heading_visible"])

    def test_middle_step_failure_with_multiple_skipped_steps_persists_and_serves_screenshot(self) -> None:
        exp = self._seed_exploration("mid")
        tc = TestCase(
            test_id="TC-003",
            name="navigate_checkboxes",
            title="Navigate from Homepage to Checkboxes Page",
            description="Fails on step 2 link click and skips compound step 3 + step 4.",
            page_url=f"{self._origin}/",
            category="navigation",
            priority="high",
            steps=[
                f"Navigate to {self._origin}/",
                "Click navigation link 'Checkboxes'",
                f"Verify the resulting URL is {self._origin}/checkboxes and the heading 'Checkboxes' is visible",
                "Verify checkbox 1 is unchecked",
            ],
            expected_result=f"Browser navigates to {self._origin}/checkboxes and heading Checkboxes is visible with checkbox 1 unchecked.",
            locator_hints=[
                "a[href='/checkboxes']",
                "h3:has-text('Checkboxes')",
                "input[type='checkbox']",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        pages = {
            f"{self._origin}/": {
                "status": 200,
                "elements": {
                    # Missing link causes step 2 failure after step 1 passes
                },
            }
        }
        summary, detail = self._run_and_persist(exp, tc, pages)
        res = summary.results[0]
        self.assertEqual(res.status, "failed")
        self.assertEqual([sr.step_number for sr in res.step_results], [1, 2, 3, 4, 5])
        self.assertEqual(
            [sr.status for sr in res.step_results],
            ["passed", "failed", "skipped", "skipped", "skipped"],
        )
        self.assertIsNotNone(res.screenshot_path)
        self.assertEqual(len(detail.summary.results[0].step_results), 5)

        shot_ev = [ev for ev in detail.evidence if ev.evidence_type == "failure_screenshot"]
        self.assertEqual(len(shot_ev), 1)
        self.assertEqual(shot_ev[0].mime_type, "image/png")

        app = create_app()
        app.dependency_overrides[get_settings] = lambda: self.settings
        with TestClient(app) as client:
            resp = client.get(
                f"/api/executions/{summary.execution_id}/evidence/{shot_ev[0].id}/content"
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.content, SAMPLE_PNG)

    def test_first_step_failure_both_explicit_nav_and_auto_init_nav_persist_cleanly(self) -> None:
        exp = self._seed_exploration("first")

        tc_explicit = TestCase(
            test_id="TC-FIRST-NAV",
            name="first_nav_fails",
            title="First explicit navigate fails",
            description="Step 1 fails HTTP 500; remaining steps skipped.",
            page_url=f"{self._origin}/",
            category="navigation",
            priority="high",
            steps=[
                f"Navigate to {self._origin}/",
                "Verify heading 'Welcome to the-internet' is visible",
                f"Verify URL is {self._origin}/",
            ],
            expected_result="Homepage loads with heading Welcome to the-internet visible.",
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        summary_explicit, detail_explicit = self._run_and_persist(
            exp,
            tc_explicit,
            {f"{self._origin}/": {"status": 500, "elements": {}}},
        )
        res_explicit = summary_explicit.results[0]
        self.assertEqual(res_explicit.status, "failed")
        self.assertEqual([sr.step_number for sr in res_explicit.step_results], [1, 2, 3])
        self.assertEqual([sr.status for sr in res_explicit.step_results], ["failed", "skipped", "skipped"])
        self.assertEqual(
            [ev.evidence_type for ev in detail_explicit.evidence],
            ["failure_screenshot"],
        )

        # Case where steps[0] is NOT a navigate step, so executor injects init_step (step 1)
        tc_auto_init = TestCase(
            test_id="TC-FIRST-INIT",
            name="auto_init_fails",
            title="Auto-injected initial navigate fails",
            description="Auto-init open fails; compiled steps 1 & 2 become skipped 2 & 3.",
            page_url=f"{self._origin}/",
            category="ui",
            priority="high",
            steps=[
                "Verify heading 'Welcome to the-internet' is visible",
                f"Verify URL is {self._origin}/",
            ],
            expected_result="Heading Welcome to the-internet is visible on homepage.",
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        summary_init, detail_init = self._run_and_persist(
            exp,
            tc_auto_init,
            {f"{self._origin}/": {"status": 503, "elements": {}}},
        )
        res_init = summary_init.results[0]
        self.assertEqual(res_init.status, "failed")
        self.assertEqual([sr.step_number for sr in res_init.step_results], [1, 2, 3])
        self.assertEqual([sr.status for sr in res_init.step_results], ["failed", "skipped", "skipped"])
        self.assertEqual(
            [ev.evidence_type for ev in detail_init.evidence],
            ["failure_screenshot"],
        )

    def test_last_step_failure_and_all_passing_with_compound_step_persist_cleanly(self) -> None:
        exp = self._seed_exploration("last_and_pass")
        tc_last_fail = TestCase(
            test_id="TC-LAST-FAIL",
            name="last_step_fails",
            title="Last step heading check fails",
            description="Passes navigate and link click, fails on last assertion.",
            page_url=f"{self._origin}/",
            category="navigation",
            priority="high",
            steps=[
                f"Navigate to {self._origin}/",
                "Click navigation link 'Checkboxes'",
                "Verify heading 'Checkboxes' is visible",
            ],
            expected_result="Checkboxes heading is visible after navigation.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        pages_last_fail = {
            f"{self._origin}/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Checkboxes",
                        click_url=f"{self._origin}/checkboxes",
                    )
                },
            },
            f"{self._origin}/checkboxes": {
                "status": 200,
                "elements": {},  # Missing heading causes last step failure
            },
        }
        summary_last, detail_last = self._run_and_persist(exp, tc_last_fail, pages_last_fail)
        res_last = summary_last.results[0]
        self.assertEqual(res_last.status, "failed")
        self.assertEqual([sr.step_number for sr in res_last.step_results], [1, 2, 3])
        self.assertEqual([sr.status for sr in res_last.step_results], ["passed", "passed", "failed"])
        self.assertEqual([ev.evidence_type for ev in detail_last.evidence], ["failure_screenshot"])

        # Normal all-passing execution with compound URL + heading step 3
        tc_all_pass = TestCase(
            test_id="TC-PASS",
            name="all_pass_compound",
            title="All steps pass including compound step",
            description="Passes every step without duplicate step numbers.",
            page_url=f"{self._origin}/",
            category="navigation",
            priority="high",
            steps=[
                f"Navigate to {self._origin}/",
                "Click navigation link 'Checkboxes'",
                f"Verify the resulting URL is {self._origin}/checkboxes and the heading 'Checkboxes' is visible",
            ],
            expected_result=f"URL is {self._origin}/checkboxes and Checkboxes heading is visible.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        pages_all_pass = {
            f"{self._origin}/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Checkboxes",
                        click_url=f"{self._origin}/checkboxes",
                    )
                },
            },
            f"{self._origin}/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Checkboxes",
                        tag="h3",
                    )
                },
            },
        }
        summary_pass, detail_pass = self._run_and_persist(exp, tc_all_pass, pages_all_pass)
        res_pass = summary_pass.results[0]
        self.assertEqual(res_pass.status, "passed")
        self.assertEqual(res_pass.verification_status, "passed")
        self.assertEqual([sr.step_number for sr in res_pass.step_results], [1, 2, 3, 4])
        self.assertEqual([sr.status for sr in res_pass.step_results], ["passed", "passed", "passed", "passed"])
        self.assertEqual([ev.evidence_type for ev in detail_pass.evidence], ["execution_outcome"])

        with self.session_factory() as session:
            persisted_rows = list(
                session.scalars(
                    sa.select(TestStepResultRecord)
                    .where(TestStepResultRecord.execution_record_id == detail_last.id)
                    .order_by(TestStepResultRecord.step_number)
                ).all()
            )
            self.assertEqual([r.step_number for r in persisted_rows], [1, 2, 3])
            ev_rows = list(
                session.scalars(
                    sa.select(EvidenceRecord).where(
                        EvidenceRecord.execution_record_id == detail_last.id
                    )
                ).all()
            )
            self.assertEqual(len(ev_rows), 1)


if __name__ == "__main__":
    unittest.main()
