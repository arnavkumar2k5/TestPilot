"""Regression tests for Phase 4.3.2 heading extraction accuracy and evidence validation."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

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
from app.services.tinyfish import explore_website
from tests.test_phase431_headings import _TagAwareLocator, _TagAwarePage, _mock_genai


class Phase432HeadingAccuracyTests(unittest.TestCase):
    """Verify TinyFish cannot forge explicit_dom heading evidence and conflicts/titles fail safely."""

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

    def test_page_title_and_banner_text_never_treated_as_headings_or_h1(self) -> None:
        exploration = WebsiteExploration(
            exploration_id="exp_title_banner",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            title="The Internet",
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=[],
                    heading_items=[],
                    page_sections=["[/] Header banner: Site Banner Brand", "[/] Flash messages region"],
                )
            ],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # 1. Page title must not act as h1 evidence
        title_cand = SimpleNamespace(
            title="Title mistaken as h1",
            page_url="https://the-internet.herokuapp.com/",
            steps=["Open https://the-internet.herokuapp.com/", "Verify heading 'The Internet' is visible"],
            locator_hints=["h1:has-text('The Internet')"],
            expected_result="Heading 'The Internet' is visible.",
        )
        ok_title, reasons_title = assess_deterministic_readiness(
            title_cand,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertFalse(ok_title)
        self.assertTrue(any("not found in structured exploration" in r.lower() for r in reasons_title))

        # 2. Banner text in page_sections must not act as heading evidence
        banner_cand = SimpleNamespace(
            title="Banner text mistaken as h1",
            page_url="https://the-internet.herokuapp.com/",
            steps=["Open https://the-internet.herokuapp.com/", "Verify heading 'Site Banner Brand' is visible"],
            locator_hints=["h1:has-text('Site Banner Brand')"],
            expected_result="Heading 'Site Banner Brand' is visible.",
        )
        ok_banner, _ = assess_deterministic_readiness(
            banner_cand,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertFalse(ok_banner)

    def test_provider_reported_heading_cannot_self_certify_explicit_dom_and_clean_suffixes(self) -> None:
        raw_tinyfish_envelope = {
            "run_id": "run_tiny_heading_432",
            "status": "COMPLETED",
            "num_of_steps": 5,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "description": "Examples app",
                "exploration_summary": "Inspected homepage and /login.",
                "authentication_required": False,
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/",
                        "title": "The Internet",
                        "headings": ["The Internet (h1)", "Welcome to the-internet (h2)"],
                        "heading_items": [
                            {"text": "The Internet (h1)", "tag": "h1", "tag_evidence": "explicit_dom"},
                            {"text": "Welcome to the-internet", "tag": "h2", "tag_evidence": "explicit_dom"},
                        ],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": [],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/login",
                        "title": "The Internet",
                        "headings": ["Login Page"],
                        "heading_items": [
                            {"text": "Login Page", "tag": "h1", "tag_evidence": "explicit_dom"},
                        ],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": [],
                    },
                ],
                "navigation": [],
                "links": [],
                "buttons": [],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/", "/login"],
            },
        }
        mock_client = MagicMock()
        mock_client.post = AsyncMock(return_value=httpx.Response(200, json=raw_tinyfish_envelope))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("app.services.tinyfish.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_client),
        ):
            exploration = asyncio.run(
                explore_website("https://the-internet.herokuapp.com/", "homepage and login", settings=self.settings)
            )

        # Inline (h1)/(h2) suffixes stripped cleanly; provider claims demoted to provider_reported!
        self.assertEqual(exploration.pages[0].headings, ["The Internet", "Welcome to the-internet"])
        self.assertEqual(exploration.pages[0].heading_items[0].text, "The Internet")
        self.assertEqual(exploration.pages[0].heading_items[0].tag_evidence, "provider_reported")
        self.assertEqual(exploration.pages[1].heading_items[0].tag_evidence, "provider_reported")

        # Gemini must downgrade tests using those unverified provider_reported heading tags!
        gemini_payload = {
            "summary": "Proposed tests relying on unverified provider heading tags.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Homepage provider heading h1",
                    "description": "Tries to use TinyFish provider_reported h1.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/", "Verify heading 'The Internet' is visible"],
                    "expected_result": "Heading 'The Internet' is visible.",
                    "locator_hints": ["h1:has-text('The Internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["The Internet"],
                    "verification_instructions": "Verify heading.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Login provider heading h1",
                    "description": "Tries to use TinyFish provider_reported h1 on /login.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/login", "Verify heading 'Login Page' is visible"],
                    "expected_result": "Heading 'Login Page' is visible.",
                    "locator_hints": ["h1:has-text('Login Page')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Login Page"],
                    "verification_instructions": "Verify heading.",
                    "assumptions": [],
                },
            ],
        }
        with patch("app.services.gemini.genai.Client", return_value=_mock_genai(gemini_payload)):
            plan = asyncio.run(
                generate_test_plan_from_exploration(exploration, "headings", settings=self.settings)
            )
        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")

    def test_explicit_h1_h2_login_h2_and_checkbox_h3_work_and_login_h1_rejected(self) -> None:
        exploration = WebsiteExploration(
            exploration_id="exp_explicit_all",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    title="The Internet",
                    headings=["Welcome to the-internet", "Available Examples"],
                    heading_items=[
                        HeadingInfo(text="Welcome to the-internet", tag="h1", tag_evidence="explicit_dom"),
                        HeadingInfo(text="Available Examples", tag="h2", tag_evidence="explicit_dom"),
                    ],
                    links=[
                        LinkInfo(
                            text="Checkboxes",
                            url="https://the-internet.herokuapp.com/checkboxes",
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
                        HeadingInfo(text="Login Page", tag="h2", tag_evidence="explicit_dom"),
                    ],
                    forms=[
                        FormInfo(
                            form_name="login",
                            page_url="https://the-internet.herokuapp.com/login",
                            fields=[FieldInfo(name="username", type="text", type_evidence="explicit_dom")],
                            submit_button_label="Login",
                        )
                    ],
                    buttons=[ButtonInfo(text="Login", element_type="submit")],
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
            ],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # Login h2 valid, login h1 rejected
        login_h2 = SimpleNamespace(
            title="Login h2 valid",
            page_url="https://the-internet.herokuapp.com/login",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify heading 'Login Page' is visible"],
            locator_hints=["h2:has-text('Login Page')"],
            expected_result="Heading 'Login Page' is visible.",
        )
        ok_h2, r_h2 = assess_deterministic_readiness(
            login_h2,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertTrue(ok_h2, r_h2)

        login_h1 = SimpleNamespace(
            title="Login h1 invalid",
            page_url="https://the-internet.herokuapp.com/login",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify heading 'Login Page' is visible"],
            locator_hints=["h1:has-text('Login Page')"],
            expected_result="Heading 'Login Page' is visible.",
        )
        ok_h1, r_h1 = assess_deterministic_readiness(
            login_h1,
            exploration,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok_h1)
        self.assertTrue(any("h2" in r for r in r_h1))

        # Execute valid h1+h2, h3+checkboxes, nav, input AND wrong login h1 (must never pass)
        tc_home = TestCase(
            test_id="TC-HOME",
            title="Homepage h1 and h2 headings",
            description="Check h1 and h2 on homepage.",
            page_url="https://the-internet.herokuapp.com/",
            category="ui",
            priority="high",
            steps=["Open https://the-internet.herokuapp.com/", "Verify headings are visible"],
            expected_result="Headings Welcome to the-internet and Available Examples are visible.",
            locator_hints=["h1:has-text('Welcome to the-internet')", "h2:has-text('Available Examples')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Welcome to the-internet", "Available Examples"],
        )
        tc_cb = TestCase(
            test_id="TC-CB",
            title="Checkboxes h3 and states",
            description="Check h3 Checkboxes and checkboxes 1 & 2.",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            category="functional",
            priority="medium",
            steps=[
                "Open https://the-internet.herokuapp.com/checkboxes",
                "Verify heading 'Checkboxes' is visible",
                "Verify checkbox 1 is unchecked by default",
                "Verify checkbox 2 is checked by default",
            ],
            expected_result="Checkboxes heading visible, checkbox 1 unchecked and checkbox 2 checked.",
            locator_hints=[
                "h3:has-text('Checkboxes')",
                "input[type='checkbox']:nth-of-type(1)",
                "input[type='checkbox']:nth-of-type(2)",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes", "checkbox 1", "checkbox 2"],
        )
        tc_bad_login_h1 = TestCase(
            test_id="TC-BAD-LOGIN-H1",
            title="Wrong login h1 heading",
            description="Must be blocked cleanly, never pass.",
            page_url="https://the-internet.herokuapp.com/login",
            category="ui",
            priority="high",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify heading 'Login Page' is visible"],
            expected_result="Heading 'Login Page' is visible.",
            locator_hints=["h1:has-text('Login Page')"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Login Page"],
        )
        plan = TestPlan(
            exploration_id=exploration.exploration_id,
            url=exploration.url,
            scope="explicit headings + checkboxes",
            model="gemini-3.5-flash-lite",
            summary="Test plan.",
            test_cases=[tc_home, tc_cb, tc_bad_login_h1],
        )

        fake_page = _TagAwarePage(
            {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "elements": {
                        "h1:has-text('Welcome to the-internet')": SimpleNamespace(
                            count=1, visible=True, text="Welcome to the-internet", tag="h1"
                        ),
                        "h2:has-text('Available Examples')": SimpleNamespace(
                            count=1, visible=True, text="Available Examples", tag="h2"
                        ),
                    },
                },
                "https://the-internet.herokuapp.com/checkboxes": {
                    "status": 200,
                    "elements": {
                        "h3:has-text('Checkboxes')": SimpleNamespace(
                            count=1, visible=True, text="Checkboxes", tag="h3"
                        ),
                        "input[type='checkbox']:nth-of-type(1)": SimpleNamespace(
                            count=1, visible=True, checked=False
                        ),
                        "input[type='checkbox']:nth-of-type(2)": SimpleNamespace(
                            count=1, visible=True, checked=True
                        ),
                    },
                },
                "https://the-internet.herokuapp.com/login": {
                    "status": 200,
                    "elements": {},
                },
            }
        )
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

        with (
            patch("app.services.playwright_executor.verify_public_dns_resolution", new=AsyncMock(return_value=None)),
            patch("app.services.playwright_executor.async_playwright", return_value=cm),
        ):
            summary = asyncio.run(
                execute_test_cases(
                    exploration,
                    plan,
                    ["TC-HOME", "TC-CB", "TC-BAD-LOGIN-H1"],
                    settings=self.settings,
                )
            )
        by_id = {r.test_id: r for r in summary.results}
        self.assertEqual(by_id["TC-HOME"].status, "passed")
        self.assertEqual(by_id["TC-CB"].status, "passed")
        self.assertEqual(by_id["TC-BAD-LOGIN-H1"].status, "blocked")
        self.assertNotEqual(by_id["TC-BAD-LOGIN-H1"].status, "passed")

    def test_conflicting_and_duplicate_heading_records_handled_safely(self) -> None:
        # Conflicting tags on same heading text must reject deterministic readiness
        conflict_exp = WebsiteExploration(
            exploration_id="exp_conflict",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/login",
                    title="The Internet",
                    headings=["Login Page"],
                    heading_items=[
                        HeadingInfo(text="Login Page", tag="h2", tag_evidence="explicit_dom"),
                        HeadingInfo(text="Login Page", tag="h1", tag_evidence="provider_reported"),
                    ],
                ),
                PageInfo(
                    url="https://the-internet.herokuapp.com/checkboxes",
                    title="The Internet",
                    headings=["Checkboxes"],
                    # Exact duplicate identical records remain safe
                    heading_items=[
                        HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom"),
                        HeadingInfo(text="Checkboxes", tag="h3", tag_evidence="explicit_dom"),
                    ],
                ),
            ],
        )
        inspected, exact_lower, evidence_tokens = build_evidence_index(conflict_exp)

        conflict_cand = SimpleNamespace(
            title="Check conflicting login heading",
            page_url="https://the-internet.herokuapp.com/login",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify heading 'Login Page' is visible"],
            locator_hints=["h2:has-text('Login Page')"],
            expected_result="Heading 'Login Page' is visible.",
        )
        ok_conf, r_conf = assess_deterministic_readiness(
            conflict_cand,
            conflict_exp,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok_conf)
        self.assertTrue(any("conflicting" in r.lower() for r in r_conf))

        dup_ident_cand = SimpleNamespace(
            title="Check deduplicated identical checkboxes heading",
            page_url="https://the-internet.herokuapp.com/checkboxes",
            steps=["Open https://the-internet.herokuapp.com/checkboxes", "Verify heading 'Checkboxes' is visible"],
            locator_hints=["h3:has-text('Checkboxes')"],
            expected_result="Heading 'Checkboxes' is visible.",
        )
        ok_dup, r_dup = assess_deterministic_readiness(
            dup_ident_cand,
            conflict_exp,
            inspected_urls=inspected,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/checkboxes",
        )
        self.assertTrue(ok_dup, r_dup)


if __name__ == "__main__":
    unittest.main()
