"""Regression tests for Phase 4.3.1 structured heading evidence and selector grounding."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.config import Settings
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
from app.services.gemini import generate_test_plan_from_exploration
from app.services.playwright_executor import execute_test_cases
from app.services.step_grounding import assess_deterministic_readiness, build_evidence_index
from app.services.tinyfish import _normalize_pages


class _TagAwareLocator:
    def __init__(self, state: SimpleNamespace | None) -> None:
        self._state = state or SimpleNamespace(count=0, visible=False, text="", tag=None)

    async def count(self) -> int:
        return self._state.count

    async def is_visible(self) -> bool:
        return self._state.visible

    async def inner_text(self) -> str:
        return self._state.text

    async def evaluate(self, _script: str) -> str | None:
        return self._state.tag

    async def get_attribute(self, name: str) -> str | None:
        return getattr(self._state, "attrs", {}).get(name)

    async def is_checked(self) -> bool:
        return getattr(self._state, "checked", False)

    def nth(self, index: int) -> _TagAwareLocator:
        items = getattr(self._state, "indexed_states", [])
        if 0 <= index < len(items):
            return _TagAwareLocator(items[index])
        return self

    async def click(self, timeout: int | None = None) -> None:
        del timeout


class _TagAwarePage:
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

    def locator(self, selector: str) -> _TagAwareLocator:
        return _TagAwareLocator(self._elements.get(selector))

    async def screenshot(self, path: str, full_page: bool = True) -> None:
        del path, full_page


def _mock_playwright_from_site_map(site_map: dict[str, dict]):
    fake_page = _TagAwarePage(site_map)
    fake_context = MagicMock()
    fake_context.new_page = AsyncMock(return_value=fake_page)
    fake_context.close = AsyncMock()
    fake_browser = MagicMock()
    fake_browser.new_context = AsyncMock(return_value=fake_context)
    fake_browser.close = AsyncMock()
    fake_pw = MagicMock()
    fake_pw.chromium.launch = AsyncMock(return_value=fake_browser)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=fake_pw)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm


def _mock_genai(payload: dict) -> MagicMock:
    mock_aio = MagicMock()
    mock_aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(parsed=None, text=json.dumps(payload))
    )
    mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
    mock_aio.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(aio=mock_aio)


class Phase431HeadingEvidenceTests(unittest.TestCase):
    """Verify strict heading tag provenance across TinyFish, Gemini, grounding, and Playwright."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            gemini_api_key="test-gemini-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-key",
            exploration_store_dir=f"{self._temp_dir.name}/explorations",
            test_plan_store_dir=f"{self._temp_dir.name}/test_plans",
            execution_artifacts_dir=f"{self._temp_dir.name}/executions",
        )

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def _exploration_with_headings(self) -> WebsiteExploration:
        return WebsiteExploration(
            exploration_id="exp_headings_431",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet", "Dashboard"],
                    heading_items=[
                        HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom"),
                        HeadingInfo(text="Dashboard", tag="h1", tag_evidence="explicit_dom"),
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
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom"),
                    ],
                    interactive_elements=[
                        "[/checkboxes] Checkbox: checkbox 1 (unchecked)",
                        "[/checkboxes] Checkbox: checkbox 2 (checked)",
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/settings",
                    title="Settings",
                    headings=["Dashboard"],
                    heading_items=[
                        HeadingInfo(text="Dashboard", tag="h3", tag_evidence="explicit_dom"),
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/unknown-heading",
                    title="Unknown Heading Level",
                    headings=["Mystery Heading"],
                    heading_items=[
                        HeadingInfo(text="Mystery Heading", tag="h1", tag_evidence="unknown"),
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/provider-heading",
                    title="Provider Reported Heading Level",
                    headings=["Reported Heading"],
                    heading_items=[
                        HeadingInfo(text="Reported Heading", tag="h1"),  # omitted -> provider_reported
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/login",
                    title="Login",
                    headings=["Login Page"],
                    heading_items=[
                        HeadingInfo(text="Login Page", tag="h2", tag_evidence="explicit_dom"),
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
                            element_type="button",
                        )
                    ],
                ),
            ],
        )

    def test_explicit_h1_and_h3_evidence_support_matching_selectors_and_pass(self) -> None:
        exploration = self._exploration_with_headings()
        tc_h1 = TestCase(
            test_id="TC-H1",
            title="Verify explicit h1 homepage heading",
            description="Check h1 Welcome to the-internet.",
            page_url="https://the-internet.herokuapp.com/",
            category="ui",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Verify heading 'Welcome to the-internet' is visible",
            ],
            expected_result="Heading 'Welcome to the-internet' is visible.",
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet"],
        )
        tc_h3 = TestCase(
            test_id="TC-H3",
            title="Verify explicit h3 Checkboxes heading",
            description="Check h3 Checkboxes heading on /checkboxes.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="ui",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
            ],
            expected_result="Heading 'Checkboxes' is visible.",
            locator_hints=["h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            scope="headings",
            model="gemini-3.5-flash-lite",
            summary="Explicit heading tag assertions.",
            test_cases=[tc_h1, tc_h3],
        )
        cm = _mock_playwright_from_site_map(
            {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "elements": {
                        "h1:has-text('Welcome to the-internet')": SimpleNamespace(
                            count=1, visible=True, text="Welcome to the-internet", tag="h1"
                        )
                    },
                },
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {
                        "h3:has-text('Checkboxes')": SimpleNamespace(
                            count=1, visible=True, text="Checkboxes", tag="h3"
                        )
                    },
                },
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(execute_test_cases(exploration, plan, ["TC-H1", "TC-H3"], settings=self.settings))

        self.assertEqual(summary.passed_count, 2)
        self.assertEqual(summary.failed_count, 0)
        self.assertEqual(summary.blocked_count, 0)

    def test_unknown_or_provider_reported_heading_level_rejects_inferred_h1(self) -> None:
        exploration = self._exploration_with_headings()
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)

        for url, text in (
            ("https://the-internet.herokuapp.com/unknown-heading", "Mystery Heading"),
            ("https://the-internet.herokuapp.com/provider-heading", "Reported Heading"),
        ):
            with self.subTest(url=url):
                candidate = SimpleNamespace(
                    title=f"Check inferred h1 {text}",
                    page_url=url,
                    steps=[f"Open {url}", f"Verify heading '{text}' is visible"],
                    locator_hints=[f"h1:has-text('{text}')"],
                    expected_result=f"Heading '{text}' is visible.",
                )
                ok, reasons = assess_deterministic_readiness(
                    candidate,
                    exploration,
                    inspected_urls=inspected,
                    exact_lower=exact_lower,
                    evidence_tokens=evidence_tokens,
                    resolved_page_url=url,
                )
                self.assertFalse(ok)
                self.assertTrue(any("explicit_dom" in r or "unverified" in r.lower() for r in reasons))

    def test_similar_heading_text_across_pages_not_confused(self) -> None:
        exploration = self._exploration_with_headings()
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # On /settings, Dashboard is <h3>, NOT <h1> (even though / has <h1>Dashboard</h1>)
        wrong_page_tag = SimpleNamespace(
            title="Check Dashboard h1 on settings",
            page_url="https://the-internet.herokuapp.com/settings",
            steps=[
                "Open https://the-internet.herokuapp.com/settings",
                "Verify heading 'Dashboard' is visible",
            ],
            locator_hints=["h1:has-text('Dashboard')"],
            expected_result="Heading 'Dashboard' is visible.",
        )
        ok_wrong, reasons_wrong = assess_deterministic_readiness(
            wrong_page_tag,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/settings",
        )
        self.assertFalse(ok_wrong)
        self.assertTrue(any("contradicts" in r.lower() and "h3" in r.lower() for r in reasons_wrong))

        # Using exact <h3> on /settings is valid
        right_page_tag = SimpleNamespace(
            title="Check Dashboard h3 on settings",
            page_url="https://the-internet.herokuapp.com/settings",
            steps=[
                "Open https://the-internet.herokuapp.com/settings",
                "Verify heading 'Dashboard' is visible",
            ],
            locator_hints=["h3:has-text('Dashboard')"],
            expected_result="Heading 'Dashboard' is visible.",
        )
        ok_right, reasons_right = assess_deterministic_readiness(
            right_page_tag,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/settings",
        )
        self.assertTrue(ok_right, reasons_right)

        # Cross-page heading absence: 'Dashboard' does not exist on /login
        absent_on_login = SimpleNamespace(
            title="Check Dashboard heading on /login",
            page_url="https://the-internet.herokuapp.com/login",
            steps=[
                "Open https://the-internet.herokuapp.com/login",
                "Verify heading 'Dashboard' is visible",
            ],
            locator_hints=["h1:has-text('Dashboard')"],
            expected_result="Heading 'Dashboard' is visible.",
        )
        ok_absent, _ = assess_deterministic_readiness(
            absent_on_login,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok_absent)

    def test_gemini_cannot_promote_inferred_h1_for_h3_heading(self) -> None:
        exploration = self._exploration_with_headings()
        payload = {
            "summary": "Gemini tries to promote inferred h1 selector for Checkboxes (h3).",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify Checkboxes heading with wrong inferred h1",
                    "description": "Tests downgrade when Gemini emits h1 for an h3 heading.",
                    "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/checkboxes",
                        "Verify heading 'Checkboxes' is visible",
                    ],
                    "expected_result": "Heading 'Checkboxes' is visible.",
                    "locator_hints": ["h1:has-text('Checkboxes')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Checkboxes"],
                    "verification_instructions": "Assert heading.",
                    "assumptions": [],
                }
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(exploration, "checkboxes heading", settings=self.settings)
            )
        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[0].manual_review_required)
        self.assertIn("h3", plan.test_cases[0].manual_review_reason or "")

    def test_incorrect_heading_selectors_fail_or_block_and_other_assertions_work(self) -> None:
        exploration = self._exploration_with_headings()
        # 1. Wrong tag in stale test plan -> blocked before execution
        tc_wrong_tag = TestCase(
            test_id="TC-WRONG",
            title="Stale plan claiming h1 for h3 Checkboxes",
            description="Must block instead of running invalid inferred tag.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="ui",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
            ],
            expected_result="Heading 'Checkboxes' is visible.",
            locator_hints=["h1:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )
        # 2. Ambiguous heading selector (count > 1 on DOM) -> blocked
        tc_ambiguous = TestCase(
            test_id="TC-AMBIG",
            title="Ambiguous heading locator on live page",
            description="Blocks when DOM matches 2 headings.",
            page_url="https://the-internet.herokuapp.com/",
            category="ui",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Verify heading 'Welcome to the-internet' is visible",
            ],
            expected_result="Heading 'Welcome to the-internet' is visible.",
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet"],
        )
        # 3. Exploration says h3 explicit_dom, live DOM returns count=0 -> website_failure
        tc_missing_live = TestCase(
            test_id="TC-MISSING-LIVE",
            title="Live DOM missing expected h3 Checkboxes heading",
            description="Fails as website_failure when live DOM lacks expected explicit_dom heading.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="ui",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
            ],
            expected_result="Heading 'Checkboxes' is visible.",
            locator_hints=["h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )
        # 4. Existing navigation + checkbox assertions continue working cleanly
        tc_nav_and_cb = TestCase(
            test_id="TC-NAV",
            title="Navigate to Checkboxes and check heading + checkbox 1",
            description="Full navigation + h3 heading + checkbox state check.",
            page_url="https://the-internet.herokuapp.com/",
            category="navigation",
            priority="high",
            steps=[
                "Open https://the-internet.herokuapp.com/",
                "Click 'Checkboxes' link",
                "Assert URL is https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
            ],
            expected_result="Navigates to /checkboxes and shows 'Checkboxes' heading.",
            locator_hints=["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )
        tc_login_input = TestCase(
            test_id="TC-INPUT",
            title="Login username input visibility",
            description="Verify username input on /login.",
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
        plan = TestPlan(
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            scope="mixed heading and non-heading checks",
            model="gemini-3.5-flash-lite",
            summary="Mixed heading & interaction checks.",
            test_cases=[tc_wrong_tag, tc_ambiguous, tc_missing_live, tc_nav_and_cb, tc_login_input],
        )

        # First run TC-WRONG, TC-AMBIG, TC-MISSING-LIVE against site missing h3 on /checkboxes and duplicate h1 on /
        cm_bad = _mock_playwright_from_site_map(
            {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "elements": {
                        "h1:has-text('Welcome to the-internet')": SimpleNamespace(
                            count=2, visible=True, text="Welcome to the-internet", tag="h1"
                        )
                    },
                },
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {},
                },
            }
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_bad),
        ):
            bad_summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-WRONG", "TC-AMBIG", "TC-MISSING-LIVE"],
                    settings=self.settings,
                )
            )
        by_id = {r.test_id: r for r in bad_summary.results}
        self.assertEqual(by_id["TC-WRONG"].status, "blocked")
        self.assertEqual(by_id["TC-WRONG"].failure_origin, "blocked_ambiguous")
        self.assertEqual(by_id["TC-AMBIG"].status, "blocked")
        self.assertEqual(by_id["TC-AMBIG"].failure_origin, "blocked_ambiguous")
        self.assertEqual(by_id["TC-MISSING-LIVE"].status, "failed")
        self.assertEqual(by_id["TC-MISSING-LIVE"].failure_origin, "website_failure")

        # Next verify TC-NAV and TC-INPUT pass cleanly on valid site
        cm_good = _mock_playwright_from_site_map(
            {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "elements": {
                        "a[href='/checkboxes']": SimpleNamespace(count=1, visible=True, text="Checkboxes"),
                    },
                },
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {
                        "h3:has-text('Checkboxes')": SimpleNamespace(
                            count=1, visible=True, text="Checkboxes", tag="h3"
                        )
                    },
                },
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {
                        "input[name='username']": SimpleNamespace(
                            count=1, visible=True, attrs={"type": "text"}
                        )
                    },
                },
            }
        )
        # Ensure navigation link transitions page URL in fake page
        fake_page = _TagAwarePage(
            {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "elements": {"a[href='/checkboxes']": SimpleNamespace(count=1, visible=True, text="Checkboxes")},
                },
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {
                        "h3:has-text('Checkboxes')": SimpleNamespace(count=1, visible=True, text="Checkboxes", tag="h3")
                    },
                },
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {"input[name='username']": SimpleNamespace(count=1, visible=True, attrs={"type": "text"})},
                },
            }
        )
        orig_locator = fake_page.locator

        class _ClickNavLocator(_TagAwareLocator):
            async def click(self, timeout: int | None = None) -> None:
                del timeout
                await fake_page.goto("https://the-internet.herokuapp.com/checkboxes")

        def _nav_locator(sel: str):
            if sel == "a[href='/checkboxes']":
                return _ClickNavLocator(fake_page._elements.get(sel))
            return orig_locator(sel)

        fake_page.locator = _nav_locator  # type: ignore[method-assign]
        cm_good.return_value = None
        cm_good.__aenter__.return_value.chromium.launch.return_value.new_context.return_value.new_page.return_value = (
            fake_page
        )
        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm_good),
        ):
            good_summary = asyncio.run(
                execute_test_cases(exploration, plan, ["TC-NAV", "TC-INPUT"], settings=self.settings)
            )
        self.assertEqual(good_summary.passed_count, 2)

    def test_legacy_exploration_files_readable_and_tinyfish_normalizes_heading_items(self) -> None:
        legacy = WebsiteExploration.model_validate(
            {
                "exploration_id": "exp_cc4d12612bae438d",
                "url": "https://the-internet.herokuapp.com/",
                "status": "completed",
                "inspection_performed": True,
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                    }
                ],
            }
        )
        self.assertEqual(legacy.pages[0].headings, ["Checkboxes"])
        self.assertEqual(legacy.pages[0].heading_items, [])

        inspected, exact_lower, evidence_tokens = build_evidence_index(legacy)
        candidate = SimpleNamespace(
            title="Legacy inferred h1",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
            ],
            locator_hints=["h1:has-text('Checkboxes')"],
            expected_result="Heading 'Checkboxes' is visible.",
        )
        ok, reasons = assess_deterministic_readiness(
            candidate,
            legacy,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/checkboxes",
        )
        self.assertFalse(ok)
        self.assertTrue(any("explicit_dom" in r for r in reasons))

        # TinyFish _normalize_pages preserves explicit_dom h3 and clears unknown heading tags
        normalized_pages = _normalize_pages(
            raw_pages=[
                {
                    "url": "https://the-internet.herokuapp.com/checkboxes",
                    "headings": ["Checkboxes"],
                    "heading_items": [
                        {"text": "Checkboxes", "tag": "h3", "tag_evidence": "explicit_dom"},
                        {"text": "Side Note", "tag": "h2", "tag_evidence": "unknown"},
                    ],
                }
            ],
            validated_url="https://the-internet.herokuapp.com/",
            target_host="the-internet.herokuapp.com",
            top_title="The Internet",
            top_description=None,
        )
        items = normalized_pages[-1]["heading_items"]
        self.assertEqual(items[0]["tag"], "h3")
        # External TinyFish responses must never self-certify explicit_dom without independent DOM verification.
        self.assertEqual(items[0]["tag_evidence"], "provider_reported")
        self.assertIsNone(items[1]["tag"])
        self.assertEqual(items[1]["tag_evidence"], "unknown")


if __name__ == "__main__":
    unittest.main()
