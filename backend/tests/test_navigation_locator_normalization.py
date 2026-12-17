"""Regression tests for Markdown URL unwrapping, relative href preference, and bounded Playwright matching."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import TestCase, TestPlan  # noqa: E402
from app.services.gemini import (  # noqa: E402
    _ExplorationGeneratedTestCase,
    _ground_exploration_test_case,
)
from app.services.playwright_executor import execute_test_cases  # noqa: E402
from app.services.step_grounding import (  # noqa: E402
    assess_deterministic_readiness,
    build_evidence_index,
    compile_test_case_steps,
    extract_urls_from_text,
    is_grounded_item,
    sanitize_locator_hint,
)
from app.services.tinyfish import _normalize_exploration  # noqa: E402


@dataclass
class _FakeElementState:
    count: int = 1
    visible: bool = True
    text: str = ""
    tag: str | None = None
    attrs: dict[str, str | None] = field(default_factory=dict)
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

    async def title(self) -> str:
        cfg = self._pages_by_url.get(self.url)
        return str(cfg.get("title", "")) if cfg is not None else ""

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    async def screenshot(self, *, path: str, full_page: bool = True) -> None:
        del full_page
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")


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


def _automation_exploration() -> WebsiteExploration:
    home = "https://automationexercise.com/"
    login = "https://automationexercise.com/login"
    return WebsiteExploration(
        exploration_id="exp_nav_norm_001",
        url=home,
        status="completed",
        inspection_performed=True,
        title="Automation Exercise",
        pages=[
            PageInfo(
                url=home,
                title="Automation Exercise",
                headings=["AutomationExercise"],
                heading_items=[
                    HeadingInfo(
                        text="AutomationExercise",
                        tag="h1",
                        tag_evidence="explicit_dom",
                        accessible_name="AutomationExercise",
                        accessible_name_evidence="explicit_dom",
                    ),
                    HeadingInfo(
                        text="Full-Fledged practice website for Automation Engineers",
                        tag="h2",
                        tag_evidence="explicit_dom",
                        accessible_name="Full-Fledged practice website for Automation Engineers",
                        accessible_name_evidence="explicit_dom",
                    ),
                ],
                links=[
                    LinkInfo(
                        text="Signup / Login",
                        text_evidence="explicit_dom",
                        url=login,
                        href_evidence="explicit_dom",
                        link_type="internal",
                        page_url=home,
                    )
                ],
            ),
            PageInfo(
                url=login,
                title="Automation Exercise - Signup / Login",
                headings=["Login to your account"],
                heading_items=[
                    HeadingInfo(
                        text="Login to your account",
                        tag="h2",
                        tag_evidence="explicit_dom",
                        accessible_name="Login to your account",
                        accessible_name_evidence="explicit_dom",
                    )
                ],
            ),
        ],
    )


class NavigationLocatorNormalizationTests(unittest.TestCase):
    """Cover Markdown URL unwrapping, relative href preference, and bounded Playwright matching."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        base = Path(self._temp_dir.name)
        self.settings = Settings(
            gemini_api_key="test-gemini",
            tinyfish_api_key="test-tinyfish",
            exploration_store_dir=base / "explorations",
            test_plan_store_dir=base / "test_plans",
            execution_artifacts_dir=base / "executions",
            playwright_dom_inspection_enabled=False,
        )

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def test_markdown_url_unwrapping_and_spoof_rejection(self) -> None:
        self.assertEqual(
            sanitize_locator_hint(
                "a[href='[https://automationexercise.com/login](https://automationexercise.com/login)']"
            ),
            "a[href='https://automationexercise.com/login']",
        )
        self.assertEqual(
            sanitize_locator_hint("a[href='[Signup / Login](/login)']"),
            "a[href='/login']",
        )
        self.assertEqual(
            extract_urls_from_text(
                "Click [https://automationexercise.com/login](https://automationexercise.com/login) link"
            ),
            ["https://automationexercise.com/login"],
        )
        self.assertEqual(
            extract_urls_from_text(
                "Click [https://automationexercise.com/login](https://evil.example.com/phish)"
            ),
            ["https://evil.example.com/phish"],
        )

        exploration = _automation_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        self.assertFalse(
            is_grounded_item(
                "a[href='[https://automationexercise.com/login](https://evil.example.com/login)']",
                exact_lower=exact_lower,
                evidence_tokens=evidence_tokens,
            )
        )
        self.assertFalse(
            is_grounded_item(
                "a[href='[https://evil.example.com/login](https://evil.example.com/login)']",
                exact_lower=exact_lower,
                evidence_tokens=evidence_tokens,
            )
        )

        spoofed_tc = TestCase(
            test_id="TC-SPOOF",
            title="Spoofed Markdown link stays blocked",
            description="Spoofed display URL pointing to evil domain must remain blocked.",
            page_url="https://automationexercise.com/",
            category="navigation",
            priority="high",
            steps=[
                "Navigate to https://automationexercise.com/",
                "Click [https://automationexercise.com/login](https://evil.example.com/login) link",
            ],
            expected_result="Must block cross-origin link.",
            locator_hints=["a[href='[https://automationexercise.com/login](https://evil.example.com/login)']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        compiled = compile_test_case_steps(
            spoofed_tc,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(compiled[1].action, "blocked_ambiguous")

    def test_gemini_grounding_unwraps_markdown_and_prefers_relative_href(self) -> None:
        exploration = _automation_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)

        md_item = _ExplorationGeneratedTestCase(
            test_id="TC-002",
            title="Navigate to Signup / Login page",
            description="Verify Signup / Login link opens login page.",
            page_url="[https://automationexercise.com/](https://automationexercise.com/)",
            category="navigation",
            priority="high",
            preconditions=[],
            steps=[
                "Navigate to [https://automationexercise.com/](https://automationexercise.com/)",
                "Click the [Signup / Login](https://automationexercise.com/login) link",
                "Verify URL is [https://automationexercise.com/login](https://automationexercise.com/login)",
                "Verify heading 'Login to your account' is visible",
            ],
            expected_result=(
                "Navigates to [https://automationexercise.com/login](https://automationexercise.com/login) "
                "and displays Login to your account heading."
            ),
            locator_hints=[
                "a[href='[https://automationexercise.com/login](https://automationexercise.com/login)']",
                "h2:has-text('Login to your account')",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Signup / Login", "Login to your account"],
        )
        grounded = _ground_exploration_test_case(
            md_item,
            index=2,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(grounded.page_url, "https://automationexercise.com/")
        self.assertIn("a[href='/login']", grounded.locator_hints)
        self.assertNotIn(
            "a[href='[https://automationexercise.com/login](https://automationexercise.com/login)']",
            grounded.locator_hints,
        )
        self.assertEqual(grounded.execution_readiness, "deterministic_executable")
        self.assertFalse(any("](" in step for step in grounded.steps))

        abs_item = md_item.model_copy(
            update={
                "page_url": "https://automationexercise.com/",
                "locator_hints": [
                    "a[href='https://automationexercise.com/login']",
                    "h2:has-text('Login to your account')",
                ],
            }
        )
        grounded_abs = _ground_exploration_test_case(
            abs_item,
            index=2,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertIn("a[href='/login']", grounded_abs.locator_hints)

    def test_duplicate_carousel_heading_uses_unique_accessible_role_locator(self) -> None:
        exploration = _automation_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        selector = "h1:has-text('AutomationExercise')"
        test_case = TestCase(
            test_id="TC-001",
            title="Verify homepage main heading",
            description="Verify the observed homepage h1 heading.",
            page_url="https://automationexercise.com/",
            category="ui",
            priority="high",
            steps=[
                "Navigate to https://automationexercise.com/",
                "Verify the h1 heading with text 'AutomationExercise' is visible",
            ],
            expected_result="The AutomationExercise h1 heading is visible.",
            locator_hints=[selector],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )

        generated = _ground_exploration_test_case(
            _ExplorationGeneratedTestCase(
                test_id=test_case.test_id,
                title=test_case.title,
                description=test_case.description,
                page_url=test_case.page_url,
                category=test_case.category,
                priority=test_case.priority,
                preconditions=[],
                steps=test_case.steps,
                expected_result=test_case.expected_result,
                locator_hints=[selector],
                execution_readiness="deterministic_executable",
                manual_review_required=False,
                referenced_elements=["AutomationExercise"],
            ),
            index=1,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        role_selector = "role=heading[name='AutomationExercise']"
        self.assertEqual(generated.locator_hints, [role_selector])

        compiled = compile_test_case_steps(
            test_case,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(compiled[1].target, role_selector)
        self.assertEqual(compiled[1].expected_tags, ["h1"])

        page_data = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {
                    selector: _FakeElementState(count=3, visible=True, text="AutomationExercise", tag="h1"),
                    role_selector: _FakeElementState(
                        count=1,
                        visible=True,
                        text="AutomationExercise",
                        tag="h1",
                    ),
                },
            }
        }
        result = self._run_case(exploration, test_case, page_data).results[0]
        self.assertEqual(result.status, "passed")
        self.assertEqual(result.step_results[1].target, role_selector)

        page_data["https://automationexercise.com/"]["elements"][role_selector].count = 2
        ambiguous_result = self._run_case(exploration, test_case, page_data).results[0]
        self.assertEqual(ambiguous_result.status, "blocked")
        self.assertEqual(
            ambiguous_result.step_results[1].error_category,
            "ambiguous_element",
        )
        self.assertEqual(ambiguous_result.step_results[1].actual, "2 matching elements")

    def test_homepage_title_and_h1_h2_assertions_are_deterministically_executable(self) -> None:
        exploration = _automation_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        item = _ExplorationGeneratedTestCase(
            test_id="TC-001",
            title="Verify Homepage Rendering and Main Headings",
            description="Verify the homepage title and its two observed headings.",
            page_url="https://automationexercise.com/",
            category="ui",
            priority="high",
            preconditions=[],
            steps=[
                "Navigate to https://automationexercise.com/",
                "Verify page title is 'Automation Exercise'",
                "Locate h1 element with text 'AutomationExercise'",
                "Locate h2 element with text 'Full-Fledged practice website for Automation Engineers'",
            ],
            expected_result=(
                "The homepage displays the exact h1 heading 'AutomationExercise' and "
                "h2 heading 'Full-Fledged practice website for Automation Engineers'."
            ),
            locator_hints=[
                "h1:has-text('AutomationExercise')",
                "h2:has-text('Full-Fledged practice website for Automation Engineers')",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=[
                "AutomationExercise",
                "Full-Fledged practice website for Automation Engineers",
            ],
        )

        test_case = _ground_exploration_test_case(
            item,
            index=1,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(
            test_case.locator_hints,
            [
                "role=heading[name='AutomationExercise']",
                "role=heading[name='Full-Fledged practice website for Automation Engineers']",
            ],
        )
        ready, reasons = assess_deterministic_readiness(
            test_case,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url=test_case.page_url,
        )
        self.assertTrue(ready, msg="; ".join(reasons))

        compiled = compile_test_case_steps(
            test_case,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(
            [step.action for step in compiled],
            [
                "navigate",
                "assert_page_title",
                "assert_heading_visible",
                "assert_heading_visible",
            ],
        )
        self.assertEqual(compiled[2].expected_tags, ["h1"])
        self.assertEqual(compiled[3].expected_tags, ["h2"])

        role_h1 = "role=heading[name='AutomationExercise']"
        role_h2 = "role=heading[name='Full-Fledged practice website for Automation Engineers']"
        result = self._run_case(
            exploration,
            test_case,
            {
                "https://automationexercise.com/": {
                    "status": 200,
                    "title": "Automation Exercise",
                    "elements": {
                        role_h1: _FakeElementState(
                            count=1,
                            visible=True,
                            text="AutomationExercise",
                            tag="h1",
                        ),
                        role_h2: _FakeElementState(
                            count=1,
                            visible=True,
                            text="Full-Fledged practice website for Automation Engineers",
                            tag="h2",
                        ),
                    },
                }
            },
        ).results[0]
        self.assertEqual(result.status, "passed")
        self.assertEqual(
            [step.action for step in result.step_results],
            [
                "navigate",
                "assert_page_title",
                "assert_heading_visible",
                "assert_heading_visible",
            ],
        )

        mismatched_title = test_case.model_copy(
            update={"steps": [*test_case.steps[:1], "Verify page title is 'Wrong title'", *test_case.steps[2:]]}
        )
        mismatch_ready, mismatch_reasons = assess_deterministic_readiness(
            mismatched_title,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url=mismatched_title.page_url,
        )
        self.assertFalse(mismatch_ready)
        self.assertTrue(
            any("does not exactly match" in reason for reason in mismatch_reasons),
            msg="; ".join(mismatch_reasons),
        )

    def test_tinyfish_normalization_unwraps_markdown_urls(self) -> None:
        normalized = _normalize_exploration(
            validated_url="https://automationexercise.com/",
            result={
                "status": "completed",
                "title": "Automation Exercise",
                "pages": [
                    {
                        "url": "[https://automationexercise.com/](https://automationexercise.com/)",
                        "title": "Home",
                        "links": [
                            {
                                "text": "Signup / Login",
                                "url": "[https://automationexercise.com/login](https://automationexercise.com/login)",
                                "link_type": "internal",
                            }
                        ],
                    },
                    {
                        "url": "[Signup / Login](https://automationexercise.com/login)",
                        "title": "Login",
                    },
                ],
            },
            steps_taken=2,
            duration_seconds=1.5,
            run_id="run_tf_md",
        )
        self.assertEqual(
            [p.url for p in normalized.pages],
            ["https://automationexercise.com/", "https://automationexercise.com/login"],
        )
        self.assertEqual(
            normalized.pages[0].links[0].url,
            "https://automationexercise.com/login",
        )

    def _run_case(
        self,
        exploration: WebsiteExploration,
        tc: TestCase,
        pages: dict[str, dict[str, Any]],
    ):
        plan = TestPlan(
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            scope="navigation",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            disclaimer="Proposed test.",
            summary="Test plan.",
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
            return asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    [tc.test_id],
                    settings=self.settings,
                )
            )

    def test_execute_markdown_and_raw_absolute_selectors_against_relative_dom_href(self) -> None:
        exploration = _automation_exploration()
        pages_relative_dom = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {
                    "a[href='/login']": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Signup / Login",
                        attrs={"href": "/login"},
                        click_url="https://automationexercise.com/login",
                    )
                },
            },
            "https://automationexercise.com/login": {
                "status": 200,
                "elements": {
                    "h2:has-text('Login to your account')": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Login to your account",
                        tag="h2",
                    ),
                    "role=heading[name='Login to your account']": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Login to your account",
                        tag="h2",
                    ),
                },
            },
        }

        tc_markdown = TestCase(
            test_id="TC-002-MD",
            title="Saved plan with Markdown href executes cleanly",
            description="Unwraps saved Markdown href and matches relative DOM href.",
            page_url="https://automationexercise.com/",
            category="navigation",
            priority="high",
            steps=[
                "Navigate to https://automationexercise.com/",
                "Click the 'Signup / Login' link",
                "Verify URL is https://automationexercise.com/login",
                "Verify heading 'Login to your account' is visible",
            ],
            expected_result="Navigates to https://automationexercise.com/login and displays Login to your account heading.",
            locator_hints=[
                "a[href='[https://automationexercise.com/login](https://automationexercise.com/login)']",
                "h2:has-text('Login to your account')",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )
        res_md = self._run_case(exploration, tc_markdown, pages_relative_dom).results[0]
        self.assertEqual(res_md.status, "passed")
        self.assertEqual(res_md.verification_status, "passed")

        tc_raw_abs = tc_markdown.model_copy(
            update={
                "test_id": "TC-002-ABS",
                "locator_hints": [
                    "a[href='https://automationexercise.com/login']",
                    "h2:has-text('Login to your account')",
                ],
            }
        )
        res_abs = self._run_case(exploration, tc_raw_abs, pages_relative_dom).results[0]
        self.assertEqual(res_abs.status, "passed")
        self.assertEqual(res_abs.verification_status, "passed")

        tc_rel = tc_markdown.model_copy(
            update={
                "test_id": "TC-002-REL",
                "locator_hints": [
                    "a[href='/login']",
                    "h2:has-text('Login to your account')",
                ],
            }
        )
        res_rel = self._run_case(exploration, tc_rel, pages_relative_dom).results[0]
        self.assertEqual(res_rel.status, "passed")

        pages_absolute_dom = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {
                    "a[href='https://automationexercise.com/login']": _FakeElementState(
                        count=1,
                        visible=True,
                        text="Signup / Login",
                        attrs={"href": "https://automationexercise.com/login"},
                        click_url="https://automationexercise.com/login",
                    )
                },
            },
            "https://automationexercise.com/login": pages_relative_dom["https://automationexercise.com/login"],
        }
        res_rel_against_abs = self._run_case(exploration, tc_rel, pages_absolute_dom).results[0]
        self.assertEqual(res_rel_against_abs.status, "passed")

    def test_bounded_matching_preserves_ambiguity_visibility_and_missing_failure(self) -> None:
        exploration = _automation_exploration()
        tc_abs = TestCase(
            test_id="TC-002",
            title="Navigate to Signup / Login",
            description="Preserve strict matching and error behavior.",
            page_url="https://automationexercise.com/",
            category="navigation",
            priority="high",
            steps=[
                "Navigate to https://automationexercise.com/",
                "Click the 'Signup / Login' link",
                "Verify URL is https://automationexercise.com/login",
                "Verify heading 'Login to your account' is visible",
            ],
            expected_result="Navigates to https://automationexercise.com/login and displays Login to your account heading.",
            locator_hints=[
                "a[href='https://automationexercise.com/login']",
                "h2:has-text('Login to your account')",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
        )

        # Ambiguous relative fallback (count == 2) MUST remain blocked as ambiguous_element.
        ambiguous_pages = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {
                    "a[href='/login']": _FakeElementState(
                        count=2,
                        visible=True,
                        text="Signup / Login",
                        attrs={"href": "/login"},
                        click_url="https://automationexercise.com/login",
                    )
                },
            }
        }
        res_ambig = self._run_case(exploration, tc_abs, ambiguous_pages).results[0]
        self.assertEqual(res_ambig.status, "blocked")
        self.assertEqual(res_ambig.step_results[1].error_category, "ambiguous_element")

        # Hidden fallback link MUST fail visibility check.
        hidden_pages = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {
                    "a[href='/login']": _FakeElementState(
                        count=1,
                        visible=False,
                        text="Signup / Login",
                        attrs={"href": "/login"},
                        click_url="https://automationexercise.com/login",
                    )
                },
            }
        }
        res_hidden = self._run_case(exploration, tc_abs, hidden_pages).results[0]
        self.assertEqual(res_hidden.status, "failed")
        self.assertIn("not visible", res_hidden.step_results[1].error or "")

        # Missing element (both absolute and relative absent) MUST fail with 0 matching elements.
        missing_pages = {
            "https://automationexercise.com/": {
                "status": 200,
                "elements": {},
            }
        }
        res_missing = self._run_case(exploration, tc_abs, missing_pages).results[0]
        self.assertEqual(res_missing.status, "failed")
        self.assertEqual(res_missing.step_results[1].actual, "0 matching elements")
        self.assertEqual(
            res_missing.step_results[1].target,
            "a[href='https://automationexercise.com/login']",
        )


if __name__ == "__main__":
    unittest.main()
