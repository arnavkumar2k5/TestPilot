"""Phase 4.3.3 unit tests for interactive element provenance, strict selector grounding, and failure classification."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    ButtonInfo,
    CheckboxInfo,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import TestCase, TestPlan  # noqa: E402
from app.services.exploration_store import ExplorationStore  # noqa: E402
from app.services.gemini import generate_test_plan_from_exploration  # noqa: E402
from app.services.playwright_executor import execute_test_cases  # noqa: E402
from app.services.step_grounding import assess_deterministic_readiness, build_evidence_index  # noqa: E402
from app.services.tinyfish import _normalize_exploration  # noqa: E402


class _ElementLocator:
    def __init__(self, state: SimpleNamespace | None) -> None:
        self._state = state or SimpleNamespace(count=0, visible=False, text="", tag=None, attrs={})

    async def count(self) -> int:
        return self._state.count

    async def is_visible(self) -> bool:
        return self._state.visible

    async def inner_text(self) -> str:
        return self._state.text

    async def evaluate(self, _script: str) -> str | None:
        return getattr(self._state, "tag", None)

    async def get_attribute(self, name: str) -> str | None:
        return getattr(self._state, "attrs", {}).get(name)

    async def is_checked(self) -> bool:
        return getattr(self._state, "checked", False)

    def nth(self, index: int) -> _ElementLocator:
        items = getattr(self._state, "indexed_states", [])
        if 0 <= index < len(items):
            return _ElementLocator(items[index])
        return self

    async def click(self, timeout: int | None = None) -> None:
        del timeout
        click_fn = getattr(self._state, "on_click", None)
        if callable(click_fn):
            await click_fn()


class _FakeBrowserPage:
    def __init__(self, site_map: dict[str, dict]) -> None:
        self.url = "about:blank"
        self._site_map = site_map
        self._elements: dict[str, SimpleNamespace] = {}

    def set_default_timeout(self, _timeout: int) -> None:
        pass

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 10000):
        del wait_until, timeout
        cfg = self._site_map.get(url)
        if cfg is None:
            self.url = url
            self._elements = {}
            return SimpleNamespace(status=404)
        self.url = cfg.get("final_url", url)
        self._elements = cfg.get("elements", {})
        return SimpleNamespace(status=cfg.get("status", 200))

    async def wait_for_load_state(self, state: str = "domcontentloaded", timeout: int = 10000) -> None:
        del state, timeout

    def locator(self, selector: str) -> _ElementLocator:
        return _ElementLocator(self._elements.get(selector))

    async def screenshot(self, *, path: str, full_page: bool = True) -> None:
        del full_page
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake")


def _mock_playwright(site_map: dict[str, dict], *, launch_error: Exception | None = None):
    fake_page = _FakeBrowserPage(site_map)
    fake_context = MagicMock()
    fake_context.new_page = AsyncMock(return_value=fake_page)
    fake_context.close = AsyncMock()
    fake_browser = MagicMock()
    fake_browser.new_context = AsyncMock(return_value=fake_context)
    fake_browser.close = AsyncMock()
    fake_pw = MagicMock()
    if launch_error is not None:
        fake_pw.chromium.launch = AsyncMock(side_effect=launch_error)
    else:
        fake_pw.chromium.launch = AsyncMock(return_value=fake_browser)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=fake_pw)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm, fake_page


def _mock_genai(payload: dict) -> MagicMock:
    mock_aio = MagicMock()
    mock_aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(parsed=None, text=json.dumps(payload))
    )
    mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
    mock_aio.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(aio=mock_aio)


def _explicit_login_exploration() -> WebsiteExploration:
    return WebsiteExploration(
        exploration_id="exp_433_explicit",
        url="https://the-internet.herokuapp.com/",
        status="completed",
        inspection_performed=True,
        title="The Internet",
        pages=[
            PageInfo(
                url="https://the-internet.herokuapp.com/",
                title="The Internet",
                headings=["Welcome to the-internet"],
                heading_items=[
                    HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom")
                ],
                links=[
                    LinkInfo(
                        text="Checkboxes",
                        text_evidence="explicit_dom",
                        url="https://the-internet.herokuapp.com/checkboxes",
                        href_evidence="explicit_dom",
                        link_type="internal",
                        page_url="https://the-internet.herokuapp.com/",
                    )
                ],
                forms=[
                    FormInfo(
                        form_name="Example filter",
                        page_url="https://the-internet.herokuapp.com/",
                        fields=[
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="example-filter",
                                name_evidence="provider_reported",
                                type="text",
                                type_evidence="explicit_dom",
                                placeholder="Filter examples",
                                placeholder_evidence="provider_reported",
                            )
                        ],
                    )
                ],
            ),
            PageInfo(
                url="https://the-internet.herokuapp.com/login",
                title="The Internet",
                headings=["Login Page"],
                heading_items=[HeadingInfo(text="Login Page", tag="h2", tag_evidence="explicit_dom")],
                forms=[
                    FormInfo(
                        form_name="login",
                        form_id="login",
                        page_url="https://the-internet.herokuapp.com/login",
                        fields=[
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="username",
                                name_evidence="explicit_dom",
                                type="text",
                                type_evidence="explicit_dom",
                                required=False,
                                required_evidence="explicit_dom",
                            ),
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="password",
                                name_evidence="explicit_dom",
                                type="password",
                                type_evidence="explicit_dom",
                                required=False,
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
                        form_name="login",
                        element_type="button",
                    )
                ],
            ),
            PageInfo(
                url="https://the-internet.herokuapp.com/checkboxes",
                title="The Internet",
                headings=["Checkboxes"],
                heading_items=[HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom")],
                checkbox_items=[
                    CheckboxInfo(
                        tag="input",
                        tag_evidence="explicit_dom",
                        order=1,
                        order_evidence="explicit_dom",
                        label="checkbox 1",
                        selector="input[type='checkbox']:nth-of-type(1)",
                        checked=False,
                        checked_evidence="explicit_dom",
                        page_url="https://the-internet.herokuapp.com/checkboxes",
                    ),
                    CheckboxInfo(
                        tag="input",
                        tag_evidence="explicit_dom",
                        order=2,
                        order_evidence="explicit_dom",
                        label="checkbox 2",
                        selector="input[type='checkbox']:nth-of-type(2)",
                        checked=True,
                        checked_evidence="explicit_dom",
                        page_url="https://the-internet.herokuapp.com/checkboxes",
                    ),
                ],
            ),
        ],
    )


class Phase433InteractiveElementTests(unittest.TestCase):
    """Comprehensive mocked verification for Phase 4.3.3 interactive element reliability."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=Path(self._temp_dir.name) / "explorations",
            test_plan_store_dir=Path(self._temp_dir.name) / "test_plans",
            execution_artifacts_dir=Path(self._temp_dir.name) / "executions",
            playwright_headless=True,
            playwright_timeout_ms=5000,
        )

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def test_01_explicit_dom_input_name_passes_readiness_and_execution(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-INPUT-OK",
            title="Verify explicit_dom username input visibility",
            description="Username field has explicit_dom name and tag provenance.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify username input is visible",
            ],
            expected_result="Username input is visible.",
            locator_hints=["input[name='username']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["username"],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            tc,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertTrue(ok, reasons)

        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Input explicit DOM test",
            test_cases=[tc],
        )
        cm, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {"input[name='username']": SimpleNamespace(count=1, visible=True, attrs={"type": "text"})},
                }
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(execute_test_cases(exploration, plan, ["TC-INPUT-OK"], settings=self.settings))
        self.assertEqual(summary.passed_count, 1)
        self.assertEqual(summary.results[0].failure_classification, "none")

    def test_02_fabricated_provider_reported_input_name_blocked_and_downgraded(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-FILTER-BAD",
            title="Verify homepage example filter input",
            description="Uses provider_reported example-filter name selector.",
            page_url="https://the-internet.herokuapp.com/",
            category="forms",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Verify example-filter input is visible",
            ],
            expected_result="Example filter input is visible.",
            locator_hints=["input[name='example-filter']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["example-filter"],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            tc,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertFalse(ok)
        self.assertTrue(any("provider_reported" in r for r in reasons), reasons)

        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="homepage",
            model="gemini-3.5-flash-lite",
            summary="Filter unverified test",
            test_cases=[tc],
        )
        cm, _ = _mock_playwright({"https://the-internet.herokuapp.com/": {"status": 200, "elements": {}}})
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(execute_test_cases(exploration, plan, ["TC-FILTER-BAD"], settings=self.settings))
        self.assertEqual(summary.blocked_count, 1)
        self.assertEqual(summary.failed_count, 0)
        self.assertEqual(summary.results[0].failure_classification, "unverified_expectation")

    def test_03_login_button_tag_button_passes_and_dom_tag_mismatch_is_website_failure(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-BTN-OK",
            title="Verify Login submit button visibility",
            description="Verifies <button type='submit'>Login</button> cleanly.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify Login button is visible",
            ],
            expected_result="Login button is visible.",
            locator_hints=["button[type='submit']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Login"],
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Button explicit DOM test",
            test_cases=[tc],
        )
        cm_ok, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {
                        "button[type='submit']": SimpleNamespace(
                            count=1, visible=True, text="Login", tag="button", attrs={"type": "submit"}
                        )
                    },
                }
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_ok),
        ):
            res_ok = asyncio.run(execute_test_cases(exploration, plan, ["TC-BTN-OK"], settings=self.settings))
        self.assertEqual(res_ok.passed_count, 1)
        self.assertEqual(res_ok.results[0].failure_classification, "none")

        # Live DOM mismatch (e.g. unexpected <input> instead of grounded <button>) -> website_failure
        cm_bad, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {
                        "button[type='submit']": SimpleNamespace(
                            count=1, visible=True, text="Login", tag="input", attrs={"type": "submit"}
                        )
                    },
                }
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_bad),
        ):
            res_bad = asyncio.run(execute_test_cases(exploration, plan, ["TC-BTN-OK"], settings=self.settings))
        self.assertEqual(res_bad.failed_count, 1)
        self.assertEqual(res_bad.results[0].failure_classification, "website_failure")

    def test_04_input_submit_selector_rejected_when_dom_has_button_tag(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-BTN-WRONG-TAG",
            title="Verify Login submit control with input[type=submit]",
            description="Erroneously guesses input[type='submit'] when exploration shows <button>.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify Login button is visible",
            ],
            expected_result="Login button is visible.",
            locator_hints=["input[type='submit']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Login"],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            tc,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok)
        self.assertTrue(any("<button>" in r for r in reasons), reasons)

        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Button tag mismatch test",
            test_cases=[tc],
        )
        cm, _ = _mock_playwright({"https://the-internet.herokuapp.com/login": {"status": 200, "elements": {}}})
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            res = asyncio.run(execute_test_cases(exploration, plan, ["TC-BTN-WRONG-TAG"], settings=self.settings))
        self.assertEqual(res.blocked_count, 1)
        self.assertEqual(res.results[0].failure_classification, "unverified_expectation")

    def test_05_link_text_href_same_page_association_and_conflict_rejection(self) -> None:
        base_exp = _explicit_login_exploration()
        tc_good = TestCase(
            test_id="TC-NAV-OK",
            title="Navigate to Checkboxes",
            description="Follow Checkboxes link on homepage.",
            page_url="https://the-internet.herokuapp.com/",
            category="navigation",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Click 'Checkboxes' link",
                "Verify URL is https://the-internet.herokuapp.com/checkboxes",
                "Verify 'Checkboxes' heading is visible",
            ],
            expected_result="Navigates to /checkboxes and shows Checkboxes heading.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes", "/checkboxes"],
        )
        cm, fake_page = _mock_playwright({})

        async def _click_checkboxes():
            await fake_page.goto("https://the-internet.herokuapp.com/checkboxes")

        fake_page._site_map = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "elements": {
                    "a[href='/checkboxes']": SimpleNamespace(
                        count=1, visible=True, text="Checkboxes", on_click=_click_checkboxes
                    )
                },
            },
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "elements": {
                    "h3:has-text('Checkboxes')": SimpleNamespace(count=1, visible=True, text="Checkboxes", tag="h3")
                },
            },
        }
        plan_ok = TestPlan(
            exploration_id="exp_nav",
            url=base_exp.url,
            scope="nav",
            model="gemini-3.5-flash-lite",
            summary="Navigation grounded link test",
            test_cases=[tc_good],
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            ok_res = asyncio.run(execute_test_cases(base_exp, plan_ok, ["TC-NAV-OK"], settings=self.settings))
        self.assertEqual(ok_res.passed_count, 1)

        # Conflicting hrefs for the same link text on homepage -> ambiguous_selector
        conflicting_exp = base_exp.model_copy(deep=True)
        conflicting_exp.pages[0].links.append(
            LinkInfo(
                text="Checkboxes",
                text_evidence="explicit_dom",
                url="https://the-internet.herokuapp.com/login",
                href_evidence="explicit_dom",
                link_type="internal",
                page_url="https://the-internet.herokuapp.com/",
            )
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            conflict_res = asyncio.run(execute_test_cases(conflicting_exp, plan_ok, ["TC-NAV-OK"], settings=self.settings))
        self.assertEqual(conflict_res.blocked_count, 1)
        self.assertEqual(conflict_res.results[0].failure_classification, "ambiguous_selector")

        # Unknown href_evidence -> missing_evidence (url cleared); inferred -> unverified_expectation
        unknown_href_exp = base_exp.model_copy(deep=True)
        unknown_href_exp.pages[0].links = [
            LinkInfo(
                text="Checkboxes",
                text_evidence="explicit_dom",
                url="https://the-internet.herokuapp.com/checkboxes",
                href_evidence="unknown",
                link_type="internal",
                page_url="https://the-internet.herokuapp.com/",
            )
        ]
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            unknown_res = asyncio.run(execute_test_cases(unknown_href_exp, plan_ok, ["TC-NAV-OK"], settings=self.settings))
        self.assertEqual(unknown_res.blocked_count, 1)
        self.assertEqual(unknown_res.results[0].failure_classification, "missing_evidence")

        inferred_href_exp = base_exp.model_copy(deep=True)
        inferred_href_exp.pages[0].links = [
            LinkInfo(
                text="Checkboxes",
                text_evidence="explicit_dom",
                url="https://the-internet.herokuapp.com/checkboxes",
                href_evidence="inferred",
                link_type="internal",
                page_url="https://the-internet.herokuapp.com/",
            )
        ]
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            inferred_res = asyncio.run(execute_test_cases(inferred_href_exp, plan_ok, ["TC-NAV-OK"], settings=self.settings))
        self.assertEqual(inferred_res.blocked_count, 1)
        self.assertEqual(inferred_res.results[0].failure_classification, "unverified_expectation")

    def test_06_structured_checkbox_order_and_states_preserved(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-CB-STRUCT",
            title="Verify structured ordered checkboxes",
            description="Uses CheckboxInfo order and checked_evidence.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify checkbox 1 is unchecked by default",
                "Verify checkbox 2 is checked by default",
            ],
            expected_result="Checkbox 1 is unchecked and Checkbox 2 is checked.",
            locator_hints=["input[type='checkbox']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["checkbox 1", "checkbox 2"],
        )
        cb_locator_state = SimpleNamespace(
            count=2,
            visible=True,
            indexed_states=[
                SimpleNamespace(count=1, visible=True, checked=False),
                SimpleNamespace(count=1, visible=True, checked=True),
            ],
        )
        cm, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {"input[type='checkbox']": cb_locator_state},
                }
            }
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="checkboxes",
            model="gemini-3.5-flash-lite",
            summary="Checkboxes structured test",
            test_cases=[tc],
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            res = asyncio.run(execute_test_cases(exploration, plan, ["TC-CB-STRUCT"], settings=self.settings))
        self.assertEqual(res.passed_count, 1)
        self.assertEqual(res.results[0].failure_classification, "none")

    def test_07_conflicting_fields_buttons_and_nonsequential_checkboxes_rejected(self) -> None:
        base_exp = _explicit_login_exploration()
        # Non-sequential checkbox_items -> blocked ambiguously
        bad_cb_exp = base_exp.model_copy(deep=True)
        bad_cb_exp.pages[2].checkbox_items = [
            CheckboxInfo(
                tag="input",
                tag_evidence="explicit_dom",
                order=2,
                order_evidence="explicit_dom",
                label="checkbox 2",
                selector="input[type='checkbox']",
                checked=True,
                checked_evidence="explicit_dom",
            ),
            CheckboxInfo(
                tag="input",
                tag_evidence="explicit_dom",
                order=2,
                order_evidence="explicit_dom",
                label="checkbox 2b",
                selector="input[type='checkbox']",
                checked=False,
                checked_evidence="explicit_dom",
            ),
        ]
        cb_tc = TestCase(
            test_id="TC-CB-CONFLICT",
            title="Duplicate checkbox order rejected",
            description="Checks checkbox 1 with ambiguous order records.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify checkbox 1 is unchecked by default",
            ],
            expected_result="Checkbox 1 is unchecked.",
            locator_hints=["input[type='checkbox']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        plan_cb = TestPlan(
            exploration_id="exp_cb_bad",
            url=base_exp.url,
            scope="checkboxes",
            model="gemini-3.5-flash-lite",
            summary="Bad checkboxes",
            test_cases=[cb_tc],
        )
        cm, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/checkboxes": {"status": 200, "elements": {}},
                "https://the-internet.herokuapp.com/login": {"status": 200, "elements": {}},
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            cb_res = asyncio.run(execute_test_cases(bad_cb_exp, plan_cb, ["TC-CB-CONFLICT"], settings=self.settings))
        self.assertEqual(cb_res.blocked_count, 1)
        self.assertEqual(cb_res.results[0].failure_classification, "ambiguous_selector")

        # Conflicting FieldInfo types for same field name -> ambiguous_selector
        bad_field_exp = base_exp.model_copy(deep=True)
        bad_field_exp.pages[1].forms[0].fields.append(
            FieldInfo(
                tag="input",
                tag_evidence="explicit_dom",
                name="username",
                name_evidence="explicit_dom",
                type="email",
                type_evidence="explicit_dom",
            )
        )
        input_tc = TestCase(
            test_id="TC-FLD-CONFLICT",
            title="Conflicting field type rejected",
            description="Conflicting records for username.",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify username input is visible"],
            expected_result="Username input is visible.",
            locator_hints=["input[name='username']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        plan_fld = TestPlan(
            exploration_id="exp_fld_bad",
            url=base_exp.url,
            scope="login",
            model="gemini-3.5-flash-lite",
            summary="Bad fields",
            test_cases=[input_tc],
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            fld_res = asyncio.run(execute_test_cases(bad_field_exp, plan_fld, ["TC-FLD-CONFLICT"], settings=self.settings))
        self.assertEqual(fld_res.blocked_count, 1)
        self.assertEqual(fld_res.results[0].failure_classification, "ambiguous_selector")

    def test_08_tinyfish_never_trusts_self_claimed_explicit_dom(self) -> None:
        normalized = _normalize_exploration(
            validated_url="https://the-internet.herokuapp.com/",
            run_id="run_433_prov",
            steps_taken=4,
            duration_seconds=1.2,
            result={
                "target_accessible": True,
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/",
                        "title": "The Internet",
                        "headings": ["Welcome to the-internet"],
                        "links": [
                            {
                                "text": "Checkboxes",
                                "text_evidence": "explicit_dom",
                                "url": "/checkboxes",
                                "href_evidence": "explicit_dom",
                                "link_type": "internal",
                            }
                        ],
                        "buttons": [
                            {
                                "text": "Login",
                                "text_evidence": "explicit_dom",
                                "tag": "button",
                                "tag_evidence": "explicit_dom",
                                "button_type": "submit",
                                "button_type_evidence": "explicit_dom",
                            }
                        ],
                        "forms": [
                            {
                                "form_name": "filter",
                                "fields": [
                                    {
                                        "tag": "input",
                                        "tag_evidence": "explicit_dom",
                                        "name": "example-filter",
                                        "name_evidence": "explicit_dom",
                                        "type": "text",
                                        "type_evidence": "explicit_dom",
                                    }
                                ],
                            }
                        ],
                        "checkbox_items": [
                            {
                                "tag": "input",
                                "tag_evidence": "explicit_dom",
                                "order": 1,
                                "order_evidence": "explicit_dom",
                                "checked": False,
                                "checked_evidence": "explicit_dom",
                            }
                        ],
                    }
                ],
            },
        )
        page = normalized.pages[0]
        self.assertEqual(page.links[0].href_evidence, "provider_reported")
        self.assertEqual(page.links[0].text_evidence, "provider_reported")
        self.assertEqual(page.buttons[0].tag_evidence, "provider_reported")
        self.assertEqual(page.buttons[0].button_type_evidence, "provider_reported")
        self.assertEqual(page.forms[0].fields[0].name_evidence, "provider_reported")
        self.assertEqual(page.forms[0].fields[0].tag_evidence, "provider_reported")
        self.assertEqual(page.checkbox_items[0].order_evidence, "provider_reported")
        self.assertEqual(page.checkbox_items[0].checked_evidence, "provider_reported")

    def test_09_button_label_never_mistaken_for_input_name_attribute(self) -> None:
        exploration = _explicit_login_exploration()
        tc = TestCase(
            test_id="TC-BTN-AS-INPUT",
            title="Wrongly uses Login button label as input name",
            description="Mistakes Login button text for input[name='login'].",
            page_url="https://the-internet.herokuapp.com/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify login input is visible",
            ],
            expected_result="Login input is visible.",
            locator_hints=["input[name='login']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Login"],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            tc,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok)
        self.assertTrue(any("button label" in r.lower() for r in reasons), reasons)

    def test_10_gemini_downgrades_unverified_element_selectors_to_manual_review(self) -> None:
        exploration = _explicit_login_exploration()
        payload = {
            "summary": "Mixed element evidence plan",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify unverified homepage filter input",
                    "description": "Targets provider_reported example-filter input.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "forms",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Verify example-filter input is visible",
                    ],
                    "expected_result": "Filter input renders on homepage.",
                    "locator_hints": ["input[name='example-filter']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["example-filter"],
                    "verification_instructions": "Verify manually.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify login username input visibility",
                    "description": "Targets explicit_dom username input.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify username input is visible",
                    ],
                    "expected_result": "Username input is visible.",
                    "locator_hints": ["input[name='username']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username"],
                    "verification_instructions": "Inspect DOM input.",
                    "assumptions": [],
                },
            ],
        }
        with patch("app.services.gemini.genai.Client", return_value=_mock_genai(payload)):
            plan = asyncio.run(
                generate_test_plan_from_exploration(exploration, "forms", settings=self.settings)
            )
        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[0].manual_review_required)
        self.assertEqual(plan.test_cases[1].execution_readiness, "deterministic_executable")
        self.assertFalse(plan.test_cases[1].manual_review_required)

    def test_11_backward_compatible_old_exploration_json_loads_and_blocks_safely(self) -> None:
        old_payload = {
            "exploration_id": "exp_9a05cd19f3e543bd",
            "url": "https://the-internet.herokuapp.com/",
            "status": "completed",
            "inspection_performed": True,
            "pages": [
                {
                    "url": "https://the-internet.herokuapp.com/",
                    "title": "The Internet",
                    "headings": ["Welcome to the-internet"],
                    "links": [{"text": "Form Authentication", "url": "/login", "link_type": "internal"}],
                    "forms": [
                        {
                            "form_name": "example-filter",
                            "fields": [{"name": "example-filter", "type": "text", "placeholder": "Search"}],
                        }
                    ],
                },
                {
                    "url": "https://the-internet.herokuapp.com/login",
                    "title": "The Internet",
                    "headings": ["Login Page"],
                    "buttons": [{"text": "Login", "element_type": "input[type=submit]"}],
                },
            ],
        }
        store = ExplorationStore(self.settings.exploration_store_dir)
        store.save(WebsiteExploration.model_validate(old_payload), scope="legacy")
        loaded = store.get("exp_9a05cd19f3e543bd").exploration
        self.assertEqual(loaded.pages[0].forms[0].fields[0].name_evidence, "provider_reported")
        self.assertEqual(loaded.pages[0].forms[0].fields[0].tag_evidence, "unknown")
        self.assertEqual(loaded.pages[0].links[0].href_evidence, "provider_reported")
        self.assertNotEqual(loaded.pages[0].links[0].href_evidence, "explicit_dom")
        self.assertEqual(loaded.pages[1].buttons[0].tag_evidence, "unknown")
        self.assertEqual(loaded.pages[1].buttons[0].button_type_evidence, "unknown")

    def test_12_failure_classification_distinguishes_all_categories(self) -> None:
        exploration = _explicit_login_exploration()
        cases = [
            TestCase(
                test_id="TC-WEB-FAIL",
                title="Missing DOM element despite explicit evidence",
                description="Grounded username input missing from live DOM -> website_failure.",
                page_url="https://the-internet.herokuapp.com/login",
                category="forms",
                priority="high",
                steps=["Open https://the-internet.herokuapp.com/login", "Verify username input is visible"],
                expected_result="Username input is visible.",
                locator_hints=["input[name='username']"],
                execution_readiness="deterministic_executable",
                manual_review_required=False,
            ),
            TestCase(
                test_id="TC-UNVERIFIED",
                title="Provider-reported input name",
                description="Filter name lacks explicit_dom -> unverified_expectation.",
                page_url="https://the-internet.herokuapp.com/",
                category="forms",
                priority="medium",
                steps=["Open https://the-internet.herokuapp.com/", "Verify example-filter input is visible"],
                expected_result="Filter input is visible.",
                locator_hints=["input[name='example-filter']"],
                execution_readiness="deterministic_executable",
                manual_review_required=False,
            ),
            TestCase(
                test_id="TC-MISSING-EV",
                title="Completely ungrounded button",
                description="Reset button absent from exploration -> missing_evidence.",
                page_url="https://the-internet.herokuapp.com/login",
                category="forms",
                priority="medium",
                steps=["Open https://the-internet.herokuapp.com/login", "Verify Reset button is visible"],
                expected_result="Reset button is visible.",
                locator_hints=["button[type='reset']"],
                execution_readiness="deterministic_executable",
                manual_review_required=False,
            ),
            TestCase(
                test_id="TC-AMBIG-DOM",
                title="Multiple DOM matches",
                description="Login button matches 2 DOM nodes -> ambiguous_selector.",
                page_url="https://the-internet.herokuapp.com/login",
                category="forms",
                priority="high",
                steps=["Open https://the-internet.herokuapp.com/login", "Verify Login button is visible"],
                expected_result="Login button is visible.",
                locator_hints=["button[type='submit']"],
                execution_readiness="deterministic_executable",
                manual_review_required=False,
            ),
        ]
        plan = TestPlan(
            exploration_id=exploration.exploration_id or "exp",
            url=exploration.url,
            scope="classification",
            model="gemini-3.5-flash-lite",
            summary="Classification coverage",
            test_cases=cases,
        )
        cm, _ = _mock_playwright(
            {
                "https://the-internet.herokuapp.com/": {"status": 200, "elements": {}},
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {
                        "input[name='username']": SimpleNamespace(count=0, visible=False, attrs={}),
                        "button[type='submit']": SimpleNamespace(count=2, visible=True, text="Login"),
                    },
                },
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-WEB-FAIL", "TC-UNVERIFIED", "TC-MISSING-EV", "TC-AMBIG-DOM"],
                    settings=self.settings,
                )
            )
        by_id = {r.test_id: r for r in summary.results}
        self.assertEqual(by_id["TC-WEB-FAIL"].failure_classification, "website_failure")
        self.assertEqual(by_id["TC-UNVERIFIED"].failure_classification, "unverified_expectation")
        self.assertEqual(by_id["TC-MISSING-EV"].failure_classification, "missing_evidence")
        self.assertEqual(by_id["TC-AMBIG-DOM"].failure_classification, "ambiguous_selector")

        # Automation error classification
        cm_err, _ = _mock_playwright({}, launch_error=NotImplementedError("launch boom"))
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_err),
        ):
            err_summary = asyncio.run(execute_test_cases(exploration, plan, ["TC-WEB-FAIL"], settings=self.settings))
        self.assertEqual(err_summary.results[0].failure_classification, "automation_error")

    def test_13_heading_navigation_and_assertion_completeness_preserved(self) -> None:
        exploration = _explicit_login_exploration()
        incomplete_nav = TestCase(
            test_id="TC-COMPLETENESS",
            title="Navigation missing heading step",
            description="Claims Checkboxes heading in expected_result without verifying it in steps.",
            page_url="https://the-internet.herokuapp.com/",
            category="navigation",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Click 'Checkboxes' link",
                "Verify URL is https://the-internet.herokuapp.com/checkboxes",
            ],
            expected_result="Navigates to /checkboxes and shows Checkboxes heading.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes", "/checkboxes"],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)
        ok, reasons = assess_deterministic_readiness(
            incomplete_nav,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertFalse(ok)
        self.assertTrue(any("Checkboxes" in r or "heading" in r.lower() for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
