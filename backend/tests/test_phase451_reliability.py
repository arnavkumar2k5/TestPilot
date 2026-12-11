"""Phase 4.5.1 regression tests for error classification, runtime-block screenshots, screenshot error handling, and DB evidence persistence."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import sqlalchemy as sa
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.db.models import EvidenceRecord, TestExecutionRecord  # noqa: E402
from app.db.repository import PersistenceRepository  # noqa: E402
from app.db.session import get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import (  # noqa: E402
    ExecutionSummary,
    TestCase,
    TestExecutionResult,
    TestPlan,
    TestStepResult,
)
from app.services.playwright_executor import execute_test_cases  # noqa: E402
from app.services.step_grounding import validate_heading_selector_evidence  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]


@dataclass
class _FakeElementState:
    count: int = 1
    visible: bool = True
    text: str = ""
    tag: str | None = None
    attrs: dict[str, str | None] = field(default_factory=dict)
    checked: bool = False
    click_url: str | None = None
    indexed_states: list[_FakeElementState] = field(default_factory=list)


class _FakeLocator:
    def __init__(self, page: _FakePage, selector: str, index: int | None = None) -> None:
        self._page = page
        self._selector = selector
        self._index = index

    def _state(self) -> _FakeElementState:
        base = self._page.elements.get(self._selector, _FakeElementState(count=0, visible=False))
        if self._index is not None and 0 <= self._index < len(base.indexed_states):
            return base.indexed_states[self._index]
        return base

    def nth(self, index: int) -> _FakeLocator:
        return _FakeLocator(self._page, self._selector, index=index)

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
    def __init__(
        self,
        pages_by_url: dict[str, dict[str, Any]] | None = None,
        *,
        screenshot_error: Exception | None = None,
    ) -> None:
        self.url: str = "about:blank"
        self._pages_by_url = pages_by_url or {}
        self.elements: dict[str, _FakeElementState] = {}
        self.default_timeout: int = 10000
        self.screenshots: list[str] = []
        self._screenshot_error = screenshot_error

    def set_default_timeout(self, timeout: int) -> None:
        self.default_timeout = timeout

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 10000):
        del wait_until, timeout
        page_cfg = self._pages_by_url.get(url)
        if page_cfg is None:
            self.url = url
            self.elements = {}
            return SimpleNamespace(status=404)
        self.url = page_cfg.get("final_url", url)
        self.elements = page_cfg.get("elements", {})
        return SimpleNamespace(status=page_cfg.get("status", 200))

    async def wait_for_load_state(self, state: str = "domcontentloaded", timeout: int = 10000) -> None:
        del state, timeout
        page_cfg = self._pages_by_url.get(self.url)
        if page_cfg is not None:
            self.elements = page_cfg.get("elements", {})

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    async def screenshot(self, *, path: str, full_page: bool = True) -> None:
        del full_page
        if self._screenshot_error is not None:
            raise self._screenshot_error
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake-screenshot")
        self.screenshots.append(path)


def _mock_async_playwright(
    pages_by_url: dict[str, dict[str, Any]] | None = None,
    *,
    screenshot_error: Exception | None = None,
):
    created_pages: list[_FakePage] = []

    async def _new_page():
        page = _FakePage(pages_by_url, screenshot_error=screenshot_error)
        created_pages.append(page)
        return page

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
    return cm, created_pages


class Phase451ReliabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_db_engines()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self.db_path = self._base / "phase451_test.db"
        self.db_url = f"sqlite:///{self.db_path.as_posix()}"
        self.settings = Settings(
            database_url=self.db_url,
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_headless=True,
            playwright_timeout_ms=5000,
        )
        cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        cfg.set_main_option("sqlalchemy.url", self.db_url)
        alembic_command.upgrade(cfg, "head")
        _, self.session_factory = get_engine_and_sessionmaker(self.db_url)

    def tearDown(self) -> None:
        reset_db_engines()
        self._temp_dir.cleanup()

    def _base_exploration(
        self,
        *,
        homepage_headings: list[HeadingInfo],
        checkbox_headings: list[HeadingInfo] | None = None,
    ) -> WebsiteExploration:
        return WebsiteExploration(
            exploration_id="exp_phase451_001",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            title="The Internet",
            navigation=[LinkInfo(text="Checkboxes", url="https://the-internet.herokuapp.com/checkboxes", link_type="internal")],
            links=[LinkInfo(text="Checkboxes", url="https://the-internet.herokuapp.com/checkboxes", link_type="internal")],
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=[h.text for h in homepage_headings],
                    heading_items=homepage_headings,
                    links=[LinkInfo(text="Checkboxes", url="https://the-internet.herokuapp.com/checkboxes", link_type="internal")],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=[h.text for h in (checkbox_headings or [])],
                    heading_items=checkbox_headings or [],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (checked)",
                    ],
                ),
            ],
        )

    def test_1_heading_provenance_failure_classification(self) -> None:
        headings = [HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="provider_reported")]
        exp = self._base_exploration(homepage_headings=headings)
        tag, text, reason, err_cat = validate_heading_selector_evidence(
            "h1:has-text('Welcome to the-internet')",
            expected_text="Welcome to the-internet",
            heading_items=headings,
            page_headings=["Welcome to the-internet"],
            current_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertIsNone(tag)
        self.assertIsNone(text)
        self.assertIsNotNone(reason)
        self.assertEqual(err_cat, "unverified_expectation")

        plan = TestPlan(
            url=exp.url,
            scope="headings",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Heading provenance test plan.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    title="Verify homepage heading",
                    description="Check homepage heading visibility.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="functional",
                    priority="high",
                    steps=["Verify heading Welcome to the-internet is visible"],
                    expected_result="Heading Welcome to the-internet is visible",
                    locator_hints=["h1:has-text('Welcome to the-internet')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    verification_status="proposed",
                )
            ],
        )
        pages = {"https://the-internet.herokuapp.com/": {"status": 200, "elements": {}}}
        cm, _ = _mock_async_playwright(pages)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration=exp,
                    test_plan=plan,
                    test_ids=["TC-001"],
                    settings=self.settings,
                )
            )
        res = summary.results[0]
        self.assertEqual(res.status, "blocked")
        self.assertEqual(res.failure_classification, "unverified_expectation")
        self.assertEqual(res.step_results[0].error_category, "unverified_expectation")

    def test_2_genuine_ambiguous_selector_classification(self) -> None:
        headings = [
            HeadingInfo(text="Dashboard", tag="h1", tag_evidence="explicit_dom"),
            HeadingInfo(text="Dashboard", tag="h2", tag_evidence="explicit_dom"),
        ]
        exp = self._base_exploration(homepage_headings=headings)
        tag, _text, reason, err_cat = validate_heading_selector_evidence(
            "h1:has-text('Dashboard')",
            expected_text="Dashboard",
            heading_items=headings,
            page_headings=["Dashboard"],
            current_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertIsNone(tag)
        self.assertIsNotNone(reason)
        self.assertEqual(err_cat, "ambiguous_element")

        plan = TestPlan(
            url=exp.url,
            scope="headings",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Ambiguous heading selector plan.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    title="Verify Dashboard heading",
                    description="Ambiguous heading check.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="functional",
                    priority="high",
                    steps=["Verify heading Dashboard is visible"],
                    expected_result="Heading Dashboard is visible",
                    locator_hints=["h1:has-text('Dashboard')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    verification_status="proposed",
                )
            ],
        )
        pages = {"https://the-internet.herokuapp.com/": {"status": 200, "elements": {}}}
        cm, _ = _mock_async_playwright(pages)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration=exp,
                    test_plan=plan,
                    test_ids=["TC-001"],
                    settings=self.settings,
                )
            )
        res = summary.results[0]
        self.assertEqual(res.status, "blocked")
        self.assertEqual(res.failure_classification, "ambiguous_selector")

    def test_3_screenshot_captured_on_runtime_blocked_test_after_page_load(self) -> None:
        exp = self._base_exploration(
            homepage_headings=[HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")],
            checkbox_headings=[HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom")],
        )
        # Step 1 navigates to /checkboxes (succeeds, page loads), Step 2 hits runtime DOM block (count == 2)
        plan = TestPlan(
            url=exp.url,
            scope="headings",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Runtime block screenshot test.",
            test_cases=[
                TestCase(
                    test_id="TC-003",
                    title="Verify Checkboxes heading after load",
                    description="Navigate to checkboxes then assert heading.",
                    page_url="https://the-internet.herokuapp.com/checkboxes",
                    category="functional",
                    priority="high",
                    steps=[
                        "Navigate to https://the-internet.herokuapp.com/checkboxes",
                        "Verify heading Checkboxes is visible",
                    ],
                    expected_result="Heading Checkboxes is visible on /checkboxes.",
                    locator_hints=["h3:has-text('Checkboxes')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    verification_status="proposed",
                )
            ],
        )
        pages = {
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": _FakeElementState(count=2, visible=True, text="Checkboxes", tag="h3"),
                },
            }
        }
        cm, created_pages = _mock_async_playwright(pages)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration=exp,
                    test_plan=plan,
                    test_ids=["TC-003"],
                    settings=self.settings,
                )
            )
        res = summary.results[0]
        self.assertEqual(res.status, "blocked")
        self.assertEqual(res.failure_classification, "ambiguous_selector")
        self.assertIsNotNone(res.screenshot_path)
        self.assertIsNone(res.screenshot_error)
        shot_file = Path(res.screenshot_path or "")
        self.assertTrue(shot_file.is_file())
        self.assertTrue(shot_file.read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(len(created_pages[0].screenshots), 1)

    def test_4_no_screenshot_attempt_for_precheck_blocks(self) -> None:
        exp = self._base_exploration(
            homepage_headings=[HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")]
        )
        plan = TestPlan(
            url=exp.url,
            scope="accessibility",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Precheck block without screenshot.",
            test_cases=[
                TestCase(
                    test_id="TC-004",
                    title="Manual review test",
                    description="Should be skipped/blocked before page load.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="accessibility",
                    priority="low",
                    steps=["Check color contrast"],
                    expected_result="WCAG contrast passes",
                    execution_readiness="manual_review_required",
                    manual_review_required=True,
                    manual_review_reason="Accessibility contrast requires manual review.",
                    verification_status="proposed",
                )
            ],
        )
        cm, created_pages = _mock_async_playwright()
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration=exp,
                    test_plan=plan,
                    test_ids=["TC-004"],
                    settings=self.settings,
                )
            )
        res = summary.results[0]
        self.assertEqual(res.status, "blocked")
        self.assertIsNone(res.screenshot_path)
        self.assertIsNone(res.screenshot_error)
        self.assertEqual(created_pages, [])

    def test_5_screenshot_capture_failure_does_not_crash_execution_or_db_persistence(self) -> None:
        exp = self._base_exploration(
            homepage_headings=[HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")]
        )
        plan = TestPlan(
            url=exp.url,
            scope="headings",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Failed heading triggers screenshot error.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    title="Verify homepage heading",
                    description="Fails because heading element missing on page.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="functional",
                    priority="high",
                    steps=["Verify heading Welcome to the-internet is visible"],
                    expected_result="Heading Welcome to the-internet is visible",
                    locator_hints=["h1:has-text('Welcome to the-internet')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    verification_status="proposed",
                )
            ],
        )
        pages = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {},
            }
        }
        cm, _ = _mock_async_playwright(pages, screenshot_error=OSError("disk full during screenshot write"))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration=exp,
                    test_plan=plan,
                    test_ids=["TC-001"],
                    settings=self.settings,
                )
            )
        res = summary.results[0]
        self.assertEqual(res.status, "failed")
        self.assertEqual(res.failure_classification, "website_failure")
        self.assertIsNone(res.screenshot_path)
        self.assertIsNotNone(res.screenshot_error)
        self.assertIn("disk full", res.screenshot_error or "")

        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            repo.save_exploration(exp, scope="headings")
            repo.save_test_plan(plan)
            repo.save_execution(summary)
            session.commit()

            reloaded = repo.get_execution(summary.execution_id)
            self.assertEqual(reloaded.summary.results[0].screenshot_error, res.screenshot_error)
            ev_rows = session.scalars(
                sa.select(EvidenceRecord).where(EvidenceRecord.execution_record_id == reloaded.id)
            ).all()
            self.assertEqual(len(ev_rows), 1)
            self.assertEqual(ev_rows[0].evidence_type, "execution_outcome")
            self.assertIsNone(ev_rows[0].artifact_path)
            self.assertEqual(ev_rows[0].metadata_payload.get("screenshot_error"), res.screenshot_error)

    def test_6_and_7_and_8_evidence_persistence_and_no_duplicates(self) -> None:
        exp = self._base_exploration(
            homepage_headings=[HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")]
        )
        plan = TestPlan(
            url=exp.url,
            scope="functional",
            model="gemini-3.5-flash-lite",
            exploration_id=exp.exploration_id,
            summary="Persistence test plan.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    title="Passed test",
                    description="Passed heading check.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="functional",
                    priority="high",
                    steps=["Verify heading Welcome to the-internet is visible"],
                    expected_result="Heading Welcome to the-internet is visible",
                    locator_hints=["h1:has-text('Welcome to the-internet')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                ),
                TestCase(
                    test_id="TC-002",
                    title="Failed test",
                    description="Failed assertion.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="functional",
                    priority="medium",
                    steps=["Verify heading Missing is visible"],
                    expected_result="Heading Missing is visible",
                    locator_hints=[],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                ),
                TestCase(
                    test_id="TC-003",
                    title="Blocked precheck test",
                    description="Manual review test.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="accessibility",
                    priority="low",
                    steps=["Check alt attributes"],
                    expected_result="Images have alt attributes",
                    execution_readiness="manual_review_required",
                    manual_review_required=True,
                ),
            ],
        )
        shot_file = self._base / "executions" / "exec_ev_001" / "TC-002.png"
        shot_file.parent.mkdir(parents=True, exist_ok=True)
        shot_file.write_bytes(b"\x89PNG\r\n\x1a\npng-bytes")

        summary = ExecutionSummary(
            execution_id="exec_ev_001",
            exploration_id=exp.exploration_id,
            url=exp.url,
            requested_test_ids=["TC-001", "TC-002", "TC-003"],
            total_requested=3,
            attempted_count=2,
            completed_count=2,
            executed_count=2,
            passed_count=1,
            failed_count=1,
            blocked_count=1,
            automation_errors=0,
            total_duration_ms=42.0,
            results=[
                TestExecutionResult(
                    test_id="TC-001",
                    title="Passed test",
                    execution_readiness="deterministic_executable",
                    status="passed",
                    verification_status="passed",
                    attempted=True,
                    executed=True,
                    completed=True,
                    duration_ms=12.0,
                    page_url="https://the-internet.herokuapp.com/",
                    expected_summary="Heading Welcome to the-internet is visible",
                    actual_summary="Heading verified",
                    failure_origin="none",
                    failure_classification="none",
                    executed_assertions=["assert_heading_visible"],
                    step_results=[
                        TestStepResult(
                            step_number=1,
                            instruction="Verify heading Welcome to the-internet is visible",
                            action="assert_heading_visible",
                            target="h1:has-text('Welcome to the-internet')",
                            status="passed",
                            expected="Welcome to the-internet",
                            actual="Welcome to the-internet",
                            duration_ms=12.0,
                        )
                    ],
                ),
                TestExecutionResult(
                    test_id="TC-002",
                    title="Failed test",
                    execution_readiness="deterministic_executable",
                    status="failed",
                    verification_status="failed",
                    attempted=True,
                    executed=True,
                    completed=True,
                    duration_ms=15.0,
                    page_url="https://the-internet.herokuapp.com/",
                    expected_summary="Heading Missing is visible",
                    actual_summary="Heading not found",
                    screenshot_path=str(shot_file),
                    failure_origin="website_failure",
                    failure_classification="website_failure",
                    error_details="Expected element not found",
                    executed_assertions=["assert_heading_visible"],
                ),
                TestExecutionResult(
                    test_id="TC-003",
                    title="Blocked precheck test",
                    execution_readiness="manual_review_required",
                    status="blocked",
                    verification_status="proposed",
                    attempted=False,
                    executed=False,
                    completed=False,
                    duration_ms=0.0,
                    page_url="https://the-internet.herokuapp.com/",
                    expected_summary="Images have alt attributes",
                    actual_summary="Blocked for manual review",
                    failure_origin="blocked_precheck",
                    failure_classification="safety_blocked",
                    error_details="Manual review required",
                ),
            ],
        )

        with self.session_factory() as session:
            repo = PersistenceRepository(session)
            repo.save_exploration(exp, scope="headings")
            repo.save_test_plan(plan)
            repo.save_execution(summary)
            session.commit()

            # Re-saving the same execution must remain idempotent without duplicate EvidenceRecord rows.
            repo.save_execution(summary)
            session.commit()

            exec_row = session.scalar(sa.select(TestExecutionRecord).where(TestExecutionRecord.execution_id == "exec_ev_001"))
            assert exec_row is not None
            ev_rows = session.scalars(
                sa.select(EvidenceRecord)
                .where(EvidenceRecord.execution_record_id == exec_row.id)
                .order_by(EvidenceRecord.test_id.asc())
            ).all()

            self.assertEqual([ev.test_id for ev in ev_rows], ["TC-001", "TC-002", "TC-003"])
            by_tid = {ev.test_id: ev for ev in ev_rows}

            # Passed outcome persisted with execution_outcome and zero binary payloads
            self.assertEqual(by_tid["TC-001"].evidence_type, "execution_outcome")
            self.assertEqual(by_tid["TC-001"].provenance, "runtime_artifact")
            self.assertIsNone(by_tid["TC-001"].artifact_path)
            self.assertEqual(by_tid["TC-001"].metadata_payload.get("status"), "passed")

            # Failed outcome persisted with failure_screenshot metadata (path + byte size, no PNG bytes inside metadata)
            self.assertEqual(by_tid["TC-002"].evidence_type, "failure_screenshot")
            self.assertEqual(by_tid["TC-002"].artifact_path, str(shot_file))
            self.assertEqual(by_tid["TC-002"].mime_type, "image/png")
            self.assertGreater(by_tid["TC-002"].file_size_bytes or 0, 0)
            self.assertNotIn("png-bytes", json.dumps(by_tid["TC-002"].metadata_payload))

            # Blocked precheck outcome persisted with execution_outcome and no screenshot artifact
            self.assertEqual(by_tid["TC-003"].evidence_type, "execution_outcome")
            self.assertIsNone(by_tid["TC-003"].artifact_path)
            self.assertEqual(by_tid["TC-003"].metadata_payload.get("status"), "blocked")


if __name__ == "__main__":
    unittest.main()
