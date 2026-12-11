"""Mocked unit tests for Phase 4 deterministic Playwright execution and TestPlan persistence."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
from playwright.async_api import Error as PlaywrightError

from app.config import Settings, get_settings
from app.main import app
from app.runtime import (
    event_loop_supports_subprocesses,
    proactor_loop_factory,
)
from app.schemas import (
    ButtonInfo,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    TestCase,
    TestPlan,
    WebsiteExploration,
)
from app.services.exploration_store import ExplorationStore
from app.services.gemini import generate_test_plan_from_exploration
from app.services.playwright_executor import _compile_test_case_steps, execute_test_cases
from app.services.step_grounding import assess_deterministic_readiness, build_evidence_index
from app.services.test_plan_store import TestPlanStore
from app.services.tinyfish import _normalize_form


@dataclass
class _FakeElementState:
    count: int = 1
    visible: bool = True
    text: str = ""
    attrs: dict[str, str | None] = field(default_factory=dict)
    checked: bool = False
    click_url: str | None = None
    raise_on_count: Exception | None = None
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
        state = self._state()
        if state.raise_on_count is not None:
            raise state.raise_on_count
        return state.count

    async def is_visible(self) -> bool:
        return self._state().visible

    async def inner_text(self) -> str:
        return self._state().text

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
    def __init__(self, pages_by_url: dict[str, dict[str, Any]] | None = None) -> None:
        self.url: str = "about:blank"
        self._pages_by_url = pages_by_url or {}
        self.elements: dict[str, _FakeElementState] = {}
        self.default_timeout: int = 10000
        self.screenshots: list[str] = []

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
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake-screenshot")
        self.screenshots.append(path)


def _mock_async_playwright(pages_by_url: dict[str, dict[str, Any]] | None = None, *, launch_error: Exception | None = None):
    created_pages: list[_FakePage] = []
    created_contexts: list[MagicMock] = []

    async def _new_page():
        page = _FakePage(pages_by_url)
        created_pages.append(page)
        return page

    async def _new_context():
        ctx = MagicMock()
        ctx.new_page = AsyncMock(side_effect=_new_page)
        ctx.close = AsyncMock(return_value=None)
        created_contexts.append(ctx)
        return ctx

    browser = MagicMock()
    browser.new_context = AsyncMock(side_effect=_new_context)
    browser.close = AsyncMock(return_value=None)

    playwright_obj = MagicMock()
    if launch_error is not None:
        playwright_obj.chromium.launch = AsyncMock(side_effect=launch_error)
    else:
        playwright_obj.chromium.launch = AsyncMock(return_value=browser)

    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=playwright_obj)
    cm.__aexit__ = AsyncMock(return_value=None)
    cm.created_contexts = created_contexts
    return cm, created_pages


class Phase4PlaywrightExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self.settings = Settings(
            gemini_api_key="test-gemini-secret-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-secret-key",
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_headless=True,
            playwright_timeout_ms=5000,
        )
        self.client = TestClient(app)
        app.dependency_overrides[get_settings] = lambda: self.settings

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self._temp_dir.cleanup()

    def _sample_exploration(self) -> WebsiteExploration:
        return WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            title="The Internet",
            navigation=[
                LinkInfo(
                    text="Form Authentication",
                    text_evidence="explicit_dom",
                    url="https://the-internet.herokuapp.com/login",
                    href_evidence="explicit_dom",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                )
            ],
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet", "Available Examples"],
                    heading_items=[
                        HeadingInfo(
                            text="Welcome to the-internet",
                            tag="h1",
                            page_url="https://the-internet.herokuapp.com/",
                            tag_evidence="explicit_dom",
                        ),
                        HeadingInfo(
                            text="Available Examples",
                            tag="h2",
                            page_url="https://the-internet.herokuapp.com/",
                            tag_evidence="explicit_dom",
                        ),
                    ],
                    links=[
                        LinkInfo(
                            text="Form Authentication",
                            text_evidence="explicit_dom",
                            url="https://the-internet.herokuapp.com/login",
                            href_evidence="explicit_dom",
                            link_type="internal",
                            page_url="https://the-internet.herokuapp.com/",
                        )
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/login",
                    title="The Internet",
                    headings=["Login Page"],
                    heading_items=[
                        HeadingInfo(
                            text="Login Page",
                            tag="h2",
                            page_url="https://the-internet.herokuapp.com/login",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    forms=[
                        FormInfo(
                            form_name="login",
                            page_url="https://the-internet.herokuapp.com/login",
                            fields=[
                                FieldInfo(
                                    tag="input",
                                    tag_evidence="explicit_dom",
                                    name="username",
                                    name_evidence="explicit_dom",
                                    type="text",
                                    type_evidence="explicit_dom",
                                    required=True,
                                    required_evidence="explicit_dom",
                                ),
                                FieldInfo(
                                    tag="input",
                                    tag_evidence="explicit_dom",
                                    name="password",
                                    name_evidence="explicit_dom",
                                    type="password",
                                    type_evidence="explicit_dom",
                                    required=True,
                                    required_evidence="explicit_dom",
                                ),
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
                            element_type="button",
                        )
                    ],
                    interactive_elements=[
                        "[/login] Input: username (type=text, required)",
                        "[/login] Input: password (type=password, required)",
                        "[/login] Button: Login (submit)",
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (id=checkbox1, unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (id=checkbox2, checked)",
                    ],
                ),
            ],
            interactive_elements=[
                "[/checkboxes] Checkbox: checkbox 1 (id=checkbox1, unchecked)",
                "[/checkboxes] Checkbox: checkbox 2 (id=checkbox2, checked)",
            ],
        )

    def _sample_test_plan(self) -> TestPlan:
        return TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="homepage, login, and checkboxes",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            summary="Proposed grounded test plan covering homepage, login fields, and checkboxes.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    title="Homepage heading and link navigation",
                    description="Open homepage, verify heading, and follow Form Authentication link to /login.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="navigation",
                    priority="high",
                    steps=[
                        "Open https://the-internet.herokuapp.com/",
                        "Verify heading 'Welcome to the-internet' is visible",
                        "Click 'Form Authentication' link",
                        "Assert current URL is https://the-internet.herokuapp.com/login",
                    ],
                    expected_result="Homepage heading is visible and navigation lands on /login.",
                    locator_hints=[
                        "h1:has-text('Welcome to the-internet')",
                        "a:has-text('Form Authentication')",
                    ],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["Welcome to the-internet", "Form Authentication"],
                ),
                TestCase(
                    test_id="TC-002",
                    title="Login inputs and button visibility",
                    description="Verify username/password required attributes and Login button visibility on /login.",
                    page_url="https://the-internet.herokuapp.com/login",
                    category="forms",
                    priority="high",
                    steps=[
                        "Open https://the-internet.herokuapp.com/login",
                        "Inspect username and password inputs and verify required attribute",
                        "Verify Login button is visible",
                    ],
                    expected_result="Inputs are visible and required; Login button is visible.",
                    locator_hints=[
                        "input[name='username']",
                        "input[name='password']",
                        "button[type='submit']",
                    ],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["username", "password", "Login"],
                ),
                TestCase(
                    test_id="TC-003",
                    title="Ambiguous checkbox locator detection",
                    description="Inspect checkboxes page without specifying which ordered checkbox to assert.",
                    page_url="https://the-internet.herokuapp.com/checkboxes",
                    category="functional",
                    priority="medium",
                    steps=[
                        "Open https://the-internet.herokuapp.com/checkboxes",
                        "Verify checkbox default state is unchecked",
                    ],
                    expected_result="Checkbox state is verified or flagged if ambiguous.",
                    locator_hints=["input[type='checkbox']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["checkbox 1"],
                ),
                TestCase(
                    test_id="TC-004",
                    title="Single grounded checkbox assertion",
                    description="Verify specific checkbox #cb1 default unchecked state on /checkboxes.",
                    page_url="https://the-internet.herokuapp.com/checkboxes",
                    category="functional",
                    priority="medium",
                    steps=[
                        "Open https://the-internet.herokuapp.com/checkboxes",
                        "Verify checkbox 1 default state is unchecked",
                    ],
                    expected_result="Checkbox 1 is unchecked by default.",
                    locator_hints=["input[type='checkbox']#checkbox1"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["checkbox 1"],
                ),
                TestCase(
                    test_id="TC-005",
                    title="Manual review login submission scenario",
                    description="Requires valid credentials and manual setup before authenticating.",
                    page_url="https://the-internet.herokuapp.com/login",
                    category="authentication",
                    priority="medium",
                    steps=["Enter valid credentials and submit login form."],
                    expected_result="Authenticated area loads.",
                    locator_hints=[],
                    execution_readiness="manual_setup_required",
                    manual_review_required=True,
                    manual_review_reason="Credentials required.",
                    referenced_elements=["login"],
                ),
                TestCase(
                    test_id="TC-006",
                    title="Unsafe credential step inside test",
                    description="Contains unsafe credential entry that must be blocked in Phase 4.",
                    page_url="https://the-internet.herokuapp.com/login",
                    category="authentication",
                    priority="low",
                    steps=[
                        "Open https://the-internet.herokuapp.com/login",
                        "Enter username and password and click Login button",
                    ],
                    expected_result="Must be blocked by Phase 4 safety checks.",
                    locator_hints=["input[name='username']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["username"],
                ),
            ],
        )

    def _seed_stores(self) -> tuple[ExplorationStore, TestPlanStore]:
        exp_store = ExplorationStore(self.settings.exploration_store_dir)
        exp_store.save(self._sample_exploration(), scope="homepage, login, checkboxes")
        plan_store = TestPlanStore(self.settings.test_plan_store_dir)
        plan_store.save(self._sample_test_plan())
        return exp_store, plan_store

    def _fake_site_map(self, *, missing_heading: bool = False) -> dict[str, dict[str, Any]]:
        return {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "h1:has-text('Welcome to the-internet')": _FakeElementState(
                        count=0 if missing_heading else 1,
                        visible=not missing_heading,
                        text="" if missing_heading else "Welcome to the-internet",
                    ),
                    "a:has-text('Form Authentication')": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"href": "/login"},
                        click_url="https://the-internet.herokuapp.com/login",
                    ),
                },
            },
            "https://the-internet.herokuapp.com/login": {
                "status": 200,
                "elements": {
                    "input[name='username']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"type": "text", "required": ""},
                    ),
                    "input[name='password']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"type": "password", "required": ""},
                    ),
                    "button[type='submit']": _FakeElementState(count=1, visible=True),
                },
            },
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "input[type='checkbox']": _FakeElementState(count=2, visible=True),
                    "input[type='checkbox']#checkbox1": _FakeElementState(
                        count=1,
                        visible=True,
                        checked=False,
                    ),
                },
            },
        }

    def test_execute_endpoint_requires_explicit_test_ids_and_saved_plan(self) -> None:
        exp_store = ExplorationStore(self.settings.exploration_store_dir)
        exp_store.save(self._sample_exploration(), scope="homepage")

        # Missing test plan returns 404
        r_no_plan = self.client.post(
            "/api/tests/execute",
            json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": ["TC-001"]},
        )
        self.assertEqual(r_no_plan.status_code, 404)

        # Empty test_ids rejected (never auto-runs all 6 tests)
        r_empty = self.client.post(
            "/api/tests/execute",
            json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": []},
        )
        self.assertEqual(r_empty.status_code, 422)

        # Unknown test_id rejected with 422
        TestPlanStore(self.settings.test_plan_store_dir).save(self._sample_test_plan())
        r_unknown = self.client.post(
            "/api/tests/execute",
            json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": ["TC-999"]},
        )
        self.assertEqual(r_unknown.status_code, 422)

    def test_execute_selected_deterministic_tests_updates_only_executed_statuses(self) -> None:
        _, plan_store = self._seed_stores()
        cm, _ = _mock_async_playwright(self._fake_site_map())

        # Before execution, all cases start as verification_status="proposed"
        initial_plan = plan_store.get("exp_cc4d12612bae438d").test_plan
        self.assertTrue(all(tc.verification_status == "proposed" for tc in initial_plan.test_cases))

        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            resp = self.client.post(
                "/api/tests/execute",
                json={
                    "exploration_id": "exp_cc4d12612bae438d",
                    "test_ids": ["TC-001", "TC-002", "TC-004"],
                },
            )

        self.assertEqual(resp.status_code, 200)
        summary = resp.json()
        self.assertEqual(summary["total_requested"], 3)
        self.assertEqual(summary["executed_count"], 3)
        self.assertEqual(summary["passed_count"], 3)
        self.assertEqual(summary["failed_count"], 0)
        self.assertEqual(summary["blocked_count"], 0)

        by_id = {r["test_id"]: r for r in summary["results"]}
        self.assertEqual(by_id["TC-001"]["verification_status"], "passed")
        self.assertEqual(by_id["TC-001"]["step_results"][1]["action"], "assert_heading_visible")
        self.assertEqual(by_id["TC-001"]["step_results"][2]["action"], "navigate")
        self.assertEqual(by_id["TC-001"]["step_results"][3]["action"], "assert_url")
        self.assertEqual(by_id["TC-002"]["step_results"][1]["action"], "assert_input_visible")
        self.assertEqual(by_id["TC-002"]["step_results"][2]["action"], "assert_button_visible")
        self.assertEqual(by_id["TC-004"]["step_results"][1]["action"], "assert_checkbox_state")

        # Verify persistence updated only executed tests while unexecuted tests stayed 'proposed'
        updated_plan = plan_store.get("exp_cc4d12612bae438d").test_plan
        updated_status = {tc.test_id: tc.verification_status for tc in updated_plan.test_cases}
        self.assertEqual(updated_status["TC-001"], "passed")
        self.assertEqual(updated_status["TC-002"], "passed")
        self.assertEqual(updated_status["TC-004"], "passed")
        self.assertEqual(updated_status["TC-003"], "proposed")
        self.assertEqual(updated_status["TC-005"], "proposed")

    def test_ambiguous_elements_manual_review_and_safety_steps_are_blocked(self) -> None:
        _, plan_store = self._seed_stores()
        cm, _ = _mock_async_playwright(self._fake_site_map())

        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            resp = self.client.post(
                "/api/tests/execute",
                json={
                    "exploration_id": "exp_cc4d12612bae438d",
                    "test_ids": ["TC-003", "TC-005", "TC-006"],
                },
            )

        self.assertEqual(resp.status_code, 200)
        summary = resp.json()
        self.assertEqual(summary["total_requested"], 3)
        self.assertEqual(summary["blocked_count"], 3)
        self.assertEqual(summary["passed_count"], 0)
        self.assertEqual(summary["failed_count"], 0)

        by_id = {r["test_id"]: r for r in summary["results"]}
        # TC-003: Ambiguous element count == 2
        self.assertTrue(by_id["TC-003"]["executed"])
        self.assertEqual(by_id["TC-003"]["status"], "blocked")
        self.assertEqual(by_id["TC-003"]["failure_origin"], "blocked_ambiguous")
        self.assertEqual(by_id["TC-003"]["step_results"][1]["error_category"], "ambiguous_element")

        # TC-005: Manual review not executed at all -> stays 'proposed'
        self.assertFalse(by_id["TC-005"]["executed"])
        self.assertEqual(by_id["TC-005"]["status"], "blocked")
        self.assertEqual(by_id["TC-005"]["verification_status"], "proposed")
        self.assertEqual(by_id["TC-005"]["failure_origin"], "blocked_precheck")

        # TC-006: Credential/submit step blocked by safety check -> stays 'proposed'
        self.assertFalse(by_id["TC-006"]["executed"])
        self.assertEqual(by_id["TC-006"]["status"], "blocked")
        self.assertEqual(by_id["TC-006"]["verification_status"], "proposed")
        self.assertEqual(by_id["TC-006"]["failure_origin"], "blocked_safety")

        updated_status = {
            tc.test_id: tc.verification_status
            for tc in plan_store.get("exp_cc4d12612bae438d").test_plan.test_cases
        }
        self.assertEqual(updated_status["TC-005"], "proposed")
        self.assertEqual(updated_status["TC-006"], "proposed")

    def test_website_failure_captures_screenshot_and_distinguishes_automation_error(self) -> None:
        _, plan_store = self._seed_stores()

        # 1. Website failure (missing expected heading) -> status="failed", verification_status="failed", screenshot saved
        cm_fail, _ = _mock_async_playwright(self._fake_site_map(missing_heading=True))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_fail),
        ):
            r_web_fail = self.client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": ["TC-001"]},
            )
        self.assertEqual(r_web_fail.status_code, 200)
        web_summary = r_web_fail.json()
        self.assertEqual(web_summary["attempted_count"], 1)
        self.assertEqual(web_summary["completed_count"], 1)
        self.assertEqual(web_summary["failed_count"], 1)
        self.assertEqual(web_summary["assertion_failure_count"], 1)
        self.assertEqual(web_summary["automation_error_count"], 0)
        res_web = web_summary["results"][0]
        self.assertTrue(res_web["executed"])
        self.assertTrue(res_web["attempted"])
        self.assertTrue(res_web["completed"])
        self.assertEqual(res_web["status"], "failed")
        self.assertEqual(res_web["verification_status"], "failed")
        self.assertEqual(res_web["failure_origin"], "website_failure")
        self.assertEqual(res_web["step_results"][1]["error_category"], "website_failure")
        self.assertEqual(res_web["step_results"][2]["status"], "skipped")
        self.assertIsNotNone(res_web["screenshot_path"])
        self.assertTrue(Path(res_web["screenshot_path"]).is_file())
        self.assertEqual(
            plan_store.get("exp_cc4d12612bae438d").test_plan.test_cases[0].verification_status,
            "failed",
        )

        # 2. Browser launch automation error (NotImplementedError / PlaywrightError) -> status="error",
        #    NOT marked failed, verification_status stays "proposed"
        cm_auto, _ = _mock_async_playwright(launch_error=NotImplementedError())
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_auto),
        ):
            r_auto_fail = self.client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": ["TC-002"]},
            )
        self.assertEqual(r_auto_fail.status_code, 200)
        auto_summary = r_auto_fail.json()
        self.assertEqual(auto_summary["attempted_count"], 1)
        self.assertEqual(auto_summary["completed_count"], 0)
        self.assertEqual(auto_summary["executed_count"], 0)
        self.assertEqual(auto_summary["failed_count"], 0)
        self.assertEqual(auto_summary["assertion_failure_count"], 0)
        self.assertEqual(auto_summary["automation_error_count"], 1)
        res_auto = auto_summary["results"][0]
        self.assertFalse(res_auto["executed"])
        self.assertTrue(res_auto["attempted"])
        self.assertFalse(res_auto["completed"])
        self.assertEqual(res_auto["status"], "error")
        self.assertEqual(res_auto["verification_status"], "proposed")
        self.assertEqual(res_auto["failure_origin"], "automation_error")
        self.assertEqual(res_auto["step_results"][0]["status"], "error")
        self.assertEqual(res_auto["step_results"][0]["error_category"], "automation_error")
        self.assertEqual(
            plan_store.get("exp_cc4d12612bae438d").test_plan.test_cases[1].verification_status,
            "proposed",
        )

    def test_windows_proactor_loop_compatibility_and_cleanup_on_success_and_failure(self) -> None:
        if sys.platform == "win32":
            loop_from_factory = proactor_loop_factory(use_subprocess=True)()
            try:
                self.assertIsInstance(loop_from_factory, asyncio.ProactorEventLoop)
            finally:
                loop_from_factory.close()

        exploration = self._sample_exploration()
        plan = self._sample_test_plan()

        # 1. Verify native ProactorEventLoop runs directly and cleans up browser/context on success
        cm_ok, _ = _mock_async_playwright(self._fake_site_map())
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ok),
        ):
            if sys.platform == "win32":
                summary_ok = asyncio.run(
                    execute_test_cases(exploration, plan, ["TC-001"], settings=self.settings),
                    loop_factory=asyncio.ProactorEventLoop,
                )
                self.assertEqual(summary_ok.event_loop_class, "ProactorEventLoop")
            else:
                summary_ok = asyncio.run(
                    execute_test_cases(exploration, plan, ["TC-001"], settings=self.settings)
                )
        self.assertEqual(summary_ok.passed_count, 1)
        pw_ok = cm_ok.__aenter__.return_value
        browser_ok = pw_ok.chromium.launch.return_value
        self.assertEqual(len(cm_ok.created_contexts), 1)
        cm_ok.created_contexts[0].close.assert_awaited_once()
        browser_ok.close.assert_awaited_once()
        cm_ok.__aexit__.assert_awaited_once()

        # 2. Verify mid-execution crash cleans up browser/context and preserves verification_status="proposed"
        cm_crash, _ = _mock_async_playwright(self._fake_site_map())
        pw_crash = cm_crash.__aenter__.return_value
        broken_browser = MagicMock()
        broken_ctx = MagicMock()
        broken_ctx.new_page = AsyncMock(side_effect=PlaywrightError("Target closed unexpectedly"))
        broken_ctx.close = AsyncMock(return_value=None)
        broken_browser.new_context = AsyncMock(return_value=broken_ctx)
        broken_browser.close = AsyncMock(return_value=None)
        pw_crash.chromium.launch = AsyncMock(return_value=broken_browser)

        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_crash),
        ):
            summary_crash = asyncio.run(
                execute_test_cases(exploration, plan, ["TC-001"], settings=self.settings)
            )
        self.assertEqual(summary_crash.automation_error_count, 1)
        self.assertEqual(summary_crash.failed_count, 0)
        self.assertEqual(summary_crash.results[0].status, "error")
        self.assertEqual(summary_crash.results[0].verification_status, "proposed")
        broken_ctx.close.assert_awaited()
        broken_browser.close.assert_awaited()
        cm_crash.__aexit__.assert_awaited()

        # 3. Verify incompatible SelectorEventLoop triggers dedicated ProactorEventLoop isolation
        if sys.platform == "win32":
            observed_loops: list[type] = []
            cm_sel, _ = _mock_async_playwright(self._fake_site_map())
            orig_aenter = cm_sel.__aenter__

            async def _recording_aenter():
                observed_loops.append(type(asyncio.get_running_loop()))
                return await orig_aenter()

            cm_sel.__aenter__ = AsyncMock(side_effect=_recording_aenter)

            async def _run_under_selector():
                loop = asyncio.get_running_loop()
                self.assertFalse(event_loop_supports_subprocesses(loop))
                return await execute_test_cases(
                    exploration,
                    plan,
                    ["TC-001"],
                    settings=self.settings,
                )

            with (
                patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
                patch("app.services.playwright_executor.async_playwright", return_value=cm_sel),
            ):
                summary_sel = asyncio.run(_run_under_selector(), loop_factory=asyncio.SelectorEventLoop)

            self.assertEqual(summary_sel.passed_count, 1)
            self.assertEqual(summary_sel.event_loop_class, "ProactorEventLoop")
            self.assertEqual(observed_loops, [asyncio.ProactorEventLoop])

    def test_unsupported_natural_language_not_executed_as_code(self) -> None:
        exploration = self._sample_exploration()
        plan = self._sample_test_plan()
        custom_tc = TestCase(
            test_id="TC-007",
            title="Unsupported instruction handling",
            description="Ensure arbitrary natural language commands are never evaluated as code.",
            page_url="https://the-internet.herokuapp.com/",
            category="functional",
            priority="low",
            steps=["Evaluate arbitrary javascript alert(1) in console"],
            expected_result="Must be safely blocked.",
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet"],
        )
        plan.test_cases.append(custom_tc)
        cm, _ = _mock_async_playwright(self._fake_site_map())

        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-007"],
                    settings=self.settings,
                )
            )
        self.assertEqual(summary.blocked_count, 1)
        res = summary.results[0]
        self.assertEqual(res.status, "blocked")
        self.assertEqual(res.failure_origin, "blocked_ambiguous")
        self.assertEqual(res.step_results[0].error_category, "unsupported_step")

    def test_generate_from_exploration_persists_plan_for_execute(self) -> None:
        exp_store = ExplorationStore(self.settings.exploration_store_dir)
        exp_store.save(self._sample_exploration(), scope="homepage rendering")

        generated_payload = {
            "summary": "Proposed grounded test plan persisted for execution.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify homepage heading",
                    "description": "Open homepage and check heading Welcome to the-internet is visible.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Verify heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "Heading Welcome to the-internet is visible.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Assert heading text.",
                    "assumptions": [],
                }
            ],
        }
        mock_aio = MagicMock()
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(generated_payload))
        )
        mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
        mock_aio.__aexit__ = AsyncMock(return_value=None)
        mock_genai = MagicMock(aio=mock_aio)

        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            gen_resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )
        self.assertEqual(gen_resp.status_code, 200)
        plan_store = TestPlanStore(self.settings.test_plan_store_dir)
        persisted = plan_store.get("exp_cc4d12612bae438d")
        self.assertEqual(persisted.test_plan.test_cases[0].verification_status, "proposed")

        cm, _ = _mock_async_playwright(self._fake_site_map())
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            exec_resp = self.client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_cc4d12612bae438d", "test_ids": ["TC-001"]},
            )
        self.assertEqual(exec_resp.status_code, 200)
        self.assertEqual(exec_resp.json()["passed_count"], 1)
        self.assertEqual(
            plan_store.get("exp_cc4d12612bae438d").test_plan.test_cases[0].verification_status,
            "passed",
        )

    def test_grounded_internal_link_navigation_via_exploration_links_and_blocks_uninspected_or_cross_origin(self) -> None:
        # Reproduce TC-002: link 'Checkboxes' is in exploration.links (homepage.links is empty)
        # while /checkboxes IS in exploration.pages.
        exploration = WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            title="The Internet",
            links=[
                LinkInfo(
                    text="Checkboxes",
                    url="https://the-internet.herokuapp.com/checkboxes",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                ),
                LinkInfo(
                    text="Status Codes",
                    url="https://the-internet.herokuapp.com/status_codes",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                ),
                LinkInfo(
                    text="Elemental Selenium",
                    url="https://external-docs.example.org/",
                    link_type="external",
                    page_url="https://the-internet.herokuapp.com/",
                ),
            ],
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet"],
                    links=[],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (checked)",
                    ],
                ),
            ],
        )

        plan = TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="navigation",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            summary="Navigation tests for grounded, uninspected, and cross-origin links.",
            test_cases=[
                TestCase(
                    test_id="TC-002",
                    title="Verify Navigation to Checkboxes Page",
                    description="Navigate to homepage and follow Checkboxes link to /checkboxes.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="navigation",
                    priority="high",
                    steps=[
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Click on the 'Checkboxes' link",
                    ],
                    expected_result="Browser lands on /checkboxes.",
                    locator_hints=["a[href='/checkboxes']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["Checkboxes"],
                ),
                TestCase(
                    test_id="TC-UNINSPECTED",
                    title="Uninspected route link remains blocked",
                    description="Attempt to follow internal link whose destination page was never inspected.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="navigation",
                    priority="medium",
                    steps=[
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Click on the 'Status Codes' link",
                    ],
                    expected_result="Must remain blocked because /status_codes was not inspected.",
                    locator_hints=["a[href='/status_codes']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["Status Codes"],
                ),
                TestCase(
                    test_id="TC-CROSS",
                    title="Cross-origin link remains blocked",
                    description="Attempt to follow external or cross-origin href.",
                    page_url="https://the-internet.herokuapp.com/",
                    category="navigation",
                    priority="low",
                    steps=[
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Click on the 'Elemental Selenium' link",
                    ],
                    expected_result="Must be blocked as cross-origin.",
                    locator_hints=["a[href='/checkboxes']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["Elemental Selenium"],
                ),
            ],
        )

        site_map = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"href": "/checkboxes"},
                        click_url="https://the-internet.herokuapp.com/checkboxes",
                    ),
                    "a[href='/status_codes']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"href": "/status_codes"},
                        click_url="https://the-internet.herokuapp.com/status_codes",
                    ),
                },
            },
            "https://the-internet.herokuapp.com/checkboxes": {"status": 200, "elements": {}},
        }
        cm, _ = _mock_async_playwright(site_map)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-002", "TC-UNINSPECTED", "TC-CROSS"],
                    settings=self.settings,
                )
            )

        by_id = {r.test_id: r for r in summary.results}
        self.assertEqual(by_id["TC-002"].status, "passed")
        self.assertEqual(by_id["TC-002"].verification_status, "passed")
        self.assertEqual(by_id["TC-002"].step_results[1].action, "navigate")

        self.assertEqual(by_id["TC-UNINSPECTED"].status, "blocked")
        self.assertEqual(by_id["TC-UNINSPECTED"].verification_status, "proposed")
        self.assertEqual(by_id["TC-UNINSPECTED"].failure_origin, "blocked_ambiguous")

        self.assertEqual(by_id["TC-CROSS"].status, "blocked")
        self.assertEqual(by_id["TC-CROSS"].verification_status, "proposed")
        self.assertEqual(by_id["TC-CROSS"].step_results[1].error_category, "safety_blocked")

        # Also verify runtime cross-origin href attribute hijack is blocked before clicking
        hijacked_site = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"href": "https://evil.example.org/checkboxes"},
                    )
                },
            }
        }
        cm_hijack, _ = _mock_async_playwright(hijacked_site)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_hijack),
        ):
            hijack_summary = asyncio.run(
                execute_test_cases(exploration, plan, ["TC-002"], settings=self.settings)
            )
        self.assertEqual(hijack_summary.results[0].status, "blocked")
        self.assertEqual(hijack_summary.results[0].step_results[1].error_category, "safety_blocked")

    def test_checkbox_indexed_locators_only_when_evidence_establishes_order(self) -> None:
        ordered_exploration = WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (checked)",
                    ],
                )
            ],
        )
        tc_005 = TestCase(
            test_id="TC-005",
            title="Verify Checkbox Default States on Checkboxes Page",
            description="Check ordered default states of Checkbox 1 and Checkbox 2.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Navigate to https://the-internet.herokuapp.com/checkboxes",
                "Inspect the initial state of Checkbox 1",
                "Inspect the initial state of Checkbox 2",
            ],
            expected_result="Checkbox 1 is unchecked and Checkbox 2 is checked.",
            locator_hints=["input[type='checkbox']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["checkbox 1", "checkbox 2"],
        )
        plan = TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="checkboxes",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            summary="Checkbox order grounding verification.",
            test_cases=[tc_005],
        )

        # 1. Valid DOM count == 2 and states match ordered evidence -> passes
        site_ok = {
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "input[type='checkbox']": _FakeElementState(
                        count=2,
                        visible=True,
                        indexed_states=[
                            _FakeElementState(count=1, visible=True, checked=False),
                            _FakeElementState(count=1, visible=True, checked=True),
                        ],
                    )
                },
            }
        }
        cm_ok, _ = _mock_async_playwright(site_ok)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ok),
        ):
            summary_ok = asyncio.run(
                execute_test_cases(ordered_exploration, plan, ["TC-005"], settings=self.settings)
            )
        self.assertEqual(summary_ok.passed_count, 1)
        self.assertEqual(summary_ok.results[0].verification_status, "passed")
        self.assertIn("nth=0", summary_ok.results[0].step_results[1].target or "")
        self.assertIn("nth=1", summary_ok.results[0].step_results[2].target or "")

        # 2. DOM count mismatch (3 checkboxes in DOM vs 2 in exploration evidence) -> blocked
        site_mismatch = {
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "input[type='checkbox']": _FakeElementState(count=3, visible=True)
                },
            }
        }
        cm_mismatch, _ = _mock_async_playwright(site_mismatch)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_mismatch),
        ):
            summary_mismatch = asyncio.run(
                execute_test_cases(ordered_exploration, plan, ["TC-005"], settings=self.settings)
            )
        self.assertEqual(summary_mismatch.blocked_count, 1)
        self.assertEqual(summary_mismatch.results[0].step_results[1].error_category, "ambiguous_element")

        # 3. Exploration evidence without established sequential order/states -> never guesses .nth()
        ambiguous_exploration = WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox option (state unknown)",
                        "[/checkboxes] Checkbox: second option (state unknown)",
                    ],
                )
            ],
        )
        cm_ambig, _ = _mock_async_playwright(site_ok)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ambig),
        ):
            summary_ambig = asyncio.run(
                execute_test_cases(ambiguous_exploration, plan, ["TC-005"], settings=self.settings)
            )
        self.assertEqual(summary_ambig.blocked_count, 1)
        self.assertEqual(summary_ambig.results[0].verification_status, "proposed")
        self.assertEqual(summary_ambig.results[0].step_results[1].error_category, "ambiguous_element")

    def test_server_side_readiness_downgrades_missing_locators_and_accessibility_checks(self) -> None:
        exploration = WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            links=[
                LinkInfo(
                    text="Checkboxes",
                    url="https://the-internet.herokuapp.com/checkboxes",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                )
            ],
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet", "Available Examples"],
                    heading_items=[
                        HeadingInfo(
                            text="Welcome to the-internet",
                            tag="h1",
                            page_url="https://the-internet.herokuapp.com/",
                            tag_evidence="explicit_dom",
                        ),
                        HeadingInfo(
                            text="Available Examples",
                            tag="h2",
                            page_url="https://the-internet.herokuapp.com/",
                            tag_evidence="explicit_dom",
                        ),
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (checked)",
                    ],
                ),
            ],
        )

        # Gemini mistakenly marks TC-001 (missing locators) and TC-006 (accessibility) as deterministic_executable
        gemini_payload = {
            "summary": "Generated plan testing server-side execution_readiness enforcement.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Homepage heading missing locators",
                    "description": "Verify homepage heading without supplying any heading locator.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Verify the H1 heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "Heading is visible.",
                    "locator_hints": [],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Assert heading visibility.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-001B",
                    "title": "Homepage heading with grounded locator",
                    "description": "Verify homepage heading with grounded Playwright selector.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Verify the H1 heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "Heading is visible.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Assert heading visibility.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-005",
                    "title": "Checkboxes with established exploration order",
                    "description": "Verify Checkbox 1 and Checkbox 2 default states.",
                    "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    "category": "functional",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/checkboxes",
                        "Inspect the initial state of Checkbox 1",
                        "Inspect the initial state of Checkbox 2",
                    ],
                    "expected_result": "Checkbox 1 unchecked and Checkbox 2 checked.",
                    "locator_hints": ["input[type='checkbox']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["checkbox 1", "checkbox 2"],
                    "verification_instructions": "Verify checkbox default states.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-006",
                    "title": "Accessibility skip links and heading hierarchy",
                    "description": "Verify skip link and H1->H2 heading hierarchy.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "accessibility",
                    "priority": "low",
                    "preconditions": [],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Verify presence of skip-to-content link",
                        "Verify correct heading hierarchy (H1 followed by H2)",
                    ],
                    "expected_result": "Heading hierarchy and skip link follow accessibility guidance.",
                    "locator_hints": [],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet", "Available Examples"],
                    "verification_instructions": "Manual accessibility inspection.",
                    "assumptions": [],
                },
            ],
        }

        mock_aio = MagicMock()
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(gemini_payload))
        )
        mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
        mock_aio.__aexit__ = AsyncMock(return_value=None)
        mock_genai = MagicMock(aio=mock_aio)

        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(
                    exploration,
                    "homepage, checkboxes, and accessibility",
                    settings=self.settings,
                )
            )

        by_id = {tc.test_id: tc for tc in plan.test_cases}
        # TC-001 lacked selectors -> server-side downgraded to manual_review_required
        self.assertEqual(by_id["TC-001"].execution_readiness, "manual_review_required")
        self.assertTrue(by_id["TC-001"].manual_review_required)
        # TC-001B had grounded heading selector -> remains deterministic_executable
        self.assertEqual(by_id["TC-001B"].execution_readiness, "deterministic_executable")
        self.assertFalse(by_id["TC-001B"].manual_review_required)
        # TC-005 has ordered checkbox evidence -> remains deterministic_executable
        self.assertEqual(by_id["TC-005"].execution_readiness, "deterministic_executable")
        self.assertFalse(by_id["TC-005"].manual_review_required)
        # TC-006 accessibility unsupported assertions -> downgraded to manual_review_required
        self.assertEqual(by_id["TC-006"].execution_readiness, "manual_review_required")
        self.assertTrue(by_id["TC-006"].manual_review_required)

        # Verify manual-review TC-006 is never executed when selected in execute_test_cases
        exec_summary = asyncio.run(
            execute_test_cases(exploration, plan, ["TC-006"], settings=self.settings)
        )
        self.assertEqual(exec_summary.blocked_count, 1)
        self.assertEqual(exec_summary.executed_count, 0)
        self.assertEqual(exec_summary.results[0].failure_origin, "blocked_precheck")
        self.assertEqual(exec_summary.results[0].verification_status, "proposed")

    def test_tc002_navigation_with_heading_passes_fails_and_blocks_when_missing(self) -> None:
        exploration = WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            links=[
                LinkInfo(
                    text="Checkboxes",
                    url="https://the-internet.herokuapp.com/checkboxes",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                )
            ],
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet"],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                ),
            ],
        )

        # Case 1: Navigation succeeds AND destination heading assertion succeeds -> passed
        tc_complete = TestCase(
            test_id="TC-002-OK",
            title="Verify Navigation to Checkboxes Page",
            description="Navigate to homepage, click Checkboxes link, and verify Checkboxes heading.",
            page_url="https://the-internet.herokuapp.com/",
            category="navigation",
            priority="high",
            steps=[
                "Navigate to https://the-internet.herokuapp.com/",
                "Click on the 'Checkboxes' link",
                "Verify the heading 'Checkboxes' is visible",
            ],
            expected_result="The browser navigates to https://the-internet.herokuapp.com/checkboxes and displays the 'Checkboxes' heading.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )

        # Case 3 (Exact TC-002 live regression): steps stop after clicking link, omitting required heading check
        tc_missing_heading = TestCase(
            test_id="TC-002-MISSING",
            title="Verify Navigation to Checkboxes Page",
            description="Navigate to homepage and click Checkboxes link without asserting heading.",
            page_url="https://the-internet.herokuapp.com/",
            category="navigation",
            priority="high",
            steps=[
                "Navigate to https://the-internet.herokuapp.com/",
                "Click on the 'Checkboxes' link",
            ],
            expected_result="The browser navigates to https://the-internet.herokuapp.com/checkboxes and displays the 'Checkboxes' heading.",
            locator_hints=["a[href='/checkboxes']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )

        plan = TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="navigation and headings",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            summary="TC-002 heading assertion completeness tests.",
            test_cases=[tc_complete, tc_missing_heading],
        )

        site_ok = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"href": "/checkboxes"},
                        click_url="https://the-internet.herokuapp.com/checkboxes",
                    )
                },
            },
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Checkboxes",
                    )
                },
            },
        }

        cm_ok, _ = _mock_async_playwright(site_ok)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ok),
        ):
            summary_ok = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-002-OK", "TC-002-MISSING"],
                    settings=self.settings,
                )
            )

        res_ok = summary_ok.results[0]
        self.assertEqual(res_ok.status, "passed")
        self.assertEqual(res_ok.verification_status, "passed")
        self.assertTrue(any(a.startswith("assert_heading_visible:") for a in res_ok.executed_assertions))
        self.assertEqual(res_ok.skipped_or_unsupported_assertions, [])

        res_missing = summary_ok.results[1]
        self.assertEqual(res_missing.status, "blocked")
        self.assertEqual(res_missing.verification_status, "proposed")
        self.assertFalse(res_missing.completed)
        self.assertEqual(res_missing.step_results[-1].action, "assert_completeness")
        self.assertEqual(res_missing.step_results[-1].error_category, "missing_assertion")
        self.assertTrue(
            any("Checkboxes" in item for item in res_missing.skipped_or_unsupported_assertions)
        )

        # Case 2: Navigation succeeds, but destination heading assertion fails on website -> failed + screenshot
        site_bad_heading = {
            "https://the-internet.herokuapp.com/": site_ok["https://the-internet.herokuapp.com/"],
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": _FakeElementState(
                        count=0,
                        visible=False,
                    )
                },
            },
        }
        cm_bad, _ = _mock_async_playwright(site_bad_heading)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_bad),
        ):
            summary_bad = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-002-OK"],
                    settings=self.settings,
                )
            )
        self.assertEqual(summary_bad.failed_count, 1)
        self.assertEqual(summary_bad.assertion_failure_count, 1)
        self.assertEqual(summary_bad.results[0].status, "failed")
        self.assertEqual(summary_bad.results[0].verification_status, "failed")
        self.assertIsNotNone(summary_bad.results[0].screenshot_path)
        self.assertTrue(Path(summary_bad.results[0].screenshot_path).is_file())

    def test_skipped_ungrounded_and_unsupported_assertions_cannot_pass(self) -> None:
        exploration = self._sample_exploration()
        # Scenario A: Required second assertion is skipped after earlier step blocks (ambiguous locator)
        tc_skipped = TestCase(
            test_id="TC-SKIP",
            title="Two-step assertion where first blocks and second is skipped",
            description="Verify heading then generic checkbox; cannot pass if assertion skipped.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Navigate to https://the-internet.herokuapp.com/checkboxes",
                "Verify checkbox default state is unchecked",
                "Verify the heading 'Checkboxes' is visible",
            ],
            expected_result="Displays 'Checkboxes' heading and verifies Checkbox 1 state.",
            locator_hints=["input[type='checkbox']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes", "checkbox 1"],
        )
        # Scenario B: Ungrounded locator not in exploration evidence
        tc_ungrounded = TestCase(
            test_id="TC-UNGROUNDED",
            title="Ungrounded heading locator blocked",
            description="Attempt to assert heading using fabricated selector.",
            page_url="https://the-internet.herokuapp.com/",
            category="ui",
            priority="medium",
            steps=[
                "Navigate to https://the-internet.herokuapp.com/",
                "Verify the heading 'Welcome to the-internet' is visible",
            ],
            expected_result="Heading 'Welcome to the-internet' is visible.",
            locator_hints=["#fabricated-heading-id"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet"],
        )
        # Scenario C: Unsupported expected_result assertion -> blocked even if navigation succeeds
        tc_unsupported_expected = TestCase(
            test_id="TC-UNSUPPORTED",
            title="Unsupported accessibility expectation cannot pass",
            description="Navigate to homepage while expecting heading hierarchy structure.",
            page_url="https://the-internet.herokuapp.com/",
            category="accessibility",
            priority="low",
            steps=["Navigate to https://the-internet.herokuapp.com/"],
            expected_result="Heading hierarchy is properly structured and accessible structural elements are present.",
            locator_hints=[],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet"],
        )
        plan = TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="audit assertions",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            summary="Audit completeness edge cases.",
            test_cases=[tc_skipped, tc_ungrounded, tc_unsupported_expected],
        )

        site_map = self._fake_site_map()
        site_map["https://the-internet.herokuapp.com/checkboxes"]["elements"]["h3:has-text('Checkboxes')"] = (
            _FakeElementState(count=1, visible=True, text="Checkboxes")
        )
        cm, _ = _mock_async_playwright(site_map)
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-SKIP", "TC-UNGROUNDED", "TC-UNSUPPORTED"],
                    settings=self.settings,
                )
            )

        self.assertEqual(summary.passed_count, 0)
        self.assertEqual(summary.blocked_count, 3)
        self.assertGreaterEqual(summary.skipped_or_unsupported_assertions_count, 3)
        for res in summary.results:
            self.assertEqual(res.status, "blocked")
            self.assertEqual(res.verification_status, "proposed")
            self.assertTrue(len(res.skipped_or_unsupported_assertions) > 0)

        # Also verify TC-002 missing heading check is downgraded at Gemini readiness check time
        gemini_payload = {
            "summary": "Generated plan where Gemini omitted destination heading step for TC-002.",
            "test_cases": [
                {
                    "test_id": "TC-002",
                    "title": "Verify Navigation to Checkboxes Page",
                    "description": "Click Checkboxes link on homepage.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Navigate to the homepage",
                        "Click on the 'Checkboxes' link",
                    ],
                    "expected_result": "The browser navigates to https://the-internet.herokuapp.com/checkboxes and displays the 'Checkboxes' heading.",
                    "locator_hints": ["a[href='/checkboxes']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Checkboxes"],
                    "verification_instructions": "Click link and verify heading.",
                    "assumptions": [],
                }
            ],
        }
        mock_aio = MagicMock()
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(gemini_payload))
        )
        mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
        mock_aio.__aexit__ = AsyncMock(return_value=None)
        mock_genai = MagicMock(aio=mock_aio)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            gen_plan = asyncio.run(
                generate_test_plan_from_exploration(exploration, "navigation", settings=self.settings)
            )
        self.assertEqual(gen_plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertTrue(gen_plan.test_cases[0].manual_review_required)


class EvidenceReliabilityTests(unittest.TestCase):
    """Phase 4.2.1 regression tests for DOM attribute provenance reliability."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-key",
            exploration_storage_dir=str(Path(self._temp_dir.name) / "explorations"),
            test_plan_storage_dir=str(Path(self._temp_dir.name) / "test_plans"),
            playwright_artifacts_dir=str(Path(self._temp_dir.name) / "artifacts"),
            playwright_navigation_timeout_ms=5000,
            playwright_action_timeout_ms=3000,
        )

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def _build_login_exploration(
        self,
        *,
        username_field: dict | FieldInfo,
        password_field: dict | FieldInfo | None = None,
        interactive_elements: list[str] | None = None,
    ) -> WebsiteExploration:
        pwd = password_field or FieldInfo(
            tag="input",
            tag_evidence="explicit_dom",
            name="password",
            name_evidence="explicit_dom",
            type="password",
            type_evidence="explicit_dom",
            required=None,
            required_evidence="unknown",
        )
        return WebsiteExploration(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            title="The Internet",
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet"],
                    links=[
                        LinkInfo(
                            text="Form Authentication",
                            text_evidence="explicit_dom",
                            url="https://the-internet.herokuapp.com/login",
                            href_evidence="explicit_dom",
                            link_type="internal",
                            page_url="https://the-internet.herokuapp.com/",
                        )
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/login",
                    title="The Internet",
                    headings=["Login Page"],
                    heading_items=[
                        HeadingInfo(
                            text="Login Page",
                            tag="h2",
                            page_url="https://the-internet.herokuapp.com/login",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    forms=[
                        FormInfo(
                            form_name="login",
                            page_url="https://the-internet.herokuapp.com/login",
                            fields=[
                                username_field
                                if isinstance(username_field, FieldInfo)
                                else FieldInfo.model_validate(username_field),
                                pwd
                                if isinstance(pwd, FieldInfo)
                                else FieldInfo.model_validate(pwd),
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
                            element_type="button",
                        )
                    ],
                    interactive_elements=interactive_elements or [],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            page_url="https://the-internet.herokuapp.com/checkboxes",
                            tag_evidence="explicit_dom",
                        )
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (id=checkbox1, unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (id=checkbox2, checked)",
                    ],
                ),
            ],
        )

    def _login_site_map(
        self,
        *,
        username_required: str | None = None,
        password_required: str | None = None,
        username_placeholder: str | None = None,
    ) -> dict[str, dict]:
        return {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "h1:has-text('Welcome to the-internet')": _FakeElementState(
                        count=1, visible=True, text="Welcome to the-internet"
                    ),
                    "a:has-text('Form Authentication')": _FakeElementState(
                        count=1, visible=True, text="Form Authentication", click_url="https://the-internet.herokuapp.com/login"
                    ),
                },
            },
            "https://the-internet.herokuapp.com/login": {
                "status": 200,
                "elements": {
                    "h2:has-text('Login Page')": _FakeElementState(count=1, visible=True, text="Login Page"),
                    "input[name='username']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"type": "text", "required": username_required, "placeholder": username_placeholder},
                    ),
                    "input[name='password']": _FakeElementState(
                        count=1,
                        visible=True,
                        attrs={"type": "password", "required": password_required, "placeholder": None},
                    ),
                    "button[type='submit']": _FakeElementState(count=1, visible=True, text="Login"),
                },
            },
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": _FakeElementState(count=1, visible=True, text="Checkboxes"),
                    "input[type='checkbox']#checkbox1": _FakeElementState(count=1, visible=True, checked=False),
                    "input[type='checkbox']#checkbox2": _FakeElementState(count=1, visible=True, checked=True),
                },
            },
        }

    def test_explicit_required_true_passes_readiness_and_execution(self) -> None:
        exploration = self._build_login_exploration(
            username_field=FieldInfo(
                tag="input",
                tag_evidence="explicit_dom",
                name="username",
                name_evidence="explicit_dom",
                type="text",
                type_evidence="explicit_dom",
                required=True,
                required_evidence="explicit_dom",
            ),
        )
        tc = TestCase(
            test_id="TC-REQ-TRUE",
            title="Username required attribute verified",
            description="Check username required attribute.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username input is visible and has required attribute",
            ],
            expected_result="Username input is visible and has the required attribute.",
            locator_hints=["input[name='username']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["username"],
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp_test",
            url=exploration.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Explicit required=true test",
            test_cases=[tc],
        )
        cm, _ = _mock_async_playwright(self._login_site_map(username_required=""))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(execute_test_cases(exploration, plan, ["TC-REQ-TRUE"], settings=self.settings))

        self.assertEqual(summary.passed_count, 1)
        self.assertEqual(summary.results[0].status, "passed")
        self.assertEqual(summary.results[0].verification_status, "passed")

    def test_explicit_required_false_passes_when_absent_and_fails_if_present(self) -> None:
        exploration = self._build_login_exploration(
            username_field=FieldInfo(
                tag="input",
                tag_evidence="explicit_dom",
                name="username",
                name_evidence="explicit_dom",
                type="text",
                type_evidence="explicit_dom",
                required=False,
                required_evidence="explicit_dom",
            ),
        )
        tc = TestCase(
            test_id="TC-NOT-REQ",
            title="Username not required attribute verified",
            description="Check username is not required.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username input is visible and not required",
            ],
            expected_result="Username input is visible and is not required.",
            locator_hints=["input[name='username']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["username"],
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp_test",
            url=exploration.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Explicit required=false test",
            test_cases=[tc],
        )

        # Absent on DOM -> passed
        cm_ok, _ = _mock_async_playwright(self._login_site_map(username_required=None))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ok),
        ):
            summary_ok = asyncio.run(execute_test_cases(exploration, plan, ["TC-NOT-REQ"], settings=self.settings))
        self.assertEqual(summary_ok.passed_count, 1)

        # Present on DOM unexpectedly -> website_failure
        cm_bad, _ = _mock_async_playwright(self._login_site_map(username_required=""))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_bad),
        ):
            summary_bad = asyncio.run(execute_test_cases(exploration, plan, ["TC-NOT-REQ"], settings=self.settings))
        self.assertEqual(summary_bad.failed_count, 1)
        self.assertEqual(summary_bad.results[0].failure_origin, "website_failure")

    def test_missing_or_unknown_required_never_converted_to_false_and_tinyfish_normalization(self) -> None:
        missing_field = FieldInfo(name="username", type="text")
        self.assertIsNone(missing_field.required)
        self.assertEqual(missing_field.required_evidence, "unknown")
        self.assertEqual(missing_field.type_evidence, "provider_reported")

        # TinyFish normalization clears unverified bool if provenance is explicitly unknown
        normalized = _normalize_form(
            {
                "form_name": "login",
                "page_url": "https://the-internet.herokuapp.com/login",
                "fields": [
                    {
                        "name": "username",
                        "type": "text",
                        "type_evidence": "explicit_dom",
                        "placeholder": None,
                        "placeholder_evidence": "unknown",
                        "required": True,
                        "required_evidence": "unknown",
                    },
                    {
                        "name": "password",
                        "type": "password",
                        "required": True,
                    },
                ],
                "submit_button_label": "Login",
                "submission_performed": False,
            },
            "https://the-internet.herokuapp.com/login",
        )
        self.assertIsNotNone(normalized)
        f0, f1 = normalized["fields"]  # type: ignore[index]
        self.assertIsNone(f0["required"])
        self.assertEqual(f0["required_evidence"], "unknown")
        self.assertEqual(f1["required_evidence"], "provider_reported")

    def test_prose_description_does_not_count_as_explicit_dom_evidence(self) -> None:
        exploration = self._build_login_exploration(
            username_field=FieldInfo(
                name="username",
                type="text",
                type_evidence="explicit_dom",
                required=None,
                required_evidence="unknown",
            ),
            interactive_elements=[
                "[/login] Input: username (type=text, required)",
                "[/login] Input: password (type=password, required)",
            ],
        )
        candidate = SimpleNamespace(
            page_url="https://the-internet.herokuapp.com/login",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username input is visible and has required attribute",
            ],
            locator_hints=["input[name='username']"],
            expected_result="Username input is visible and required.",
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            candidate,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok)
        self.assertTrue(any("explicit_dom" in r for r in reasons))

    def test_gemini_downgrades_uncertain_attribute_assertions_to_manual_review(self) -> None:
        exploration = self._build_login_exploration(
            username_field=FieldInfo.model_validate(
                {
                    "tag": "input",
                    "tag_evidence": "explicit_dom",
                    "name": "username",
                    "name_evidence": "explicit_dom",
                    "type": "text",
                    "type_evidence": "explicit_dom",
                    "placeholder": "Username",
                    "required": True,
                }
            ),
        )
        gemini_payload = {
            "summary": "Proposed login test plan",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify username required attribute",
                    "description": "Asserts required attribute on provider_reported field.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify username input is visible and required",
                    ],
                    "expected_result": "Username input is visible and has required attribute.",
                    "locator_hints": ["input[name='username']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username"],
                    "verification_instructions": "Inspect attribute.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify login inputs are visible",
                    "description": "Checks field presence without unverified attribute claims.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify username and password inputs are visible",
                        "Verify Login button is visible",
                    ],
                    "expected_result": "Username and password inputs and Login button are visible.",
                    "locator_hints": [
                        "input[name='username']",
                        "input[name='password']",
                        "button[type='submit']",
                    ],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username", "password", "Login"],
                    "verification_instructions": "Confirm fields render.",
                    "assumptions": [],
                },
            ],
        }
        mock_aio = MagicMock()
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(gemini_payload))
        )
        mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
        mock_aio.__aexit__ = AsyncMock(return_value=None)
        mock_genai = MagicMock(aio=mock_aio)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(exploration, "forms", settings=self.settings)
            )

        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[0].manual_review_required)
        self.assertIn("explicit_dom", plan.test_cases[0].manual_review_reason or "")
        self.assertEqual(plan.test_cases[1].execution_readiness, "deterministic_executable")
        self.assertFalse(plan.test_cases[1].manual_review_required)

    def test_playwright_blocks_unverified_required_and_passes_visibility_and_checkboxes(self) -> None:
        # Mirrors legacy exp_cc4d12612bae438d JSON (no provenance fields, provider_reported required=true,
        # live DOM actually has NO required attribute and NO placeholder).
        legacy_exploration = WebsiteExploration.model_validate(
            {
                "exploration_id": "exp_cc4d12612bae438d",
                "url": "https://the-internet.herokuapp.com/",
                "status": "completed",
                "inspection_performed": True,
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/login",
                        "title": "The Internet",
                        "headings": ["Login Page"],
                        "forms": [
                            {
                                "form_name": "login",
                                "page_url": "https://the-internet.herokuapp.com/login",
                                "fields": [
                                    {"name": "username", "type": "text", "placeholder": "Username", "required": True},
                                    {"name": "password", "type": "password", "placeholder": "Password", "required": True},
                                ],
                                "submit_button_label": "Login",
                            }
                        ],
                        "buttons": [{"text": "Login", "element_type": "submit"}],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                        "interactive_elements": [
                            "[/checkboxes] Checkbox: checkbox 1 (id=checkbox1, unchecked)",
                            "[/checkboxes] Checkbox: checkbox 2 (id=checkbox2, checked)",
                        ],
                    },
                ],
            }
        )
        self.assertEqual(
            legacy_exploration.pages[0].forms[0].fields[0].required_evidence,
            "provider_reported",
        )

        unverified_req_tc = TestCase(
            test_id="TC-LEGACY-REQ",
            title="Legacy unverified required assertion",
            description="Previously saved plan asserting required without explicit_dom provenance.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username input is visible and has required attribute",
            ],
            expected_result="Username input is visible and has required attribute.",
            locator_hints=["input[name='username']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["username"],
        )
        visibility_tc = TestCase(
            test_id="TC-VISIBILITY",
            title="Login visibility without attribute assumptions",
            description="Checks inputs and Login button render cleanly.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username and password inputs are visible",
                "Verify Login button is visible",
            ],
            expected_result="Username and password inputs and Login button are visible.",
            locator_hints=[
                "input[name='username']",
                "input[name='password']",
                "button[type='submit']",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["username", "password", "Login"],
        )
        checkbox_tc = TestCase(
            test_id="TC-CB",
            title="Checkbox default state remains unaffected",
            description="Verify checkbox 1 is unchecked on /checkboxes.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify checkbox 1 is unchecked by default",
            ],
            expected_result="Checkbox 1 is unchecked by default.",
            locator_hints=["input[type='checkbox']#checkbox1"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["checkbox 1"],
        )
        plan = TestPlan(
            exploration_id="exp_cc4d12612bae438d",
            url="https://the-internet.herokuapp.com/",
            scope="login and checkboxes",
            model="gemini-3.5-flash-lite",
            summary="Mixed legacy plan",
            test_cases=[unverified_req_tc, visibility_tc, checkbox_tc],
        )

        # Live-accurate site map: NO required attribute and NO placeholder on login inputs.
        cm, _ = _mock_async_playwright(self._login_site_map(username_required=None, password_required=None))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    legacy_exploration,
                    plan,
                    ["TC-LEGACY-REQ", "TC-VISIBILITY", "TC-CB"],
                    settings=self.settings,
                )
            )

        by_id = {r.test_id: r for r in summary.results}
        self.assertEqual(by_id["TC-LEGACY-REQ"].status, "blocked")
        self.assertEqual(by_id["TC-LEGACY-REQ"].verification_status, "proposed")
        self.assertEqual(by_id["TC-LEGACY-REQ"].failure_origin, "blocked_ambiguous")
        self.assertEqual(by_id["TC-LEGACY-REQ"].failure_classification, "unverified_expectation")
        # Under Phase 4.3.3 strict element grounding, unverified [name=...] / button[type='submit'] selectors
        # in legacy explorations without explicit_dom provenance are also blocked as unverified_expectation,
        # while explicit_dom visibility + ordered checkboxes pass.
        self.assertEqual(by_id["TC-VISIBILITY"].status, "blocked")
        self.assertEqual(by_id["TC-VISIBILITY"].failure_classification, "unverified_expectation")
        self.assertEqual(summary.failed_count, 0)
        self.assertEqual(by_id["TC-CB"].status, "passed")
        self.assertEqual(by_id["TC-CB"].verification_status, "passed")

        explicit_exploration = self._build_login_exploration(
            username_field=FieldInfo(
                tag="input",
                tag_evidence="explicit_dom",
                name="username",
                name_evidence="explicit_dom",
                type="text",
                type_evidence="explicit_dom",
                required=None,
                required_evidence="unknown",
            ),
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            explicit_summary = asyncio.run(
                execute_test_cases(
                    explicit_exploration,
                    plan,
                    ["TC-VISIBILITY", "TC-CB"],
                    settings=self.settings,
                )
            )
        explicit_by_id = {r.test_id: r for r in explicit_summary.results}
        self.assertEqual(explicit_by_id["TC-VISIBILITY"].status, "passed")
        self.assertEqual(explicit_by_id["TC-VISIBILITY"].verification_status, "passed")
        self.assertEqual(explicit_by_id["TC-CB"].status, "passed")


if __name__ == "__main__":
    unittest.main()
