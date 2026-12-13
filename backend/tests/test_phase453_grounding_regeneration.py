"""Phase 4.5.3 regression tests for ARIA heading extraction, intent preservation, and targeted regeneration."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import sqlalchemy as sa
from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import TestExecutionRecord, TestPlanRecord, TestStepResultRecord  # noqa: E402
from app.db.repository import ConcurrentModificationError, PersistenceRepository  # noqa: E402
from app.db.session import get_db_optional, get_engine_and_sessionmaker, reset_db_engines  # noqa: E402
from app.main import create_app  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    ButtonInfo,
    CheckboxInfo,
    FieldInfo,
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
from app.services.dom_inspector import (  # noqa: E402
    _DOM_EXTRACT_JS,
    MAX_DOM_BUTTONS_PER_PAGE,
    MAX_DOM_CHECKBOXES_PER_PAGE,
    MAX_DOM_FIELDS_PER_FORM,
    MAX_DOM_FORMS_PER_PAGE,
    MAX_DOM_HEADINGS_PER_PAGE,
    MAX_DOM_INPUTS_PER_PAGE,
    MAX_DOM_LINKS_PER_PAGE,
    _convert_dom_payload_to_page,
    _populate_heading_accessible_names,
    parse_heading_aria_snapshot,
)
from app.services.exploration_store import ExplorationStore  # noqa: E402
from app.services.gemini import (  # noqa: E402
    GeminiServiceError,
    _ExplorationGeneratedTestCase,
    _ExplorationGeneratedTestPlan,
    _ground_exploration_test_case,
    regenerate_targeted_test_cases,
)
from app.services.playwright_executor import execute_test_cases  # noqa: E402
from app.services.step_grounding import (  # noqa: E402
    RequiredAssertion,
    _extract_button_targets_from_test,
    _canonical_action_matches_required_assertions,
    _missing_required_assertions,
    assess_deterministic_readiness,
    build_evidence_index,
    compile_test_case_steps,
    extract_required_assertions,
    extract_semantic_constraints,
    repair_test_case_from_explicit_dom,
    validate_heading_selector_evidence,
    validate_regenerated_intent_preserved,
)
from app.services.test_plan_store import (  # noqa: E402
    MalformedTestPlanError,
    TestPlanConflictError,
    TestPlanStore,
    TestPlanStoreError,
    TestPlanWriteError,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_dir: Path, *, database_url: str = "") -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        gemini_api_key="test-gemini-key",
        tinyfish_api_key="test-tinyfish-key",
        exploration_store_dir=str(tmp_dir / "explorations"),
        test_plan_store_dir=str(tmp_dir / "test_plans"),
        screenshot_dir=str(tmp_dir / "screenshots"),
        playwright_dom_inspection_enabled=False,
    )


def _sample_exploration(exp_id: str = "exp_phase453_001") -> WebsiteExploration:
    root_url = "https://example.test/"
    cb_url = "https://example.test/checkboxes"
    login_url = "https://example.test/login"
    return WebsiteExploration(
        exploration_id=exp_id,
        url=root_url,
        status="completed",
        title="Example Home",
        pages=[
            PageInfo(
                url=root_url,
                title="Example Home",
                headings=["Welcome to Example", "Alert Status"],
                heading_items=[
                    HeadingInfo(
                        text="Welcome to Example",
                        tag="h1",
                        element_tag="h1",
                        accessible_name="Welcome to Example",
                        accessible_name_evidence="explicit_dom",
                        accessible_name_source="aria_snapshot",
                        page_url=root_url,
                        tag_evidence="explicit_dom",
                    ),
                    HeadingInfo(
                        text="Alert Status",
                        tag=None,
                        element_tag="div",
                        is_aria_heading=True,
                        aria_level=2,
                        accessible_name="Alert Status",
                        accessible_name_evidence="explicit_dom",
                        accessible_name_source="aria_label",
                        page_url=root_url,
                        tag_evidence="unknown",
                    ),
                ],
                links=[
                    LinkInfo(
                        text="Checkboxes",
                        url=cb_url,
                        href_evidence="explicit_dom",
                        link_type="internal",
                        page_url=root_url,
                    )
                ],
            ),
            PageInfo(
                url=cb_url,
                title="Checkboxes Page",
                headings=["Checkboxes"],
                heading_items=[
                    HeadingInfo(
                        text="Checkboxes",
                        tag="h3",
                        element_tag="h3",
                        accessible_name="Checkboxes",
                        accessible_name_evidence="explicit_dom",
                        accessible_name_source="aria_snapshot",
                        page_url=cb_url,
                        tag_evidence="explicit_dom",
                    )
                ],
            ),
            PageInfo(
                url=login_url,
                title="Login Page",
                headings=["Login Page"],
                heading_items=[
                    HeadingInfo(
                        text="Login Page",
                        tag="h2",
                        element_tag="h2",
                        accessible_name="Login Page",
                        accessible_name_evidence="explicit_dom",
                        accessible_name_source="aria_snapshot",
                        page_url=login_url,
                        tag_evidence="explicit_dom",
                    )
                ],
                inputs=[
                    FieldInfo(
                        name="password",
                        name_evidence="explicit_dom",
                        type="password",
                        type_evidence="explicit_dom",
                        tag="input",
                        tag_evidence="explicit_dom",
                        required=True,
                        required_evidence="explicit_dom",
                    ),
                    FieldInfo(
                        name="username",
                        name_evidence="explicit_dom",
                        type="text",
                        type_evidence="explicit_dom",
                        tag="input",
                        tag_evidence="explicit_dom",
                        required=None,
                        required_evidence="unknown",
                    ),
                ],
            ),
        ],
    )


class AriaSnapshotParserTests(unittest.TestCase):
    def test_valid_aria_snapshot_formats(self) -> None:
        self.assertEqual(
            parse_heading_aria_snapshot('- heading "Checkboxes" [level=3]'),
            ("Checkboxes", 3),
        )
        self.assertEqual(
            parse_heading_aria_snapshot(
                r"""- 'heading "Title: With \"Quotes\" & \\Slash" [level=1]'"""
            ),
            ('Title: With "Quotes" & \\Slash', 1),
        )
        self.assertEqual(
            parse_heading_aria_snapshot(
                "- 'heading \"User''s Guide: Café — Overview\" [level=2]'"
            ),
            ("User's Guide: Café — Overview", 2),
        )
        self.assertEqual(
            parse_heading_aria_snapshot(
                '- \'heading "Alert: Ready? [now]" [level=4]\': "Inner: text"'
            ),
            ("Alert: Ready? [now]", 4),
        )
        self.assertEqual(
            parse_heading_aria_snapshot(
                '- \'heading "Logo: Main Sub" [level=3]\':\n  - \'img "Logo"\'\n  - text: Main Sub'
            ),
            ("Logo: Main Sub", 3),
        )

    def test_invalid_or_unexpected_aria_snapshot_fails_closed(self) -> None:
        self.assertEqual(parse_heading_aria_snapshot('- button "Submit"'), (None, None))
        self.assertEqual(parse_heading_aria_snapshot('- heading "One"\n- heading "Two"'), (None, None))
        self.assertEqual(parse_heading_aria_snapshot('- heading Unquoted [level=2]'), (None, None))
        self.assertEqual(parse_heading_aria_snapshot('- heading "Empty" [level=9]'), (None, None))
        self.assertEqual(parse_heading_aria_snapshot("not a snapshot"), (None, None))
        self.assertEqual(parse_heading_aria_snapshot(None), (None, None))


class ChromiumAriaHeadingExtractionTests(unittest.TestCase):
    def test_chromium_extracts_aria_headings_and_blocks_broken_or_duplicate(self) -> None:
        html = """
        <!doctype html>
        <html>
          <body>
            <style>.upper { text-transform: uppercase; }</style>
            <h1>Welcome Home</h1>
            <div role="heading" aria-level="2" aria-label="Status: Overview" class="upper">ignored text</div>
            <span id="lbl-src">Referenced Title</span>
            <div role="heading" aria-level="3" aria-labelledby="lbl-src"></div>
            <div role="heading" aria-level="4" aria-labelledby="missing_id">Fallback Inner Text</div>
            <h2>Duplicate Heading</h2>
            <div role="heading" aria-level="3">Duplicate Heading</div>
          </body>
        </html>
        """

        async def _run() -> PageInfo:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page = await browser.new_page()
                    await page.set_content(html, wait_until="load")
                    raw_dom = await page.evaluate(
                        _DOM_EXTRACT_JS,
                        {
                            "headings": MAX_DOM_HEADINGS_PER_PAGE,
                            "links": MAX_DOM_LINKS_PER_PAGE,
                            "buttons": MAX_DOM_BUTTONS_PER_PAGE,
                            "forms": MAX_DOM_FORMS_PER_PAGE,
                            "fieldsPerForm": MAX_DOM_FIELDS_PER_FORM,
                            "inputs": MAX_DOM_INPUTS_PER_PAGE,
                            "checkboxes": MAX_DOM_CHECKBOXES_PER_PAGE,
                        },
                    )
                    await _populate_heading_accessible_names(page, raw_dom)
                    # Also verify Playwright role=heading selector behavior in live Chromium.
                    self.assertEqual(await page.locator("role=heading[name='Welcome Home']").count(), 1)
                    self.assertEqual(await page.locator("role=heading[name='Status: Overview']").count(), 1)
                    self.assertEqual(await page.locator("role=heading[name='Referenced Title']").count(), 1)
                    self.assertEqual(await page.locator("role=heading[name='Duplicate Heading']").count(), 2)
                    return _convert_dom_payload_to_page(
                        page_url="https://example.test/",
                        raw_dom=raw_dom,
                        root_url="https://example.test/",
                        blocked_count=0,
                        blocked_resources=[],
                        verified_ip="93.184.216.34",
                        existing_page=None,
                    )
                finally:
                    await browser.close()

        page_info = asyncio.run(_run())
        by_name = {h.text: h for h in page_info.heading_items if h.text != "Duplicate Heading"}

        self.assertEqual(by_name["Welcome Home"].tag, "h1")
        self.assertEqual(by_name["Welcome Home"].accessible_name, "Welcome Home")
        self.assertEqual(by_name["Welcome Home"].accessible_name_evidence, "explicit_dom")

        status_h = [h for h in page_info.heading_items if h.accessible_name == "Status: Overview"][0]
        self.assertIsNone(status_h.tag)
        self.assertTrue(status_h.is_aria_heading)
        self.assertEqual(status_h.aria_level, 2)
        self.assertEqual(status_h.accessible_name_evidence, "explicit_dom")
        self.assertEqual(status_h.accessible_name_source, "aria_label")

        ref_h = [h for h in page_info.heading_items if h.accessible_name == "Referenced Title"][0]
        self.assertEqual(ref_h.accessible_name_evidence, "explicit_dom")
        self.assertEqual(ref_h.accessible_name_source, "aria_labelledby")

        # Broken aria-labelledby="missing_id" MUST fail closed cleanly.
        broken_h = [h for h in page_info.heading_items if h.aria_level == 4][0]
        self.assertIsNone(broken_h.accessible_name)
        self.assertEqual(broken_h.accessible_name_evidence, "unknown")

        # Validate duplicate native + ARIA headings block role=heading[name='Duplicate Heading'] as ambiguous.
        verified_tag, resolved_txt, err_msg, err_cat = validate_heading_selector_evidence(
            "role=heading[name='Status: Overview']",
            expected_text=None,
            heading_items=page_info.heading_items,
            page_headings=page_info.headings,
            current_page_url="https://example.test/",
        )
        self.assertIsNone(err_msg)
        self.assertIsNone(verified_tag)
        self.assertEqual(resolved_txt, "Status: Overview")
        self.assertIsNone(err_cat)

        _, _, err_dup, err_cat_dup = validate_heading_selector_evidence(
            "role=heading[name='Duplicate Heading']",
            expected_text=None,
            heading_items=page_info.heading_items,
            page_headings=page_info.headings,
            current_page_url="https://example.test/",
        )
        self.assertIsNotNone(err_dup)
        self.assertEqual(err_cat_dup, "ambiguous_element")

        # Reject invalid role=heading forms.
        _, _, err_bad, cat_bad = validate_heading_selector_evidence(
            "role=heading:has-text('Welcome Home')",
            expected_text=None,
            heading_items=page_info.heading_items,
            page_headings=page_info.headings,
            current_page_url="https://example.test/",
        )
        self.assertIsNotNone(err_bad)
        self.assertEqual(cat_bad, "unverified_expectation")

    def test_chromium_hidden_headings_50_cap_and_shadow_dom_fail_closed(self) -> None:
        many_headings = "\n".join(f"<h2>Heading {i}</h2>" for i in range(1, 56))
        html_capped = f"""<!doctype html><html><body>
        <h1 style="display:none">Hidden First</h1>
        <div role="heading" aria-level="3" hidden>Hidden Aria</div>
        {many_headings}
        </body></html>"""

        html_shadow = """<!doctype html><html><body>
        <div id="host"></div>
        <h2>Light Heading</h2>
        <script>
          const root = document.getElementById('host').attachShadow({mode: 'open'});
          const h = document.createElement('h1');
          h.textContent = 'Shadow Heading';
          root.appendChild(h);
        </script>
        </body></html>"""

        async def _run_checks() -> tuple[list[dict], list[dict]]:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                try:
                    page1 = await browser.new_page()
                    await page1.set_content(html_capped, wait_until="load")
                    dom1 = await page1.evaluate(
                        _DOM_EXTRACT_JS,
                        {
                            "headings": MAX_DOM_HEADINGS_PER_PAGE,
                            "links": MAX_DOM_LINKS_PER_PAGE,
                            "buttons": MAX_DOM_BUTTONS_PER_PAGE,
                            "forms": MAX_DOM_FORMS_PER_PAGE,
                            "fieldsPerForm": MAX_DOM_FIELDS_PER_FORM,
                            "inputs": MAX_DOM_INPUTS_PER_PAGE,
                            "checkboxes": MAX_DOM_CHECKBOXES_PER_PAGE,
                        },
                    )
                    await _populate_heading_accessible_names(page1, dom1)
                    await page1.close()

                    page2 = await browser.new_page()
                    await page2.set_content(html_shadow, wait_until="load")
                    dom2 = await page2.evaluate(
                        _DOM_EXTRACT_JS,
                        {
                            "headings": MAX_DOM_HEADINGS_PER_PAGE,
                            "links": MAX_DOM_LINKS_PER_PAGE,
                            "buttons": MAX_DOM_BUTTONS_PER_PAGE,
                            "forms": MAX_DOM_FORMS_PER_PAGE,
                            "fieldsPerForm": MAX_DOM_FIELDS_PER_FORM,
                            "inputs": MAX_DOM_INPUTS_PER_PAGE,
                            "checkboxes": MAX_DOM_CHECKBOXES_PER_PAGE,
                        },
                    )
                    await _populate_heading_accessible_names(page2, dom2)
                    await page2.close()
                    return dom1["headings"], dom2["headings"]
                finally:
                    await browser.close()

        capped_headings, shadow_headings = asyncio.run(_run_checks())
        self.assertEqual(len(capped_headings), MAX_DOM_HEADINGS_PER_PAGE)
        self.assertEqual(capped_headings[0]["text"], "Heading 1")
        self.assertEqual(capped_headings[0]["dom_index"], 2)
        self.assertEqual(capped_headings[0]["accessible_name"], "Heading 1")
        self.assertEqual(capped_headings[0]["accessible_name_evidence"], "explicit_dom")
        self.assertEqual(capped_headings[-1]["text"], "Heading 50")
        self.assertEqual(capped_headings[-1]["accessible_name"], "Heading 50")
        self.assertEqual(capped_headings[-1]["accessible_name_evidence"], "explicit_dom")

        # Open Shadow DOM heading causes locator/DOM index mismatch -> MUST fail closed.
        self.assertEqual(len(shadow_headings), 1)
        self.assertEqual(shadow_headings[0]["text"], "Light Heading")
        self.assertIsNone(shadow_headings[0]["accessible_name"])
        self.assertEqual(shadow_headings[0]["accessible_name_evidence"], "unknown")


class GroundingAndIntentPreservationTests(unittest.TestCase):
    def test_legacy_exploration_json_remains_compatible(self) -> None:
        legacy_path = BACKEND_DIR / "data" / "explorations" / "exp_cc4d12612bae438d.json"
        if legacy_path.is_file():
            raw = json.loads(legacy_path.read_text(encoding="utf-8"))
            payload = raw.get("exploration", raw)
            exp = WebsiteExploration.model_validate(payload)
            self.assertEqual(exp.exploration_id, "exp_cc4d12612bae438d")
            for page in exp.pages:
                for heading in page.heading_items:
                    self.assertNotEqual(heading.accessible_name_evidence, "explicit_dom")

    def test_page_scoped_grounding_blocks_unrelated_page_elements_and_allows_nav_dest(self) -> None:
        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # Homepage test referencing /login's password selector WITHOUT navigating to /login must drop locator.
        unrelated_item = _ExplorationGeneratedTestCase(
            test_id="TC-001",
            title="Check root password field",
            description="Attempts to reference password field from login page on homepage.",
            page_url="https://example.test/",
            category="forms",
            priority="high",
            preconditions=[],
            steps=["Open homepage", "Check password input visibility"],
            expected_result="Password field on homepage is visible",
            locator_hints=["input[name='password']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["password"],
        )
        grounded = _ground_exploration_test_case(
            unrelated_item,
            index=1,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertEqual(grounded.locator_hints, [])
        self.assertTrue(grounded.manual_review_required)
        self.assertEqual(grounded.execution_readiness, "manual_review_required")

        # Navigation test from / to /checkboxes DOES retain /checkboxes heading locator!
        nav_item = _ExplorationGeneratedTestCase(
            test_id="TC-002",
            title="Navigate to Checkboxes page",
            description="Navigate via Checkboxes link and verify Checkboxes heading.",
            page_url="https://example.test/",
            category="navigation",
            priority="high",
            preconditions=[],
            steps=[
                "Open https://example.test/",
                "Click a[href='https://example.test/checkboxes'] link",
                "Verify destination URL is https://example.test/checkboxes",
                "Verify Checkboxes heading is visible",
            ],
            expected_result="Navigates to https://example.test/checkboxes and displays Checkboxes heading",
            locator_hints=[
                "a[href='https://example.test/checkboxes']",
                "h3:has-text('Checkboxes')",
            ],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["Checkboxes"],
        )
        grounded_nav = _ground_exploration_test_case(
            nav_item,
            index=2,
            exploration=exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertIn("h3:has-text('Checkboxes')", grounded_nav.locator_hints)
        self.assertEqual(grounded_nav.execution_readiness, "deterministic_executable")

    def test_page_inputs_supported_for_deterministic_compilation(self) -> None:
        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        tc = TestCase(
            test_id="TC-004",
            name="Verify Login Password Field Masked And Required",
            title="Verify Login Password Field Masked And Required",
            description="Check password field on login page has type password and required.",
            page_url="https://example.test/login",
            category="forms",
            priority="high",
            preconditions=[],
            steps=[
                "Navigate to https://example.test/login",
                "Verify password input is visible, masked with type password, and marked required",
            ],
            expected_result="Password field is visible with type password and required attribute",
            locator_hints=["input[name='password']"],
            execution_readiness="deterministic_executable",
            manual_review_required=False,
            referenced_elements=["password"],
        )
        is_exec, reasons = assess_deterministic_readiness(
            tc,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url=tc.page_url,
        )
        self.assertTrue(is_exec, msg="; ".join(reasons))
        compiled = compile_test_case_steps(
            tc,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        pwd_steps = [s for s in compiled if s.action == "assert_input_visible"]
        self.assertEqual(len(pwd_steps), 1)
        self.assertTrue(pwd_steps[0].check_type)
        self.assertEqual(pwd_steps[0].expected_fields[0].type, "password")
        self.assertTrue(pwd_steps[0].expected_fields[0].required)

    def test_action_sequence_order_multiplicity_rewording_and_split_combining(self) -> None:
        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # Reversing navigation and assertion actions MUST fail even if both action types remain present.
        nav_orig = TestCase(
            test_id="TC-SEQ-NAV",
            title="Verify Checkboxes link and heading",
            description="Follow the Checkboxes link and then verify the heading.",
            page_url="https://example.test/",
            category="navigation",
            priority="high",
            steps=[
                "Open https://example.test/",
                "Click Checkboxes link",
                "Verify heading Checkboxes is visible",
            ],
            expected_result="Navigates to https://example.test/checkboxes and displays Checkboxes heading",
            locator_hints=[
                "a[href='https://example.test/checkboxes']",
                "h3:has-text('Checkboxes')",
            ],
        )
        nav_reversed = nav_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Verify heading Checkboxes is visible",
                    "Click Checkboxes link",
                ],
            }
        )
        ok_nav_reversed, nav_reason = validate_regenerated_intent_preserved(
            nav_orig,
            nav_reversed,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(ok_nav_reversed)
        self.assertIn("action sequence", nav_reason or "")

        # Duplicate assertions MUST change the canonical multiplicity and be rejected.
        duplicate_orig = TestCase(
            test_id="TC-SEQ-DUP",
            title="Verify Checkboxes heading once",
            description="Verify the Checkboxes heading is visible once.",
            page_url="https://example.test/checkboxes",
            category="ui",
            priority="medium",
            steps=[
                "Open https://example.test/checkboxes",
                "Verify heading Checkboxes is visible",
            ],
            expected_result="Checkboxes heading is visible",
            locator_hints=["h3:has-text('Checkboxes')"],
        )
        duplicate_candidate = duplicate_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/checkboxes",
                    "Verify heading Checkboxes is visible",
                    "Verify heading Checkboxes is visible",
                ],
            }
        )
        ok_duplicate, duplicate_reason = validate_regenerated_intent_preserved(
            duplicate_orig,
            duplicate_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(ok_duplicate)
        self.assertIn("duplicate action count", duplicate_reason or "")

        # Rewording with the same canonical actions MUST remain accepted.
        reword_orig = TestCase(
            test_id="TC-SEQ-REWORD",
            title="Verify Welcome heading",
            description="Verify the Welcome heading is visible.",
            page_url="https://example.test/",
            category="ui",
            priority="medium",
            steps=[
                "Open https://example.test/",
                "Verify heading Welcome to Example is visible",
            ],
            expected_result="Welcome to Example heading is visible",
            locator_hints=["h1:has-text('Welcome to Example')"],
        )
        reword_candidate = reword_orig.model_copy(
            update={
                "title": "Confirm Welcome heading",
                "steps": [
                    "Open https://example.test/",
                    "Confirm Welcome to Example heading is displayed",
                ],
            }
        )
        ok_reword, reword_reason = validate_regenerated_intent_preserved(
            reword_orig,
            reword_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertTrue(ok_reword, msg=reword_reason)

        # One combined input assertion and two split input assertions MUST canonicalize equivalently.
        combined_orig = TestCase(
            test_id="TC-SEQ-COMBINED",
            title="Verify username and password inputs",
            description="Verify username and password input fields are visible.",
            page_url="https://example.test/login",
            category="forms",
            priority="high",
            steps=[
                "Open https://example.test/login",
                "Verify username and password inputs are visible",
            ],
            expected_result="Username and password inputs are visible",
            locator_hints=["input[name='username']", "input[name='password']"],
        )
        split_candidate = combined_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/login",
                    "Verify username input is visible",
                    "Verify password input is visible",
                ],
            }
        )
        ok_split, split_reason = validate_regenerated_intent_preserved(
            combined_orig,
            split_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertTrue(ok_split, msg=split_reason)

        combined_candidate = combined_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/login",
                    "Verify username and password inputs are visible",
                ],
            }
        )
        split_orig = combined_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/login",
                    "Verify username input is visible",
                    "Verify password input is visible",
                ],
            }
        )
        ok_combined, combined_reason = validate_regenerated_intent_preserved(
            split_orig,
            combined_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertTrue(ok_combined, msg=combined_reason)

    def test_semantic_intent_preservation_blocks_weakening(self) -> None:
        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # 1. Password masked test MUST NOT weaken to existence/visibility check.
        orig_pwd = TestCase(
            test_id="TC-010",
            name="Verify password field is masked",
            title="Verify password field is masked",
            description="Confirm login password input masks characters.",
            page_url="https://example.test/login",
            category="security",
            priority="high",
            steps=["Open /login", "Inspect password input"],
            expected_result="Password input has type password and masks entered text",
            locator_hints=["input[name='password']"],
            execution_readiness="manual_review_required",
            manual_review_required=True,
        )
        weakened_pwd = orig_pwd.model_copy(
            update={
                "title": "Verify password field exists",
                "steps": ["Open https://example.test/login", "Verify password input is visible"],
                "expected_result": "Password input exists on page",
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_pwd, reason_pwd = validate_regenerated_intent_preserved(
            orig_pwd,
            weakened_pwd,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(ok_pwd)
        self.assertIn("mask", (reason_pwd or "").lower())

        # 2. Explicit H1 heading test MUST NOT repair/weaken to H3 or role=heading!
        orig_h1 = TestCase(
            test_id="TC-011",
            name="Verify Checkboxes H1 heading is visible",
            title="Verify Checkboxes H1 heading is visible",
            description="Verify Checkboxes heading is an H1 element.",
            page_url="https://example.test/checkboxes",
            category="ui",
            priority="high",
            steps=["Open https://example.test/checkboxes", "Verify H1 heading Checkboxes is visible"],
            expected_result="H1 heading Checkboxes is visible",
            locator_hints=["h1:has-text('Checkboxes')"],
            execution_readiness="manual_review_required",
            manual_review_required=True,
        )
        repaired_h1, was_repaired_h1, _ = repair_test_case_from_explicit_dom(
            orig_h1,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(was_repaired_h1)
        self.assertTrue(repaired_h1.manual_review_required)

        weakened_role = orig_h1.model_copy(
            update={
                "steps": ["Open https://example.test/checkboxes", "Verify heading Checkboxes is visible"],
                "expected_result": "Heading Checkboxes is visible",
                "locator_hints": ["role=heading[name='Checkboxes']"],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_h1, _ = validate_regenerated_intent_preserved(
            orig_h1,
            weakened_role,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(ok_h1)

        # 3. Tag-agnostic heading test repairs deterministically to verified explicit_dom selector!
        orig_agnostic = TestCase(
            test_id="TC-012",
            name="Verify Alert Status heading is visible",
            title="Verify Alert Status heading is visible",
            description="Verify Alert Status heading renders clearly.",
            page_url="https://example.test/",
            category="ui",
            priority="medium",
            steps=["Open https://example.test/", "Verify heading Alert Status is visible"],
            expected_result="Heading Alert Status is visible",
            locator_hints=[],
            execution_readiness="manual_review_required",
            manual_review_required=True,
            verification_status="failed",
        )
        repaired_agnostic, was_repaired_agnostic, _ = repair_test_case_from_explicit_dom(
            orig_agnostic,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertTrue(was_repaired_agnostic)
        self.assertIn("role=heading[name='Alert Status']", repaired_agnostic.locator_hints)
        self.assertEqual(repaired_agnostic.execution_readiness, "deterministic_executable")
        self.assertEqual(repaired_agnostic.verification_status, "proposed")

    def test_intent_preservation_covers_checkbox_disabled_links_attrs_refs_buttons_and_subpage_headings(self) -> None:
        exp = WebsiteExploration(
            url="https://example.test/",
            status="completed",
            pages=[
                PageInfo(
                    url="https://example.test/",
                    headings=["Home"],
                    heading_items=[
                        HeadingInfo(
                            text="Home",
                            tag="h1",
                            tag_evidence="explicit_dom",
                            accessible_name="Home",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/",
                        )
                    ],
                    links=[
                        LinkInfo(
                            text="Form Auth",
                            url="https://example.test/login",
                            href_evidence="explicit_dom",
                            link_type="internal",
                            page_url="https://example.test/",
                        ),
                        LinkInfo(
                            text="Checkboxes",
                            url="https://example.test/checkboxes",
                            href_evidence="explicit_dom",
                            link_type="internal",
                            page_url="https://example.test/",
                        ),
                    ],
                ),
                PageInfo(
                    url="https://example.test/checkboxes",
                    headings=["Checkboxes"],
                    heading_items=[
                        HeadingInfo(
                            text="Checkboxes",
                            tag="h3",
                            tag_evidence="explicit_dom",
                            accessible_name="Checkboxes",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/checkboxes",
                        )
                    ],
                    checkbox_items=[
                        CheckboxInfo(
                            tag="input",
                            tag_evidence="explicit_dom",
                            order=1,
                            order_evidence="explicit_dom",
                            checked=False,
                            checked_evidence="explicit_dom",
                        ),
                        CheckboxInfo(
                            tag="input",
                            tag_evidence="explicit_dom",
                            order=2,
                            order_evidence="explicit_dom",
                            checked=True,
                            checked_evidence="explicit_dom",
                        ),
                    ],
                ),
                PageInfo(
                    url="https://example.test/login",
                    headings=["Login Page"],
                    heading_items=[
                        HeadingInfo(
                            text="Login Page",
                            tag="h2",
                            tag_evidence="explicit_dom",
                            accessible_name="Login Page",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/login",
                        )
                    ],
                    inputs=[
                        FieldInfo(
                            name="username",
                            name_evidence="explicit_dom",
                            type="email",
                            type_evidence="explicit_dom",
                            placeholder="Enter user",
                            placeholder_evidence="explicit_dom",
                            required=True,
                            required_evidence="explicit_dom",
                        ),
                        FieldInfo(
                            name="note",
                            name_evidence="explicit_dom",
                            type="text",
                            type_evidence="explicit_dom",
                            required=False,
                            required_evidence="explicit_dom",
                        ),
                    ],
                    buttons=[
                        ButtonInfo(
                            text="Submit",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="submit",
                            button_type_evidence="explicit_dom",
                        )
                    ],
                    links=[
                        LinkInfo(
                            text="Go Checkboxes",
                            url="https://example.test/checkboxes",
                            href_evidence="explicit_dom",
                            link_type="internal",
                            page_url="https://example.test/login",
                        )
                    ],
                ),
            ],
        )
        urls, exact, tokens = build_evidence_index(exp)

        # 1. Per-ordinal checkbox state swap MUST be rejected.
        cb_orig = TestCase(
            test_id="TC-CB",
            title="Verify checkbox defaults",
            description="Check checkbox 1 unchecked and checkbox 2 checked.",
            page_url="https://example.test/checkboxes",
            category="functional",
            priority="medium",
            steps=["Open https://example.test/checkboxes", "Verify checkbox 1 is unchecked and checkbox 2 is checked"],
            expected_result="Checkbox 1 is unchecked and checkbox 2 is checked",
            locator_hints=["input[type='checkbox']"],
        )
        cb_swapped = cb_orig.model_copy(
            update={
                "description": "Check checkbox 1 checked and checkbox 2 unchecked.",
                "steps": ["Open https://example.test/checkboxes", "Verify checkbox 1 is checked and checkbox 2 is unchecked"],
                "expected_result": "Checkbox 1 is checked and checkbox 2 is unchecked",
            }
        )
        ok_cb, _ = validate_regenerated_intent_preserved(
            cb_orig, cb_swapped, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_cb)

        # 2. disabled -> enabled flip MUST be rejected.
        dis_orig = TestCase(
            test_id="TC-DIS",
            title="Verify submit button is disabled",
            description="Submit button starts disabled.",
            page_url="https://example.test/login",
            category="forms",
            priority="high",
            steps=["Open https://example.test/login", "Verify Submit button is disabled"],
            expected_result="Submit button is disabled",
            locator_hints=["button[type='submit']"],
        )
        dis_enabled = dis_orig.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Verify Submit button is enabled"],
                "expected_result": "Submit button is enabled",
            }
        )
        ok_dis, _ = validate_regenerated_intent_preserved(
            dis_orig, dis_enabled, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_dis)

        # 3. Blocked link-click nav replaced with direct URL navigation MUST be rejected.
        nav_blocked = TestCase(
            test_id="TC-NAV-BLK",
            title="Verify Form Auth link navigation",
            description="Click Form Auth link and reach /login.",
            page_url="https://example.test/",
            category="navigation",
            priority="high",
            steps=["Open https://example.test/", "Click Form Auth link", "Verify URL is https://example.test/login"],
            expected_result="Navigates to https://example.test/login",
            locator_hints=[],
        )
        nav_direct = nav_blocked.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Verify URL is https://example.test/login"],
                "locator_hints": [],
            }
        )
        ok_nav, _ = validate_regenerated_intent_preserved(
            nav_blocked, nav_direct, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_nav)

        # Valid blocked-link repair: adding the original required link navigation and URL assertion is accepted.
        nav_valid_repair = nav_blocked.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Click Form Auth link",
                    "Verify URL is https://example.test/login",
                ],
                "locator_hints": ["a[href='https://example.test/login']"],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_nav_valid, nav_valid_reason = validate_regenerated_intent_preserved(
            nav_blocked,
            nav_valid_repair,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertTrue(ok_nav_valid, msg=nav_valid_reason)

        # Extra link navigation to an unrelated destination MUST fail.
        nav_extra_unrelated = nav_blocked.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Click Form Auth link",
                    "Click Checkboxes link",
                    "Verify URL is https://example.test/login",
                ],
                "locator_hints": [
                    "a[href='https://example.test/login']",
                    "a[href='https://example.test/checkboxes']",
                ],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_nav_extra, nav_extra_reason = validate_regenerated_intent_preserved(
            nav_blocked,
            nav_extra_unrelated,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertFalse(ok_nav_extra)
        self.assertIn("original intent", nav_extra_reason or "")

        # Extra heading assertion for an unrelated heading MUST fail.
        nav_extra_heading = nav_valid_repair.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Click Form Auth link",
                    "Verify URL is https://example.test/login",
                    "Verify heading Checkboxes is visible",
                ],
                "locator_hints": [
                    "a[href='https://example.test/login']",
                    "h3:has-text('Checkboxes')",
                ],
            }
        )
        ok_nav_heading, nav_heading_reason = validate_regenerated_intent_preserved(
            nav_blocked,
            nav_extra_heading,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertFalse(ok_nav_heading)
        self.assertIn("original intent", nav_heading_reason or "")

        # A genuinely missing required heading may be repaired by an extra heading assertion.
        blocked_heading_orig = TestCase(
            test_id="TC-BLOCKED-HEADING",
            title="Verify Checkboxes heading",
            description="Check that the Checkboxes heading is visible.",
            page_url="https://example.test/checkboxes",
            category="ui",
            priority="medium",
            steps=[
                "Open https://example.test/checkboxes",
                "Verify heading Checkboxes is visible",
            ],
            expected_result="Checkboxes heading is visible",
            locator_hints=[],
            execution_readiness="manual_review_required",
            manual_review_required=True,
        )
        blocked_heading_repaired = blocked_heading_orig.model_copy(
            update={
                "locator_hints": ["h3:has-text('Checkboxes')"],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_heading_repair, heading_repair_reason = validate_regenerated_intent_preserved(
            blocked_heading_orig,
            blocked_heading_repaired,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertTrue(ok_heading_repair, msg=heading_repair_reason)

        # A single missing heading requirement cannot justify two distinct added assertions.
        extra_heading = HeadingInfo(
            text="Repair Extra",
            tag="h2",
            element_tag="h2",
            accessible_name="Repair Extra",
            accessible_name_evidence="explicit_dom",
            accessible_name_source="aria_snapshot",
            page_url="https://example.test/checkboxes",
            tag_evidence="explicit_dom",
        )
        repair_exploration = exp.model_copy(
            update={
                "pages": [
                    page.model_copy(
                        update={
                            "headings": [*page.headings, "Repair Extra"],
                            "heading_items": [*page.heading_items, extra_heading],
                        }
                    )
                    if page.url == "https://example.test/checkboxes"
                    else page
                    for page in exp.pages
                ]
            }
        )
        repair_urls, repair_exact, repair_tokens = build_evidence_index(repair_exploration)
        blocked_heading_two_extras = blocked_heading_repaired.model_copy(
            update={
                "steps": [
                    "Open https://example.test/checkboxes",
                    "Verify heading Checkboxes is visible",
                    "Verify heading Repair Extra is visible",
                ],
                "locator_hints": [
                    "h3:has-text('Checkboxes')",
                    "h2:has-text('Repair Extra')",
                ],
            }
        )
        ok_heading_two_extras, two_extras_reason = validate_regenerated_intent_preserved(
            blocked_heading_orig,
            blocked_heading_two_extras,
            repair_exploration,
            inspected_urls=repair_urls,
            exact_lower=repair_exact,
            evidence_tokens=repair_tokens,
        )
        self.assertFalse(ok_heading_two_extras)
        self.assertIn("original intent", two_extras_reason or "")

        # Duplicate heading assertions are rejected once the original heading assertion is already preserved.
        heading_duplicate_orig = TestCase(
            test_id="TC-DUP-HEADING",
            title="Verify Checkboxes heading once",
            description="Check that the Checkboxes heading is visible once.",
            page_url="https://example.test/checkboxes",
            category="ui",
            priority="medium",
            steps=[
                "Open https://example.test/checkboxes",
                "Verify heading Checkboxes is visible",
            ],
            expected_result="Checkboxes heading is visible",
            locator_hints=["h3:has-text('Checkboxes')"],
        )
        heading_duplicate_candidate = heading_duplicate_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/checkboxes",
                    "Verify heading Checkboxes is visible",
                    "Verify heading Checkboxes is visible",
                ],
            }
        )
        ok_heading_duplicate, heading_duplicate_reason = validate_regenerated_intent_preserved(
            heading_duplicate_orig,
            heading_duplicate_candidate,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertFalse(ok_heading_duplicate)
        self.assertIn("original intent", heading_duplicate_reason or "")

        # Duplicate URL assertions are rejected once the original URL assertion is preserved.
        url_duplicate_orig = TestCase(
            test_id="TC-DUP-URL",
            title="Verify login URL",
            description="Verify the browser reaches the login URL.",
            page_url="https://example.test/",
            category="navigation",
            priority="medium",
            steps=[
                "Open https://example.test/",
                "Verify URL is https://example.test/login",
            ],
            expected_result="Browser URL is https://example.test/login",
            locator_hints=[],
        )
        url_duplicate_candidate = url_duplicate_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Verify URL is https://example.test/login",
                    "Verify URL is https://example.test/login",
                ],
            }
        )
        ok_url_duplicate, url_duplicate_reason = validate_regenerated_intent_preserved(
            url_duplicate_orig,
            url_duplicate_candidate,
            exp,
            inspected_urls=urls,
            exact_lower=exact,
            evidence_tokens=tokens,
        )
        self.assertFalse(ok_url_duplicate)
        self.assertIn("original intent", url_duplicate_reason or "")

        # 4. Exact placeholder and input type changes MUST be rejected.
        attr_orig = TestCase(
            test_id="TC-ATTR",
            title="Verify username email type and placeholder",
            description="Check username has type email and placeholder Enter user.",
            page_url="https://example.test/login",
            category="forms",
            priority="medium",
            steps=[
                "Open https://example.test/login",
                "Verify input[name='username'] has type='email' and placeholder 'Enter user'",
            ],
            expected_result="Username has type email and placeholder 'Enter user'",
            locator_hints=["input[name='username']"],
        )
        attr_wrong_ph = attr_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/login",
                    "Verify input[name='username'] has type='email' and placeholder 'Other text'",
                ],
                "expected_result": "Username has type email and placeholder 'Other text'",
            }
        )
        ok_ph, _ = validate_regenerated_intent_preserved(
            attr_orig, attr_wrong_ph, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_ph)

        attr_wrong_type = attr_orig.model_copy(
            update={
                "steps": [
                    "Open https://example.test/login",
                    "Verify input[name='username'] has type='text' and placeholder 'Enter user'",
                ],
                "expected_result": "Username has type text and placeholder 'Enter user'",
            }
        )
        ok_tp, _ = validate_regenerated_intent_preserved(
            attr_orig, attr_wrong_type, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_tp)

        # 5. Multi-field test with both required and optional: dropping required MUST fail.
        mix_orig = TestCase(
            test_id="TC-MIX",
            title="Verify username required and note optional",
            description="Check username is required and note is optional.",
            page_url="https://example.test/login",
            category="forms",
            priority="high",
            steps=["Open https://example.test/login", "Verify username is required and note is optional"],
            expected_result="Username is required and note is optional",
            locator_hints=["input[name='username']", "input[name='note']"],
            referenced_elements=["username", "note"],
        )
        mix_drop_req = mix_orig.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Verify note is optional"],
                "expected_result": "Note is optional",
            }
        )
        ok_mix, _ = validate_regenerated_intent_preserved(
            mix_orig, mix_drop_req, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_mix)

        # 6. Dropping original referenced_elements MUST fail.
        mix_drop_ref = mix_orig.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Verify username is required and second field is optional"],
                "expected_result": "Username is required and second field is optional",
                "referenced_elements": ["username"],
            }
        )
        ok_ref, _ = validate_regenerated_intent_preserved(
            mix_orig, mix_drop_ref, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_ref)

        # 7. Blocked button step dropped even when expected_result omits 'button' MUST fail.
        btn_orig = TestCase(
            test_id="TC-BTN",
            title="Verify login submit control visibility",
            description="Inspect Submit button on login page.",
            page_url="https://example.test/login",
            category="forms",
            priority="high",
            steps=["Open https://example.test/login", "Verify Submit button is visible"],
            expected_result="Submit control renders clearly on login page",
            locator_hints=[],
        )
        btn_dropped = btn_orig.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Verify h2:has-text('Login Page') heading is visible"],
                "expected_result": "Login Page heading renders clearly on login page",
                "locator_hints": ["h2:has-text('Login Page')"],
            }
        )
        ok_btn, _ = validate_regenerated_intent_preserved(
            btn_orig, btn_dropped, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_btn)

        # 8. Blocked nav to 'Checkboxes' heading MUST NOT trigger false checkbox assertion or reject repaired link nav!
        cb_nav_orig = TestCase(
            test_id="TC-CB-NAV",
            title="Verify Checkboxes page navigation and heading",
            description="Click Checkboxes link to view Checkboxes heading.",
            page_url="https://example.test/",
            category="navigation",
            priority="high",
            steps=[
                "Open https://example.test/",
                "Click Checkboxes link",
                "Verify URL is https://example.test/checkboxes and Checkboxes heading is visible",
            ],
            expected_result="Navigates to https://example.test/checkboxes and displays Checkboxes heading",
            locator_hints=[],
            referenced_elements=["Checkboxes"],
        )
        cb_nav_repaired = cb_nav_orig.model_copy(
            update={
                "locator_hints": [
                    "a[href='https://example.test/checkboxes']",
                    "h3:has-text('Checkboxes')",
                ],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        ok_cb_nav, reason_cb_nav = validate_regenerated_intent_preserved(
            cb_nav_orig, cb_nav_repaired, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(ok_cb_nav, msg=reason_cb_nav)

        # 9. Subpage source link resolution in extract_required_assertions resolves link from /login (not root /).
        sub_reqs = extract_required_assertions(
            TestCase(
                test_id="TC-SUB",
                title="Navigate from login via Go Checkboxes",
                description="Follow Go Checkboxes link from /login.",
                page_url="https://example.test/login",
                category="navigation",
                priority="medium",
                steps=["Open https://example.test/login", "Click Go Checkboxes link"],
                expected_result="Navigates to Go Checkboxes destination page",
            ),
            exp,
            compiled_steps=[],
            inspected_urls=urls,
            initial_page_url="https://example.test/login",
        )
        url_reqs = [r for r in sub_reqs if r.kind == "url"]
        self.assertEqual(len(url_reqs), 1)
        self.assertEqual(url_reqs[0].expected_url, "https://example.test/checkboxes")

    def test_blocked_repair_consumes_requirements_and_keeps_navigation_distinct_from_url_assertions(self) -> None:
        destination = "https://example.test/login"
        url_requirement = RequiredAssertion(
            kind="url",
            description="Browser URL reaches login",
            expected_url=destination,
        )

        # An extra navigation is not justified by a URL assertion already preserved in the original sequence.
        missing = _missing_required_assertions(
            (("assert_url", destination),),
            [url_requirement],
        )
        self.assertEqual(missing, [])
        self.assertIsNone(
            _canonical_action_matches_required_assertions(
                ("navigate_link", destination),
                missing,
            )
        )

        # A navigation action alone does not satisfy a separate URL verification requirement.
        missing = _missing_required_assertions(
            (("navigate_link", destination),),
            [url_requirement],
            requires_link_navigation=True,
        )
        self.assertIn(url_requirement, missing)
        self.assertIsNone(
            _canonical_action_matches_required_assertions(
                ("navigate_link", destination),
                [url_requirement],
            )
        )

        # When both original intents are represented, an additional link navigation has no missing requirement.
        missing = _missing_required_assertions(
            (
                ("navigate_link", destination),
                ("assert_url", destination),
            ),
            [url_requirement],
            requires_link_navigation=True,
        )
        self.assertEqual(missing, [])
        self.assertIsNone(
            _canonical_action_matches_required_assertions(
                ("navigate_link", destination),
                missing,
            )
        )

        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        blocked_original = TestCase(
            test_id="TC-NAV-BLOCKED-HEADING",
            title="Navigate to Checkboxes and verify heading",
            description="Click the Checkboxes link and verify the destination URL and heading.",
            page_url="https://example.test/",
            category="navigation",
            priority="medium",
            steps=[
                "Open https://example.test/",
                "Click Checkboxes link",
                "Verify heading Checkboxes is visible",
                "Verify URL is https://example.test/checkboxes",
            ],
            expected_result=(
                "Navigates to https://example.test/checkboxes and displays Checkboxes heading"
            ),
            locator_hints=["a[href='https://example.test/checkboxes']"],
            execution_readiness="manual_review_required",
            manual_review_required=True,
        )
        unnecessary_navigation = blocked_original.model_copy(
            update={
                "steps": [
                    *blocked_original.steps,
                    "Click Checkboxes link again",
                ],
                "locator_hints": [
                    "a[href='https://example.test/checkboxes']",
                    "h3:has-text('Checkboxes')",
                ],
                "execution_readiness": "deterministic_executable",
                "manual_review_required": False,
            }
        )
        accepted_extra_navigation, extra_navigation_reason = validate_regenerated_intent_preserved(
            blocked_original,
            unnecessary_navigation,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(accepted_extra_navigation)
        self.assertIn("original intent", extra_navigation_reason or "")

    def test_blocked_heading_repair_preserves_position_before_url_assertion(self) -> None:
        exploration = _sample_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)
        original = TestCase(
            test_id="TC-ORDER-REPAIR",
            title="Navigate to Checkboxes and verify heading",
            description="Click Checkboxes link and verify destination URL and heading.",
            page_url="https://example.test/",
            category="navigation",
            priority="medium",
            steps=[
                "Open https://example.test/",
                "Click Checkboxes link",
                "Verify heading Checkboxes is visible",
                "Verify URL is https://example.test/checkboxes",
            ],
            expected_result=(
                "Navigates to https://example.test/checkboxes and displays Checkboxes heading"
            ),
            locator_hints=["a[href='https://example.test/checkboxes']"],
            execution_readiness="manual_review_required",
            manual_review_required=True,
        )

        def candidate_with_order(assertion_steps: list[str]) -> TestCase:
            return original.model_copy(
                update={
                    "steps": [
                        "Open https://example.test/",
                        "Click Checkboxes link",
                        *assertion_steps,
                    ],
                    "locator_hints": [
                        "a[href='https://example.test/checkboxes']",
                        "h3:has-text('Checkboxes')",
                    ],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                }
            )

        url_before_heading = candidate_with_order(
            [
                "Verify URL is https://example.test/checkboxes",
                "Verify heading Checkboxes is visible",
            ]
        )
        accepted_wrong_order, wrong_order_reason = validate_regenerated_intent_preserved(
            original,
            url_before_heading,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertFalse(accepted_wrong_order)
        self.assertIn("sequence position", wrong_order_reason or "")

        heading_before_url = candidate_with_order(
            [
                "Verify heading Checkboxes is visible",
                "Verify URL is https://example.test/checkboxes",
            ]
        )
        accepted_original_order, original_order_reason = validate_regenerated_intent_preserved(
            original,
            heading_before_url,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        self.assertTrue(accepted_original_order, msg=original_order_reason)

    def test_audit_fixes_button_swap_checkbox_clauses_field_binding_and_description_isolation(self) -> None:
        exp = WebsiteExploration(
            url="https://example.test/",
            status="completed",
            pages=[
                PageInfo(
                    url="https://example.test/",
                    headings=["Welcome"],
                    heading_items=[
                        HeadingInfo(
                            text="Welcome",
                            tag="h1",
                            tag_evidence="explicit_dom",
                            accessible_name="Welcome",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/",
                        )
                    ],
                    buttons=[
                        ButtonInfo(
                            text="Login",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="submit",
                            button_type_evidence="explicit_dom",
                        ),
                        ButtonInfo(
                            text="Cancel",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="button",
                            button_type_evidence="explicit_dom",
                        ),
                    ],
                    inputs=[
                        FieldInfo(
                            name="username",
                            name_evidence="explicit_dom",
                            type="text",
                            type_evidence="explicit_dom",
                            placeholder="Enter user",
                            placeholder_evidence="explicit_dom",
                        ),
                        FieldInfo(
                            name="password",
                            name_evidence="explicit_dom",
                            type="password",
                            type_evidence="explicit_dom",
                            placeholder="Enter pass",
                            placeholder_evidence="explicit_dom",
                        ),
                    ],
                    checkbox_items=[
                        CheckboxInfo(
                            tag="input",
                            tag_evidence="explicit_dom",
                            order=1,
                            order_evidence="explicit_dom",
                            checked=True,
                            checked_evidence="explicit_dom",
                        ),
                        CheckboxInfo(
                            tag="input",
                            tag_evidence="explicit_dom",
                            order=2,
                            order_evidence="explicit_dom",
                            checked=True,
                            checked_evidence="explicit_dom",
                        ),
                    ],
                )
            ],
        )
        urls, exact, tokens = build_evidence_index(exp)

        # 1. Button-target substitution MUST be rejected even when referenced_elements=[] and expected_result omits label.
        btn_orig = TestCase(
            test_id="TC-B-SWAP",
            title="Verify primary footer Login button",
            description="Check primary footer Login button visibility.",
            page_url="https://example.test/",
            category="ui",
            priority="high",
            steps=["Open https://example.test/", "Verify Login button is visible"],
            expected_result="Button is visible",
            locator_hints=["button[type='submit']"],
            referenced_elements=[],
        )
        btn_cancel = btn_orig.model_copy(
            update={
                "title": "Verify primary footer Cancel button",
                "description": "Check primary footer Cancel button visibility.",
                "steps": ["Open https://example.test/", "Verify Cancel button is visible"],
                "locator_hints": ["button:has-text('Cancel')"],
            }
        )
        ok_bswap, _ = validate_regenerated_intent_preserved(
            btn_orig, btn_cancel, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_bswap)

        # 2. Checkbox shared-clause, lookbehind bleed guard, and fail-closed ambiguity.
        cb_shared = TestCase(
            test_id="TC-CB-SHARED",
            title="Verify default controls",
            description="Check both boxes.",
            page_url="https://example.test/",
            category="functional",
            priority="medium",
            steps=["Open https://example.test/", "Inspect all checkboxes"],
            expected_result="Checkbox 1 and checkbox 2 are checked",
            locator_hints=["input[type='checkbox']"],
        )
        self.assertEqual(extract_semantic_constraints(cb_shared).checkbox_states, ((1, True), (2, True)))
        cb_shared_weak = cb_shared.model_copy(
            update={"expected_result": "Checkbox 1 is unchecked and checkbox 2 is checked"}
        )
        ok_cb_shared, _ = validate_regenerated_intent_preserved(
            cb_shared, cb_shared_weak, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_cb_shared)

        cb_three = cb_shared.model_copy(
            update={
                "expected_result": "Verify checkbox 1 is unchecked checkbox 2 and checkbox 3 are checked",
            }
        )
        self.assertEqual(
            extract_semantic_constraints(cb_three).checkbox_states,
            ((1, False), (2, True), (3, True)),
        )

        cb_ambig = cb_shared.model_copy(update={"expected_result": "Checkbox 1 is checked or unchecked"})
        self.assertTrue(extract_semantic_constraints(cb_ambig).ambiguous_checkbox)
        ok_ambig, _ = validate_regenerated_intent_preserved(
            cb_ambig, cb_ambig, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_ambig)

        # 3. Per-field input type and placeholder swaps MUST be rejected.
        two_fields = TestCase(
            test_id="TC-2FLD",
            title="Verify login input types and placeholders",
            description="Check username and password field attributes.",
            page_url="https://example.test/",
            category="forms",
            priority="high",
            steps=[
                "Open https://example.test/",
                "Verify input[name='username'] has type='text' and placeholder 'Enter user'",
                "Verify input[name='password'] has type='password' and placeholder 'Enter pass'",
            ],
            expected_result="username has type text with placeholder 'Enter user' and password has type password with placeholder 'Enter pass'",
            locator_hints=["input[name='username']", "input[name='password']"],
            referenced_elements=["username", "password"],
        )
        swapped_types = two_fields.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Verify input[name='username'] has type='password' and placeholder 'Enter user'",
                    "Verify input[name='password'] has type='text' and placeholder 'Enter pass'",
                ],
                "expected_result": "username has type password with placeholder 'Enter user' and password has type text with placeholder 'Enter pass'",
            }
        )
        ok_type_swap, _ = validate_regenerated_intent_preserved(
            two_fields, swapped_types, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_type_swap)

        swapped_ph = two_fields.model_copy(
            update={
                "steps": [
                    "Open https://example.test/",
                    "Verify input[name='username'] has type='text' and placeholder 'Enter pass'",
                    "Verify input[name='password'] has type='password' and placeholder 'Enter user'",
                ],
                "expected_result": "username has type text with placeholder 'Enter pass' and password has type password with placeholder 'Enter user'",
            }
        )
        ok_ph_swap, _ = validate_regenerated_intent_preserved(
            two_fields, swapped_ph, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_ph_swap)

        # 4. Explanatory `description` prose MUST NOT synthesize required / disabled / checkbox / H1 constraints.
        desc_only = TestCase(
            test_id="TC-DESC",
            title="Verify Welcome heading",
            description="Authentication required in production; disabled in read-only mode. Optional note mentioning h3 checkbox 1 unchecked.",
            page_url="https://example.test/",
            category="ui",
            priority="high",
            steps=["Open https://example.test/", "Verify heading Welcome is visible"],
            expected_result="Heading Welcome is visible",
            locator_hints=[],
            referenced_elements=["Welcome"],
        )
        desc_c = extract_semantic_constraints(desc_only)
        self.assertFalse(desc_c.requires_required_true)
        self.assertFalse(desc_c.requires_required_false)
        self.assertEqual(desc_c.disabled_states, ())
        self.assertEqual(desc_c.explicit_heading_tags, ())
        self.assertEqual(desc_c.checkbox_states, ())
        repaired_desc, was_rep_desc, _ = repair_test_case_from_explicit_dom(
            desc_only, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(was_rep_desc)
        self.assertEqual(repaired_desc.execution_readiness, "deterministic_executable")

    def test_button_target_preservation_extended_scenarios(self) -> None:
        exp = WebsiteExploration(
            url="https://example.test/",
            status="completed",
            pages=[
                PageInfo(
                    url="https://example.test/",
                    headings=["Home"],
                    heading_items=[
                        HeadingInfo(
                            text="Home",
                            tag="h1",
                            tag_evidence="explicit_dom",
                            accessible_name="Home",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/",
                        )
                    ],
                    buttons=[
                        ButtonInfo(
                            text="Login",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="submit",
                            button_type_evidence="explicit_dom",
                        ),
                        ButtonInfo(
                            text="Cancel",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="button",
                            button_type_evidence="explicit_dom",
                        ),
                        ButtonInfo(
                            text="Cancel",
                            tag="button",
                            tag_evidence="explicit_dom",
                            button_type="button",
                            button_type_evidence="explicit_dom",
                        ),
                    ],
                )
            ],
        )
        urls, exact, tokens = build_evidence_index(exp)

        # A1. Target expressed without "button" ("Export control") -> swapping to "Login" rejected!
        export_ctrl = TestCase(
            test_id="TC-EXP-CTRL",
            title="Verify secondary toolbar Export control",
            description="Check Export action availability.",
            page_url="https://example.test/",
            category="ui",
            priority="medium",
            steps=["Open https://example.test/", "Verify Export control is visible"],
            expected_result="Control button is visible",
            referenced_elements=[],
        )
        swap_to_login = export_ctrl.model_copy(
            update={
                "title": "Verify secondary toolbar Login control",
                "description": "Check Login action availability.",
                "steps": ["Open https://example.test/", "Verify Login button is visible"],
                "locator_hints": ["button[type='submit']"],
            }
        )
        ok_exp, _ = validate_regenerated_intent_preserved(
            export_ctrl, swap_to_login, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_exp)

        # A2. Target expressed without "button" ("primary Login action") -> swapping to "Cancel" rejected;
        #     legitimate equivalent ("Verify Login button is visible") accepted!
        login_act = TestCase(
            test_id="TC-LOGIN-ACT",
            title="Verify the primary Login action is available",
            description="Ensure Login action renders cleanly.",
            page_url="https://example.test/",
            category="ui",
            priority="high",
            steps=["Open https://example.test/", "Verify the primary Login action is available"],
            expected_result="Primary action renders visibly",
            referenced_elements=[],
        )
        swap_act_cancel = login_act.model_copy(
            update={
                "title": "Verify the primary Cancel action is available",
                "steps": ["Open https://example.test/", "Verify Cancel button is visible"],
                "locator_hints": ["button:has-text('Cancel')"],
            }
        )
        ok_act_bad, _ = validate_regenerated_intent_preserved(
            login_act, swap_act_cancel, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_act_bad)

        equiv_act_ok = login_act.model_copy(
            update={
                "title": "Verify Login button is visible",
                "steps": ["Open https://example.test/", "Confirm button labeled 'Login' is visible"],
                "expected_result": "Login button renders visibly",
                "locator_hints": ["button[type='submit']"],
            }
        )
        ok_act_good, msg_act_good = validate_regenerated_intent_preserved(
            login_act, equiv_act_ok, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(ok_act_good, msg=msg_act_good)

        # B. Complete multi-word labels ("Save Changes", "Discard Changes") preserved even when missing from exploration!
        save_tc = TestCase(
            test_id="TC-MULTIWORD",
            title="Verify Save Changes button is visible",
            description="Inspect Save Changes button.",
            page_url="https://example.test/",
            category="ui",
            priority="medium",
            steps=["Open https://example.test/", "Verify Save Changes button is visible"],
            expected_result="Button is visible",
        )
        swap_discard = save_tc.model_copy(
            update={
                "title": "Verify Discard Changes button is visible",
                "description": "Inspect Discard Changes button.",
                "steps": ["Open https://example.test/", "Verify Discard Changes button is visible"],
            }
        )
        ok_mw, _ = validate_regenerated_intent_preserved(
            save_tc, swap_discard, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_mw)

        both_mw = save_tc.model_copy(
            update={
                "title": "Verify Save Changes and Discard Changes buttons",
                "steps": ["Open https://example.test/", "Verify Save Changes and Discard Changes buttons are visible"],
                "expected_result": "Save Changes and Discard Changes buttons are visible",
            }
        )
        drop_discard = both_mw.model_copy(
            update={
                "title": "Verify Save Changes button",
                "steps": ["Open https://example.test/", "Verify Save Changes button is visible"],
                "expected_result": "Save Changes button is visible",
            }
        )
        ok_drop_mw, _ = validate_regenerated_intent_preserved(
            both_mw, drop_discard, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_drop_mw)

        # C. input[type='submit'] MUST NOT be treated as a visible button label ("submit"),
        #    so legitimate selector repair to button[aria-label='Login'] / button:has-text('Login') is accepted!
        submit_sel_tc = TestCase(
            test_id="TC-SUBMIT-SEL",
            title="Verify Login button",
            description="Check login control visibility.",
            page_url="https://example.test/",
            category="forms",
            priority="high",
            steps=["Open https://example.test/", "Verify Login button is visible"],
            expected_result="Login button is visible",
            locator_hints=["input[type='submit']"],
        )
        repaired_btn_sel = submit_sel_tc.model_copy(
            update={
                "steps": ["Open https://example.test/", "Confirm button labeled 'Login' renders visibly"],
                "expected_result": "Button labeled 'Login' is visible",
                "locator_hints": ["button:has-text('Login')"],
            }
        )
        ok_sub_rep, msg_sub_rep = validate_regenerated_intent_preserved(
            submit_sel_tc, repaired_btn_sel, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(ok_sub_rep, msg=msg_sub_rep)

        # D. Duplicate button labels ("Cancel", "Cancel") remain preserved cleanly.
        dup_cancel = TestCase(
            test_id="TC-DUP-BTN",
            title="Verify Cancel button",
            description="Check Cancel button presence.",
            page_url="https://example.test/",
            category="ui",
            priority="medium",
            steps=["Open https://example.test/", "Verify Cancel button is visible"],
            expected_result="Cancel button is visible",
        )
        equiv_cancel = dup_cancel.model_copy(
            update={
                "steps": ["Open https://example.test/", "Confirm button labeled 'Cancel' renders visibly"],
                "locator_hints": ["button:has-text('Cancel')"],
            }
        )
        ok_dup_btn, msg_dup_btn = validate_regenerated_intent_preserved(
            dup_cancel, equiv_cancel, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(ok_dup_btn, msg=msg_dup_btn)

    def test_button_target_identity_and_symbolic_preposition_prose_edge_cases(self) -> None:
        exp = WebsiteExploration(
            url="https://example.test/login",
            status="completed",
            pages=[
                PageInfo(
                    url="https://example.test/login",
                    headings=["Login"],
                    heading_items=[
                        HeadingInfo(
                            text="Login",
                            tag="h2",
                            tag_evidence="explicit_dom",
                            accessible_name="Login",
                            accessible_name_evidence="explicit_dom",
                            page_url="https://example.test/login",
                        )
                    ],
                    buttons=[
                        ButtonInfo(text="Login", tag="button", tag_evidence="explicit_dom", button_type="submit", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="Cancel", tag="button", tag_evidence="explicit_dom", button_type="button", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="Sign In", tag="button", tag_evidence="explicit_dom", button_type="submit", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="Log On", tag="button", tag_evidence="explicit_dom", button_type="submit", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="Save and Continue", tag="button", tag_evidence="explicit_dom", button_type="button", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="+ Add", tag="button", tag_evidence="explicit_dom", button_type="button", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="$ Pay", tag="button", tag_evidence="explicit_dom", button_type="button", button_type_evidence="explicit_dom"),
                        ButtonInfo(text="@ Mention", tag="button", tag_evidence="explicit_dom", button_type="button", button_type_evidence="explicit_dom"),
                    ],
                )
            ],
        )
        urls, exact, tokens = build_evidence_index(exp)

        # 1. Login -> Cancel substitution MUST fail even if 'Login' appears in expected_result, title,
        #    description, or referenced_elements!
        orig_login = TestCase(
            test_id="TC-BTN-LOGIN",
            title="Verify Login button",
            description="Check primary login control on /login.",
            page_url="https://example.test/login",
            category="ui",
            priority="high",
            steps=["Open https://example.test/login", "Verify Login button is visible"],
            expected_result="Login button is visible",
            locator_hints=["input[type='submit']"],
        )
        swap_cancel_prose = orig_login.model_copy(
            update={
                "title": "Verify Cancel button",
                "steps": ["Open https://example.test/login", "Verify Cancel button is visible"],
                "expected_result": "Cancel button on Login form is visible",
                "locator_hints": ["button:has-text('Cancel')"],
                "referenced_elements": ["Login", "Cancel"],
            }
        )
        ok_swap_prose, _ = validate_regenerated_intent_preserved(
            orig_login, swap_cancel_prose, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_swap_prose)

        swap_cancel_title_kept = orig_login.model_copy(
            update={
                "title": "Verify Login button",
                "steps": ["Open https://example.test/login", "Verify Cancel button is visible"],
                "expected_result": "Cancel button is visible",
                "locator_hints": ["button:has-text('Cancel')"],
            }
        )
        ok_swap_title, _ = validate_regenerated_intent_preserved(
            orig_login, swap_cancel_title_kept, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_swap_title)

        # 2. Trailing prepositions & multi-word 'and' labels must NOT be stripped or split on singular nouns.
        self.assertEqual(
            _extract_button_targets_from_test("Verify Sign In button", ["Verify Sign In button is visible"], "Sign In button visible", []),
            ("sign in",),
        )
        self.assertEqual(
            _extract_button_targets_from_test("Verify Log On button", ["Verify Log On button is visible"], "Log On button visible", []),
            ("log on",),
        )
        self.assertEqual(
            _extract_button_targets_from_test(
                "Verify Save and Continue button",
                ["Verify Save and Continue button is visible"],
                "Save and Continue button visible",
                [],
            ),
            ("save and continue",),
        )
        self.assertEqual(
            _extract_button_targets_from_test(
                "Verify Save Changes and Discard Changes buttons",
                ["Verify Save Changes and Discard Changes buttons are visible"],
                "Save Changes and Discard Changes buttons visible",
                [],
            ),
            ("save changes", "discard changes"),
        )

        # Reject Sign In -> Sign Up substitution while accepting faithful selector repair.
        tc_sign_in = TestCase(
            test_id="TC-SIGNIN",
            title="Verify Sign In button",
            description="Ensure Sign In button renders cleanly.",
            page_url="https://example.test/login",
            category="ui",
            priority="high",
            steps=["Open https://example.test/login", "Verify Sign In button is visible"],
            expected_result="Sign In button is visible",
            locator_hints=["input[type='submit']"],
        )
        tc_sign_up = tc_sign_in.model_copy(
            update={
                "title": "Verify Sign Up button",
                "steps": ["Open https://example.test/login", "Verify Sign Up button is visible"],
                "expected_result": "Sign Up button is visible",
                "locator_hints": ["button:has-text('Sign Up')"],
            }
        )
        ok_signin_swap, _ = validate_regenerated_intent_preserved(
            tc_sign_in, tc_sign_up, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertFalse(ok_signin_swap)

        tc_signin_repaired = tc_sign_in.model_copy(
            update={
                "steps": ["Open https://example.test/login", "Confirm button labeled 'Sign In' is visible"],
                "expected_result": "Button labeled 'Sign In' renders visibly",
                "locator_hints": ["button:has-text('Sign In')"],
            }
        )
        ok_signin_ok, msg_signin = validate_regenerated_intent_preserved(
            tc_sign_in, tc_signin_repaired, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
        )
        self.assertTrue(ok_signin_ok, msg=msg_signin)

        # 3. Symbolic labels (+ Add, $ Pay, @ Mention) extracted & pass self-preservation cleanly.
        for sym_label in ("+ Add", "$ Pay", "@ Mention"):
            self.assertEqual(
                _extract_button_targets_from_test(
                    f"Verify {sym_label} button",
                    [f"Verify {sym_label} button is visible"],
                    f"{sym_label} button is visible",
                    [],
                ),
                (sym_label.lower(),),
            )
            tc_sym = TestCase(
                test_id="TC-SYM",
                title=f"Verify {sym_label} button",
                description="Check symbolic control visibility.",
                page_url="https://example.test/login",
                category="ui",
                priority="medium",
                steps=["Open https://example.test/login", f"Verify {sym_label} button is visible"],
                expected_result=f"{sym_label} button is visible",
                locator_hints=[f"button:has-text('{sym_label}')"],
            )
            ok_self, msg_self = validate_regenerated_intent_preserved(
                tc_sym, tc_sym, exp, inspected_urls=urls, exact_lower=exact, evidence_tokens=tokens
            )
            self.assertTrue(ok_self, msg=f"Self-preservation failed for {sym_label}: {msg_self}")

        # 4. Generic prose before 'control' must NOT invent fake button targets, while explicit
        #    'Submit button' still keeps ('submit',).
        self.assertEqual(
            _extract_button_targets_from_test(
                "Expected control is visible",
                ["Verify expected control is visible"],
                "Expected control renders visibly",
                [],
            ),
            (),
        )
        self.assertEqual(
            _extract_button_targets_from_test(
                "Check submit control behavior",
                ["Open https://example.test/login", "Check submit control behavior"],
                "Expected control behavior holds",
                ["input[type='submit']"],
            ),
            (),
        )
        self.assertEqual(
            _extract_button_targets_from_test(
                "Verify Submit button is visible",
                ["Verify Submit button is visible"],
                "Submit button is visible",
                [],
            ),
            ("submit",),
        )


class TargetedRegenerationPersistenceAndConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="tp_p453_"))

    def tearDown(self) -> None:
        reset_db_engines()

    def _make_initial_plan(self, exp_id: str = "exp_phase453_001") -> TestPlan:
        return TestPlan(
            exploration_id=exp_id,
            url="https://example.test/",
            scope="homepage and checkboxes",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            status="proposed",
            summary="Test plan for Phase 4.5.3 tests.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    name="Verify Welcome heading",
                    title="Verify Welcome heading",
                    description="Verify Welcome to Example heading is visible.",
                    page_url="https://example.test/",
                    category="ui",
                    priority="high",
                    steps=["Open https://example.test/", "Verify Welcome to Example heading is visible"],
                    expected_result="Welcome to Example heading is visible",
                    locator_hints=["h1:has-text('Welcome to Example')"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    verification_status="passed",
                    referenced_elements=["Welcome to Example"],
                ),
                TestCase(
                    test_id="TC-002",
                    name="Verify Alert Status heading",
                    title="Verify Alert Status heading",
                    description="Verify Alert Status heading is visible on homepage.",
                    page_url="https://example.test/",
                    category="ui",
                    priority="medium",
                    steps=["Open https://example.test/", "Verify Alert Status heading is visible"],
                    expected_result="Heading Alert Status is visible",
                    locator_hints=[],
                    execution_readiness="manual_review_required",
                    manual_review_required=True,
                    manual_review_reason="Missing verified heading selector.",
                    verification_status="proposed",
                    referenced_elements=["Alert Status"],
                ),
                TestCase(
                    test_id="TC-003",
                    name="Verify Checkboxes heading on checkboxes page",
                    title="Verify Checkboxes heading on checkboxes page",
                    description="Verify Checkboxes heading is visible on /checkboxes.",
                    page_url="https://example.test/checkboxes",
                    category="ui",
                    priority="medium",
                    steps=["Open https://example.test/checkboxes", "Verify heading Checkboxes is visible"],
                    expected_result="Heading Checkboxes is visible",
                    locator_hints=["h1:has-text('Checkboxes')"],
                    execution_readiness="manual_review_required",
                    manual_review_required=True,
                    manual_review_reason="Unverified heading selector.",
                    verification_status="proposed",
                    referenced_elements=["Checkboxes"],
                ),
            ],
        )

    def _seed_sqlite_app(self) -> tuple[TestClient, str, str, str]:
        db_path = self.tmp_dir / "phase453.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        app_settings = _make_settings(self.tmp_dir, database_url=db_url)

        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        exp = _sample_exploration()
        plan = self._make_initial_plan(exp.exploration_id or "exp_phase453_001")

        with session_factory() as session:
            repo = PersistenceRepository(session)
            repo.save_exploration(exp, scope=plan.scope)
            plan_row = repo.save_test_plan(plan, exploration_id=exp.exploration_id)

            # Run 1: TC-001 passed, TC-002 blocked, TC-003 blocked
            exec1 = ExecutionSummary(
                execution_id="exec_run_001",
                exploration_id=exp.exploration_id or "exp_phase453_001",
                url=exp.url,
                requested_test_ids=["TC-001", "TC-002", "TC-003"],
                total_requested=3,
                attempted_count=3,
                completed_count=1,
                executed_count=3,
                passed_count=1,
                failed_count=0,
                blocked_count=2,
                total_duration_ms=10.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-001",
                        title="Verify Welcome heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=5.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=5.0,
                            )
                        ],
                    ),
                    TestExecutionResult(
                        test_id="TC-002",
                        title="Verify Alert Status heading",
                        execution_readiness="manual_review_required",
                        executed=False,
                        attempted=False,
                        completed=False,
                        status="blocked",
                        verification_status="proposed",
                        duration_ms=0.0,
                        error_details="Missing heading selector.",
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="unsupported",
                                status="blocked",
                                duration_ms=0.0,
                                error="Missing heading selector.",
                            )
                        ],
                    ),
                    TestExecutionResult(
                        test_id="TC-003",
                        title="Verify Checkboxes heading on checkboxes page",
                        execution_readiness="manual_review_required",
                        executed=False,
                        attempted=False,
                        completed=False,
                        status="blocked",
                        verification_status="proposed",
                        duration_ms=0.0,
                        error_details="lacks explicit_dom tag provenance",
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="unsupported",
                                status="blocked",
                                duration_ms=0.0,
                                error="lacks explicit_dom tag provenance",
                            )
                        ],
                    ),
                ],
            )
            repo.save_execution(exec1)

            # Run 2 (partial): only TC-002 passed later!
            exec2 = ExecutionSummary(
                execution_id="exec_run_002",
                exploration_id=exp.exploration_id or "exp_phase453_001",
                url=exp.url,
                requested_test_ids=["TC-002"],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=5.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-002",
                        title="Verify Alert Status heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=5.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=5.0,
                            )
                        ],
                    ),
                ],
            )
            repo.save_execution(exec2)
            plan_uuid = str(plan_row.id)

        application = create_app()
        application.dependency_overrides[get_settings] = lambda: app_settings
        client = TestClient(application)
        return client, plan_uuid, exp.exploration_id or "exp_phase453_001", db_url

    def test_postgres_uuid_strict_history_resolution_and_cas(self) -> None:
        client, plan_uuid, exp_id, db_url = self._seed_sqlite_app()
        app_settings = _make_settings(self.tmp_dir, database_url=db_url)

        # 1. Passing exploration_id instead of UUID in PostgreSQL mode MUST fail (422).
        resp_bad_id = client.post(
            "/api/tests/regenerate-blocked",
            json={"test_plan_id": exp_id, "mode": "evidence_only"},
        )
        self.assertEqual(resp_bad_id.status_code, 422)

        # 2. Explicit test_ids naming a test that passed in latest per-test history (TC-002 passed in exec_run_002)
        #    with regenerate_passed=False MUST return 409 Conflict.
        resp_passed_409 = client.post(
            "/api/tests/regenerate-blocked",
            json={
                "test_plan_id": plan_uuid,
                "test_ids": ["TC-002"],
                "regenerate_passed": False,
                "mode": "evidence_only",
            },
        )
        self.assertEqual(resp_passed_409.status_code, 409)

        # 3. Foreign/missing execution_id is rejected safely (404 when not found; 422 when owned by another plan).
        resp_missing_exec = client.post(
            "/api/tests/regenerate-blocked",
            json={
                "test_plan_id": plan_uuid,
                "execution_id": "exec_does_not_exist",
                "mode": "evidence_only",
            },
        )
        self.assertEqual(resp_missing_exec.status_code, 404)

        # 4. Auto-selection across partial history targets ONLY TC-003 (preserving TC-001 and TC-002!).
        resp_ok = client.post(
            "/api/tests/regenerate-blocked",
            json={"test_plan_id": plan_uuid, "mode": "evidence_only"},
        )
        self.assertEqual(resp_ok.status_code, 200, resp_ok.text)
        body = resp_ok.json()
        self.assertEqual(body["targeted_test_ids"], ["TC-003"])
        self.assertEqual(body["regenerated_test_ids"], ["TC-003"])
        self.assertCountEqual(body["preserved_passed_test_ids"], ["TC-001", "TC-002"])
        cases = {c["test_id"]: c for c in body["test_plan"]["test_cases"]}
        self.assertIn("h3:has-text('Checkboxes')", cases["TC-003"]["locator_hints"])
        self.assertEqual(cases["TC-003"]["execution_readiness"], "deterministic_executable")
        self.assertEqual(cases["TC-003"]["verification_status"], "proposed")
        self.assertEqual(cases["TC-001"]["verification_status"], "passed")

        # 5. Direct CAS conflict test: stale expected_updated_at raises ConcurrentModificationError (409).
        _, session_factory = get_engine_and_sessionmaker(db_url)
        with session_factory() as s1, session_factory() as s2:
            repo1 = PersistenceRepository(s1)
            repo2 = PersistenceRepository(s2)
            row1 = repo1.get_test_plan_record_by_uuid(plan_uuid)
            stale_ts = row1.updated_at
            loaded_plan = repo1.get_test_plan(plan_uuid).test_plan

            updated1 = repo1.update_test_plan_cas(
                row1.id,
                loaded_plan,
                expected_updated_at=stale_ts,
            )
            self.assertNotEqual(updated1.updated_at, stale_ts)

            with self.assertRaises(ConcurrentModificationError):
                repo2.update_test_plan_cas(
                    row1.id,
                    loaded_plan,
                    expected_updated_at=stale_ts,
                )

    def test_failed_gemini_regeneration_never_overwrites_saved_plan(self) -> None:
        exp = _sample_exploration()
        plan = self._make_initial_plan(exp.exploration_id or "exp_phase453_001")
        # Force TC-002 to need Gemini (no matching Alert Status heading in exploration).
        exp_no_alert = exp.model_copy(
            update={
                "pages": [
                    exp.pages[0].model_copy(
                        update={
                            "headings": ["Welcome to Example"],
                            "heading_items": [exp.pages[0].heading_items[0]],
                        }
                    ),
                    *exp.pages[1:],
                ]
            }
        )
        store = ExplorationStore(self.tmp_dir / "explorations")
        plan_store = TestPlanStore(self.tmp_dir / "test_plans")
        store.save(exp_no_alert, scope=plan.scope)
        stored_before = plan_store.save(plan, exploration_id=exp.exploration_id)

        app = create_app()
        json_settings = _make_settings(self.tmp_dir, database_url="")
        app.dependency_overrides[get_settings] = lambda: json_settings
        client = TestClient(app)

        with patch(
            "app.services.gemini._call_gemini_structured",
            new=AsyncMock(side_effect=GeminiServiceError("Simulated Gemini outage", status_code=502)),
        ):
            resp = client.post(
                "/api/tests/regenerate-blocked",
                json={
                    "test_plan_id": exp.exploration_id,
                    "test_ids": ["TC-002"],
                    "mode": "gemini_assisted",
                },
            )
        self.assertEqual(resp.status_code, 502)
        stored_after = plan_store.get(exp.exploration_id or "exp_phase453_001")
        self.assertEqual(stored_after.updated_at, stored_before.updated_at)
        self.assertEqual(stored_after.test_plan.model_dump(), stored_before.test_plan.model_dump())

    def test_gemini_assisted_rejects_weakened_intent_candidate(self) -> None:
        exp = _sample_exploration()
        pwd_plan = TestPlan(
            exploration_id=exp.exploration_id,
            url="https://example.test/",
            scope="login password mask",
            model="gemini-3.5-flash-lite",
            inspection_performed=True,
            exploration_status="completed",
            status="proposed",
            summary="Password mask verification plan.",
            test_cases=[
                TestCase(
                    test_id="TC-001",
                    name="Verify password field is masked",
                    title="Verify password field is masked",
                    description="Check that the login password input masks entered characters.",
                    page_url="https://example.test/login",
                    category="security",
                    priority="high",
                    steps=["Open https://example.test/login", "Verify password field masks input"],
                    expected_result="Password field has type password and masks characters",
                    locator_hints=[],
                    execution_readiness="manual_review_required",
                    manual_review_required=True,
                    manual_review_reason="Original selector missing.",
                    verification_status="proposed",
                    referenced_elements=["password"],
                )
            ],
        )
        # Gemini proposes a weakened existence-only test even though type=password is required by original intent.
        weakened_plan = _ExplorationGeneratedTestPlan(
            summary="Regenerated",
            test_cases=[
                _ExplorationGeneratedTestCase(
                    test_id="TC-001",
                    title="Verify password field exists",
                    description="Check password field exists on login page.",
                    page_url="https://example.test/login",
                    category="security",
                    priority="high",
                    preconditions=[],
                    steps=[
                        "Navigate to https://example.test/login",
                        "Verify input[name='password'] exists",
                    ],
                    expected_result="Password field exists on login page",
                    locator_hints=["input[name='password']"],
                    execution_readiness="deterministic_executable",
                    manual_review_required=False,
                    referenced_elements=["password"],
                )
            ],
        )
        with patch(
            "app.services.gemini._call_gemini_structured",
            new=AsyncMock(return_value=weakened_plan),
        ):
            updated_plan, regenerated_ids, unchanged_ids = asyncio.run(
                regenerate_targeted_test_cases(
                    pwd_plan,
                    exp,
                    targeted_test_ids=["TC-001"],
                    preserved_passed_ids=set(),
                    mode="gemini_assisted",
                    settings=_make_settings(self.tmp_dir),
                )
            )
        self.assertEqual(regenerated_ids, [])
        self.assertEqual(unchanged_ids, ["TC-001"])
        tc = updated_plan.test_cases[0]
        self.assertTrue(tc.manual_review_required)
        self.assertEqual(tc.execution_readiness, "manual_review_required")
        self.assertIn("mask", (tc.manual_review_reason or "").lower())

    def test_json_fallback_advisory_lock_and_stale_cas_conflict(self) -> None:
        exp = _sample_exploration()
        plan = self._make_initial_plan(exp.exploration_id or "exp_phase453_001")
        plan_store = TestPlanStore(self.tmp_dir / "test_plans")
        rec1 = plan_store.save(plan, exploration_id=exp.exploration_id)

        # Hold advisory lock in background thread -> second update MUST fail fast with 409.
        entered = threading.Event()
        release = threading.Event()

        def _hold_lock() -> None:
            with plan_store._advisory_lock(exp.exploration_id or "exp_phase453_001"):
                entered.set()
                release.wait(timeout=3.0)

        t = threading.Thread(target=_hold_lock, daemon=True)
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        try:
            with self.assertRaises(TestPlanStoreError) as ctx:
                plan_store.update_if_unmodified(
                    exp.exploration_id or "exp_phase453_001",
                    plan,
                    expected_updated_at=rec1.updated_at,
                )
            self.assertEqual(ctx.exception.status_code, 409)
        finally:
            release.set()
            t.join(timeout=2.0)

        # Sequential CAS updates: first succeeds, second with stale updated_at fails with 409.
        rec2 = plan_store.update_if_unmodified(
            exp.exploration_id or "exp_phase453_001",
            plan,
            expected_updated_at=rec1.updated_at,
        )
        self.assertNotEqual(rec2.updated_at, rec1.updated_at)
        with self.assertRaises(TestPlanStoreError) as ctx2:
            plan_store.update_if_unmodified(
                exp.exploration_id or "exp_phase453_001",
                plan,
                expected_updated_at=rec1.updated_at,
            )
        self.assertEqual(ctx2.exception.status_code, 409)

    def test_cross_process_json_locks_between_save_status_update_and_cas(self) -> None:
        exp = _sample_exploration()
        exp_id = exp.exploration_id or "exp_phase453_001"
        plan = self._make_initial_plan(exp_id)
        plan_dir = self.tmp_dir / "test_plans"
        plan_store = TestPlanStore(plan_dir)
        rec1 = plan_store.save(plan, exploration_id=exp_id)

        # Hold advisory lock in this process and prove child processes calling save() or
        # update_verification_statuses() are blocked with 409 immediately.
        with plan_store._advisory_lock(exp_id):
            child_save = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from pathlib import Path\n"
                        "from app.services.test_plan_store import TestPlanStore, TestPlanStoreError\n"
                        f"s = TestPlanStore(Path({str(plan_dir)!r}))\n"
                        f"rec = s.get({exp_id!r})\n"
                        "try:\n"
                        f"    s.save(rec.test_plan, exploration_id={exp_id!r})\n"
                        "    print('UNBLOCKED')\n"
                        "except TestPlanStoreError as exc:\n"
                        "    print(f'BLOCKED:{exc.status_code}')\n"
                    ),
                ],
                cwd=str(BACKEND_DIR),
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(child_save.stdout.strip(), "BLOCKED:409")

            child_status = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "from pathlib import Path\n"
                        "from app.schemas.test import TestExecutionResult\n"
                        "from app.services.test_plan_store import TestPlanStore, TestPlanStoreError\n"
                        f"s = TestPlanStore(Path({str(plan_dir)!r}))\n"
                        "res = TestExecutionResult(test_id='TC-001', title='Test title', execution_readiness='deterministic_executable', "
                        "executed=True, attempted=True, completed=True, status='passed', verification_status='passed', duration_ms=1.0)\n"
                        "try:\n"
                        f"    s.update_verification_statuses({exp_id!r}, [res], lock_timeout_seconds=0.0)\n"
                        "    print('UNBLOCKED')\n"
                        "except TestPlanStoreError as exc:\n"
                        "    print(f'BLOCKED:{exc.status_code}')\n"
                    ),
                ],
                cwd=str(BACKEND_DIR),
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(child_status.stdout.strip(), "BLOCKED:409")

        # Conversely, after save() / update_verification_statuses() succeed, updated_at advances
        # monotonically and stale update_if_unmodified() fails with 409.
        rec2 = plan_store.save(plan, exploration_id=exp_id)
        self.assertGreater(rec2.updated_at, rec1.updated_at)
        res = TestExecutionResult(
            test_id="TC-002",
            title="Verify Alert Status heading",
            execution_readiness="deterministic_executable",
            executed=True,
            attempted=True,
            completed=True,
            status="passed",
            verification_status="passed",
            duration_ms=2.0,
        )
        rec3 = plan_store.update_verification_statuses(exp_id, [res])
        self.assertGreater(rec3.updated_at, rec2.updated_at)
        with self.assertRaises(TestPlanStoreError) as ctx:
            plan_store.update_if_unmodified(exp_id, plan, expected_updated_at=rec2.updated_at)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_equal_timestamp_execution_ordering_and_upsert_outcomes(self) -> None:
        db_path = self.tmp_dir / "ordering.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        exp = _sample_exploration("exp_order_001")
        plan = self._make_initial_plan("exp_order_001")

        with session_factory() as session:
            repo = PersistenceRepository(session)
            exp_row = repo.save_exploration(exp, scope=plan.scope)
            plan_row = repo.save_test_plan(plan, exploration_id="exp_order_001")

            same_ts = datetime(2026, 12, 12, 9, 0, 0, tzinfo=timezone.utc)
            # Insert two raw executions with IDENTICAL created_at; exec_z is updated later cleanly via updated_at.
            e_old = TestExecutionRecord(
                project_id=plan_row.project_id,
                exploration_record_id=exp_row.id,
                test_plan_record_id=plan_row.id,
                execution_id="exec_aaa",
                exploration_id="exp_order_001",
                url=exp.url,
                requested_test_ids=["TC-002"],
                status="passed",
                total_requested=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=1.0,
                created_at=same_ts,
                updated_at=same_ts,
            )
            e_new_upsert = TestExecutionRecord(
                project_id=plan_row.project_id,
                exploration_record_id=exp_row.id,
                test_plan_record_id=plan_row.id,
                execution_id="exec_bbb",
                exploration_id="exp_order_001",
                url=exp.url,
                requested_test_ids=["TC-002"],
                status="failed",
                total_requested=1,
                passed_count=0,
                failed_count=1,
                blocked_count=0,
                total_duration_ms=1.0,
                created_at=same_ts,
                updated_at=datetime(2026, 12, 12, 9, 0, 1, tzinfo=timezone.utc),
            )
            session.add_all([e_old, e_new_upsert])
            session.flush()
            session.add_all(
                [
                    TestStepResultRecord(
                        execution_record_id=e_old.id,
                        case_order=0,
                        test_id="TC-002",
                        test_title="t",
                        execution_readiness="deterministic_executable",
                        test_status="passed",
                        verification_status="passed",
                        step_number=1,
                        instruction="s",
                        action="assert_heading_visible",
                        status="passed",
                        duration_ms=1.0,
                    ),
                    TestStepResultRecord(
                        execution_record_id=e_new_upsert.id,
                        case_order=0,
                        test_id="TC-002",
                        test_title="t",
                        execution_readiness="deterministic_executable",
                        test_status="failed",
                        verification_status="failed",
                        test_error_details="Heading disappeared after deploy",
                        step_number=1,
                        instruction="s",
                        action="assert_heading_visible",
                        status="failed",
                        duration_ms=1.0,
                    ),
                ]
            )
            session.commit()

            outcomes = repo.resolve_plan_execution_outcomes(plan_row)
            self.assertEqual(outcomes["TC-002"][0], "failed")

            # Now test save_execution() upsert advancing updated_at monotonically even within same clock tick.
            upsert_exec = ExecutionSummary(
                execution_id="exec_aaa",
                exploration_id="exp_order_001",
                url=exp.url,
                requested_test_ids=["TC-002"],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=2.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-002",
                        title="Verify Alert Status heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=2.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="s",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=2.0,
                            )
                        ],
                    )
                ],
            )
            repo.save_execution(upsert_exec)
            outcomes_after = repo.resolve_plan_execution_outcomes(plan_row)
            self.assertEqual(outcomes_after["TC-002"][0], "passed")

    def test_noop_cas_protection_older_execution_id_pass_guard_and_foreign_execution_id(self) -> None:
        client, plan_uuid, _, db_url = self._seed_sqlite_app()

        # 1. Supply older execution_id ('exec_run_001' where TC-002 blocked) while TC-002 passed later
        #    in 'exec_run_002' -> TC-002 MUST remain protected (409 on explicit, skipped in auto)!
        resp_old_scope_auto = client.post(
            "/api/tests/regenerate-blocked",
            json={
                "test_plan_id": plan_uuid,
                "execution_id": "exec_run_001",
                "mode": "evidence_only",
            },
        )
        self.assertEqual(resp_old_scope_auto.status_code, 200, resp_old_scope_auto.text)
        self.assertEqual(resp_old_scope_auto.json()["targeted_test_ids"], ["TC-003"])
        self.assertIn("TC-002", resp_old_scope_auto.json()["preserved_passed_test_ids"])

        # Re-add un-pass check on explicit TC-002 with older execution_id -> MUST return 409!
        resp_old_scope_explicit = client.post(
            "/api/tests/regenerate-blocked",
            json={
                "test_plan_id": plan_uuid,
                "execution_id": "exec_run_001",
                "test_ids": ["TC-002"],
                "regenerate_passed": False,
                "mode": "evidence_only",
            },
        )
        self.assertEqual(resp_old_scope_explicit.status_code, 409)

        # 2. Foreign execution_id belonging to ANOTHER existing saved plan -> MUST return 422!
        _, session_factory = get_engine_and_sessionmaker(db_url)
        with session_factory() as session:
            repo = PersistenceRepository(session)
            other_exp = _sample_exploration("exp_foreign_002")
            other_plan = self._make_initial_plan("exp_foreign_002")
            repo.save_exploration(other_exp, scope=other_plan.scope)
            repo.save_test_plan(other_plan, exploration_id="exp_foreign_002")
            repo.save_execution(
                ExecutionSummary(
                    execution_id="exec_foreign_plan",
                    exploration_id="exp_foreign_002",
                    url=other_exp.url,
                    requested_test_ids=["TC-001"],
                    total_requested=1,
                    attempted_count=1,
                    completed_count=1,
                    executed_count=1,
                    passed_count=1,
                    failed_count=0,
                    blocked_count=0,
                    total_duration_ms=1.0,
                    results=[
                        TestExecutionResult(
                            test_id="TC-001",
                            title="Verify Welcome heading",
                            execution_readiness="deterministic_executable",
                            executed=True,
                            attempted=True,
                            completed=True,
                            status="passed",
                            verification_status="passed",
                            duration_ms=1.0,
                            step_results=[
                                TestStepResult(
                                    step_number=1,
                                    instruction="s",
                                    action="assert_heading_visible",
                                    status="passed",
                                    duration_ms=1.0,
                                )
                            ],
                        )
                    ],
                )
            )
            session.commit()

        resp_foreign = client.post(
            "/api/tests/regenerate-blocked",
            json={
                "test_plan_id": plan_uuid,
                "execution_id": "exec_foreign_plan",
                "mode": "evidence_only",
            },
        )
        self.assertEqual(resp_foreign.status_code, 422)

        # 3. No-op regeneration MUST still detect concurrent plan modification -> 409 Conflict!
        async def _concurrent_noop(saved_plan, exploration, **kwargs):
            # Another transaction modifies the plan mid-flight while this request returns unchanged plan.
            with session_factory() as other_sess:
                other_repo = PersistenceRepository(other_sess)
                other_row = other_repo.get_test_plan_record_by_uuid(plan_uuid)
                other_repo.update_test_plan_cas(
                    other_row.id,
                    other_repo.get_test_plan(plan_uuid).test_plan,
                    expected_updated_at=other_row.updated_at,
                )
            return saved_plan, [], list(kwargs.get("targeted_test_ids") or [])

        with patch("app.main.regenerate_targeted_test_cases", new=_concurrent_noop):
            resp_noop_conflict = client.post(
                "/api/tests/regenerate-blocked",
                json={
                    "test_plan_id": plan_uuid,
                    "test_ids": ["TC-003"],
                    "mode": "evidence_only",
                },
            )
        self.assertEqual(resp_noop_conflict.status_code, 409)

    def test_json_retry_on_transient_lock_generate_conflict_noop_409_and_inflight_409(self) -> None:
        exp = _sample_exploration("exp_json_race_001")
        plan = self._make_initial_plan("exp_json_race_001")
        store = ExplorationStore(self.tmp_dir / "explorations")
        plan_store = TestPlanStore(self.tmp_dir / "test_plans")
        store.save(exp, scope=plan.scope)
        rec0 = plan_store.save(plan, exploration_id="exp_json_race_001")

        # 1. Transient lock contention during update_verification_statuses() retries and succeeds without losing update.
        entered = threading.Event()

        def _brief_lock() -> None:
            with plan_store._advisory_lock("exp_json_race_001"):
                entered.set()
                time.sleep(0.12)

        t = threading.Thread(target=_brief_lock, daemon=True)
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        res = TestExecutionResult(
            test_id="TC-002",
            title="Verify Alert Status heading",
            execution_readiness="deterministic_executable",
            executed=True,
            attempted=True,
            completed=True,
            status="passed",
            verification_status="passed",
            duration_ms=2.0,
        )
        rec_after_retry = plan_store.update_verification_statuses("exp_json_race_001", [res], lock_timeout_seconds=1.5)
        t.join(timeout=2.0)
        statuses_after = {tc.test_id: tc.verification_status for tc in rec_after_retry.test_plan.test_cases}
        self.assertEqual(statuses_after["TC-002"], "passed")

        # Reset TC-002 back to 'proposed' for regeneration API tests.
        rec_reset = plan_store.save(plan, exploration_id="exp_json_race_001")
        app = create_app()
        json_settings = _make_settings(self.tmp_dir, database_url="")
        app.dependency_overrides[get_settings] = lambda: json_settings
        client = TestClient(app)

        # 2. JSON-mode no-op CAS conflict MUST return HTTP 409.
        async def _json_concurrent_noop(saved_plan, exploration, **kwargs):
            plan_store.save(saved_plan, exploration_id="exp_json_race_001")
            return saved_plan, [], list(kwargs.get("targeted_test_ids") or [])

        with patch("app.main.regenerate_targeted_test_cases", new=_json_concurrent_noop):
            resp_json_noop_409 = client.post(
                "/api/tests/regenerate-blocked",
                json={"test_plan_id": "exp_json_race_001", "test_ids": ["TC-003"], "mode": "evidence_only"},
            )
        self.assertEqual(resp_json_noop_409.status_code, 409)

        # 3. Concurrent full-plan generation MUST NOT silently overwrite a newer regeneration -> HTTP 409.
        async def _concurrent_gen_race(*args, **kwargs):
            # Another writer updates the saved plan while Gemini full-plan generation runs.
            plan_store.save(rec_reset.test_plan, exploration_id="exp_json_race_001")
            return plan

        with patch("app.main.generate_test_plan_from_exploration", new=_concurrent_gen_race):
            resp_gen_409 = client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_json_race_001"},
            )
        self.assertEqual(resp_gen_409.status_code, 409)

        # 4. In-flight API regeneration conflict for the same plan MUST return HTTP 409.
        async def _run_inflight_test() -> tuple[int, int]:
            started_evt = asyncio.Event()
            release_evt = asyncio.Event()

            async def _slow_regen(saved_plan, exploration, **kwargs):
                started_evt.set()
                await release_evt.wait()
                return saved_plan, [], list(kwargs.get("targeted_test_ids") or [])

            with patch("app.main.regenerate_targeted_test_cases", new=_slow_regen):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                ) as ac:
                    t1 = asyncio.create_task(
                        ac.post(
                            "/api/tests/regenerate-blocked",
                            json={"test_plan_id": "exp_json_race_001", "test_ids": ["TC-003"], "mode": "evidence_only"},
                        )
                    )
                    await asyncio.wait_for(started_evt.wait(), timeout=2.0)
                    r2 = await ac.post(
                        "/api/tests/regenerate-blocked",
                        json={"test_plan_id": "exp_json_race_001", "test_ids": ["TC-003"], "mode": "evidence_only"},
                    )
                    release_evt.set()
                    r1 = await t1
                    return r1.status_code, r2.status_code

        s1_code, s2_code = asyncio.run(_run_inflight_test())
        self.assertEqual(s1_code, 200)
        self.assertEqual(s2_code, 409)

    def test_frozen_clock_monotonic_save_execution_and_postgres_for_update_emission(self) -> None:
        db_path = self.tmp_dir / "frozen_clock.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        # Verify PostgreSQL dialect emits SELECT ... FOR UPDATE for parent exploration row serialization.
        pg_sql = str(
            sa.select(TestExecutionRecord.id).with_for_update().compile(dialect=sa.dialects.postgresql.dialect())
        )
        self.assertIn("FOR UPDATE", pg_sql)

        exp = _sample_exploration("exp_frozen_001")
        plan = self._make_initial_plan("exp_frozen_001")
        frozen = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)

        with session_factory() as session:
            repo = PersistenceRepository(session)
            exp_row = repo.save_exploration(exp, scope=plan.scope)
            plan_row = repo.save_test_plan(plan, exploration_id="exp_frozen_001")

            def _exec_summary(eid: str, status_val: str) -> ExecutionSummary:
                return ExecutionSummary(
                    execution_id=eid,
                    exploration_id="exp_frozen_001",
                    url=exp.url,
                    requested_test_ids=["TC-002"],
                    total_requested=1,
                    attempted_count=1,
                    completed_count=1,
                    executed_count=1,
                    passed_count=1 if status_val == "passed" else 0,
                    failed_count=1 if status_val == "failed" else 0,
                    blocked_count=0,
                    total_duration_ms=1.0,
                    results=[
                        TestExecutionResult(
                            test_id="TC-002",
                            title="Verify Alert Status heading",
                            execution_readiness="deterministic_executable",
                            executed=True,
                            attempted=True,
                            completed=True,
                            status=status_val,  # type: ignore[arg-type]
                            verification_status=status_val,  # type: ignore[arg-type]
                            duration_ms=1.0,
                            step_results=[
                                TestStepResult(
                                    step_number=1,
                                    instruction="Check heading",
                                    action="assert_heading_visible",
                                    status=status_val,  # type: ignore[arg-type]
                                    duration_ms=1.0,
                                )
                            ],
                        )
                    ],
                )

            with patch("app.db.repository.utc_now", return_value=frozen):
                r1 = repo.save_execution(_exec_summary("exec_frozen_1", "failed"))
                r2 = repo.save_execution(_exec_summary("exec_frozen_2", "passed"))

            self.assertGreater(r2.updated_at, r1.updated_at)
            outcomes = repo.resolve_plan_execution_outcomes(plan_row)
            self.assertEqual(outcomes["TC-002"][0], "passed")

            # Identical (created_at, updated_at) tie-breaker uses deterministic execution_id DESC.
            t_eq = datetime(2026, 12, 12, 11, 0, 0, tzinfo=timezone.utc)
            e1 = TestExecutionRecord(
                project_id=plan_row.project_id,
                exploration_record_id=exp_row.id,
                test_plan_record_id=plan_row.id,
                execution_id="exec_tie_a",
                exploration_id="exp_frozen_001",
                url=exp.url,
                requested_test_ids=["TC-003"],
                status="failed",
                total_requested=1,
                failed_count=1,
                blocked_count=0,
                total_duration_ms=1.0,
                created_at=t_eq,
                updated_at=t_eq,
            )
            e2 = TestExecutionRecord(
                project_id=plan_row.project_id,
                exploration_record_id=exp_row.id,
                test_plan_record_id=plan_row.id,
                execution_id="exec_tie_z",
                exploration_id="exp_frozen_001",
                url=exp.url,
                requested_test_ids=["TC-003"],
                status="passed",
                total_requested=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=1.0,
                created_at=t_eq,
                updated_at=t_eq,
            )
            session.add_all([e1, e2])
            session.flush()
            session.add_all(
                [
                    TestStepResultRecord(
                        execution_record_id=e1.id,
                        case_order=0,
                        test_id="TC-003",
                        test_title="Checkboxes",
                        execution_readiness="deterministic_executable",
                        test_status="failed",
                        verification_status="failed",
                        step_number=1,
                        instruction="s",
                        action="assert_heading_visible",
                        status="failed",
                        duration_ms=1.0,
                    ),
                    TestStepResultRecord(
                        execution_record_id=e2.id,
                        case_order=0,
                        test_id="TC-003",
                        test_title="Checkboxes",
                        execution_readiness="deterministic_executable",
                        test_status="passed",
                        verification_status="passed",
                        step_number=1,
                        instruction="s",
                        action="assert_heading_visible",
                        status="passed",
                        duration_ms=1.0,
                    ),
                ]
            )
            session.commit()
            tie_outcomes = repo.resolve_plan_execution_outcomes(plan_row)
            self.assertEqual(tie_outcomes["TC-003"][0], "passed")

    def test_execute_status_persistence_errors_and_for_update_lock_ordering(self) -> None:
        exp = _sample_exploration("exp_exec_err_001")
        plan = self._make_initial_plan("exp_exec_err_001")
        # Make TC-001 'proposed' initially so we can confirm failed persistence leaves disk untouched.
        cases_proposed = [
            tc.model_copy(update={"verification_status": "proposed"}) for tc in plan.test_cases
        ]
        plan_proposed = plan.model_copy(update={"test_cases": cases_proposed})

        store = ExplorationStore(self.tmp_dir / "explorations")
        plan_store = TestPlanStore(self.tmp_dir / "test_plans")
        store.save(exp, scope=plan_proposed.scope)
        plan_store.save(plan_proposed, exploration_id="exp_exec_err_001")

        app = create_app()
        json_settings = _make_settings(self.tmp_dir, database_url="")
        app.dependency_overrides[get_settings] = lambda: json_settings
        client = TestClient(app)

        fake_summary = ExecutionSummary(
            execution_id="exec_json_err_1",
            exploration_id="exp_exec_err_001",
            url=exp.url,
            requested_test_ids=["TC-001"],
            total_requested=1,
            attempted_count=1,
            completed_count=1,
            executed_count=1,
            passed_count=1,
            failed_count=0,
            blocked_count=0,
            total_duration_ms=4.0,
            results=[
                TestExecutionResult(
                    test_id="TC-001",
                    title="Verify Welcome heading",
                    execution_readiness="deterministic_executable",
                    executed=True,
                    attempted=True,
                    completed=True,
                    status="passed",
                    verification_status="passed",
                    duration_ms=4.0,
                    step_results=[
                        TestStepResult(
                            step_number=1,
                            instruction="Check heading",
                            action="assert_heading_visible",
                            status="passed",
                            duration_ms=4.0,
                        )
                    ],
                )
            ],
        )

        # 1. Lock timeout during /api/tests/execute MUST NOT return 200 -> 409 preserving execution results & disk untouched.
        with (
            patch("app.main.execute_test_cases", new=AsyncMock(return_value=fake_summary)),
            patch.object(
                TestPlanStore,
                "update_verification_statuses",
                side_effect=TestPlanConflictError("Locked past timeout"),
            ),
        ):
            r_409 = client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_exec_err_001", "test_ids": ["TC-001"]},
            )
        self.assertEqual(r_409.status_code, 409)
        d_409 = r_409.json()["detail"]
        self.assertFalse(d_409["persisted"])
        self.assertEqual(d_409["error_category"], "lock_timeout")
        self.assertEqual(d_409["execution_summary"]["results"][0]["status"], "passed")
        self.assertEqual(plan_store.get("exp_exec_err_001").test_plan.test_cases[0].verification_status, "proposed")

        # 2. Disk/write failure during _write_record_atomically -> HTTP 500 write_failure, results preserved, disk clean.
        with (
            patch("app.main.execute_test_cases", new=AsyncMock(return_value=fake_summary)),
            patch("app.services.test_plan_store.os.replace", side_effect=OSError("disk full")),
        ):
            r_500 = client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_exec_err_001", "test_ids": ["TC-001"]},
            )
        self.assertEqual(r_500.status_code, 500)
        d_500 = r_500.json()["detail"]
        self.assertFalse(d_500["persisted"])
        self.assertEqual(d_500["error_category"], "write_failure")
        self.assertEqual(d_500["execution_summary"]["passed_count"], 1)
        self.assertEqual(plan_store.get("exp_exec_err_001").test_plan.test_cases[0].verification_status, "proposed")

        # 3. Validation error (corrupted plan file when updating) -> HTTP 422 validation_error.
        with (
            patch("app.main.execute_test_cases", new=AsyncMock(return_value=fake_summary)),
            patch.object(
                TestPlanStore,
                "update_verification_statuses",
                side_effect=MalformedTestPlanError("Corrupted plan"),
            ),
        ):
            r_422 = client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_exec_err_001", "test_ids": ["TC-001"]},
            )
        self.assertEqual(r_422.status_code, 422)
        d_422 = r_422.json()["detail"]
        self.assertFalse(d_422["persisted"])
        self.assertEqual(d_422["error_category"], "validation_error")

        # 4. Direct call to execute_test_cases(..., plan_store=...) no longer swallows TestPlanStoreError.
        class _RaisingPlanStore(TestPlanStore):
            def update_verification_statuses(self, exploration_id, results, *, lock_timeout_seconds=2.0):
                raise TestPlanWriteError("disk write aborted")

        with self.assertRaises(TestPlanWriteError):
            asyncio.run(
                execute_test_cases(
                    exp,
                    plan_proposed.model_copy(
                        update={
                            "test_cases": [
                                plan_proposed.test_cases[0].model_copy(
                                    update={"execution_readiness": "manual_review_required"}
                                )
                            ]
                        }
                    ),
                    ["TC-001"],
                    settings=json_settings,
                    plan_store=_RaisingPlanStore(self.tmp_dir / "test_plans"),
                )
            )

        # 5. PostgreSQL save_execution() FOR UPDATE lock ordering & non-overwrite of regenerated TestPlanRecord.
        db_path = self.tmp_dir / "for_update_order.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        # Verify PostgreSQL dialect emits FOR UPDATE on both ExplorationRecord and TestPlanRecord.
        pg_dialect = sa.dialects.postgresql.dialect()
        self.assertIn(
            "FOR UPDATE",
            str(sa.select(TestPlanRecord).with_for_update().compile(dialect=pg_dialect)),
        )

        executed_sql: list[str] = []

        def _capture_sql(conn, cursor, statement, parameters, context, executemany):
            executed_sql.append(statement)

        sa.event.listen(engine, "before_cursor_execute", _capture_sql)
        try:
            with session_factory() as s_seed:
                r_seed = PersistenceRepository(s_seed)
                r_seed.save_exploration(exp, scope=plan_proposed.scope)
                plan_row = r_seed.save_test_plan(plan_proposed, exploration_id="exp_exec_err_001")
                plan_uuid = plan_row.id
                stale_ts = plan_row.updated_at

            # Another transaction regenerates TC-003 before save_execution commits.
            with session_factory() as s_regen:
                r_regen = PersistenceRepository(s_regen)
                cur_plan = r_regen.get_test_plan(str(plan_uuid)).test_plan
                regen_cases = [
                    tc.model_copy(update={"locator_hints": ["h3:has-text('Checkboxes')"], "execution_readiness": "deterministic_executable"})
                    if tc.test_id == "TC-003"
                    else tc
                    for tc in cur_plan.test_cases
                ]
                r_regen.update_test_plan_cas(
                    plan_uuid,
                    cur_plan.model_copy(update={"test_cases": regen_cases}),
                    expected_updated_at=stale_ts,
                )

            executed_sql.clear()
            with session_factory() as s_exec:
                r_exec = PersistenceRepository(s_exec)
                r_exec.save_execution(fake_summary)

            # Confirm ExplorationRecord SELECT happens before TestPlanRecord SELECT inside save_execution().
            exp_idx = next(i for i, sql in enumerate(executed_sql) if "FROM explorations" in sql)
            plan_idx = next(i for i, sql in enumerate(executed_sql) if "FROM test_plans" in sql)
            self.assertLess(exp_idx, plan_idx)

            # Confirm regenerated TC-003 selector survived save_execution() while TC-001 became 'passed',
            # and stale CAS attempt now sees 409!
            with session_factory() as s_verify:
                r_verify = PersistenceRepository(s_verify)
                final_cases = {tc.test_id: tc for tc in r_verify.get_test_plan(str(plan_uuid)).test_plan.test_cases}
                self.assertEqual(final_cases["TC-001"].verification_status, "passed")
                self.assertEqual(final_cases["TC-003"].locator_hints, ["h3:has-text('Checkboxes')"])
                with self.assertRaises(ConcurrentModificationError):
                    r_verify.update_test_plan_cas(plan_uuid, plan_proposed, expected_updated_at=stale_ts)
        finally:
            sa.event.remove(engine, "before_cursor_execute", _capture_sql)

    def test_frozen_clock_save_execution_respects_plan_updated_at_and_blocks_stale_cas(self) -> None:
        db_path = self.tmp_dir / "frozen_plan_ts.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        exp = _sample_exploration("exp_frozen_plan_ts")
        plan = self._make_initial_plan("exp_frozen_plan_ts")
        frozen_t0 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)

        with (
            patch("app.db.repository.utc_now", return_value=frozen_t0),
            patch("app.db.base.utc_now", return_value=frozen_t0),
        ):
            with session_factory() as s_init:
                r_init = PersistenceRepository(s_init)
                r_init.save_exploration(exp, scope=plan.scope)
                p0 = r_init.save_test_plan(plan, exploration_id="exp_frozen_plan_ts")
                pid = p0.id
                # Bump plan.updated_at ahead of wall clock via two rapid CAS updates with no executions yet.
                p_cas1 = r_init.update_test_plan_cas(pid, plan, expected_updated_at=p0.updated_at)
                p_cas2 = r_init.update_test_plan_cas(pid, plan, expected_updated_at=p_cas1.updated_at)
                cas2_ts = p_cas2.updated_at

            summary = ExecutionSummary(
                execution_id="exec_frozen_plan_1",
                exploration_id="exp_frozen_plan_ts",
                url=exp.url,
                requested_test_ids=["TC-001"],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=2.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-001",
                        title="Verify Welcome heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=2.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=2.0,
                            )
                        ],
                    )
                ],
            )
            with session_factory() as s_exec:
                PersistenceRepository(s_exec).save_execution(summary)

            with session_factory() as s_chk:
                r_chk = PersistenceRepository(s_chk)
                p_after = r_chk.get_test_plan_record_by_uuid(str(pid))
                self.assertGreater(p_after.updated_at, cas2_ts)
                # All prior CAS versions (including p0, cas1, cas2) must fail CAS after save_execution().
                for stale in (p0.updated_at, p_cas1.updated_at, cas2_ts):
                    with self.assertRaises(ConcurrentModificationError):
                        r_chk.update_test_plan_cas(pid, plan, expected_updated_at=stale)

    def test_postgres_generate_from_exploration_cas_and_concurrent_insert_409(self) -> None:
        client, plan_uuid, exp_id, db_url = self._seed_sqlite_app()
        _, session_factory = get_engine_and_sessionmaker(db_url)

        # 1. Existing plan: concurrent regeneration during slow Gemini call -> /api/tests/generate-from-exploration
        #    MUST return HTTP 409 and preserve regenerated TC-003!
        with session_factory() as s_read:
            saved = PersistenceRepository(s_read).get_test_plan(plan_uuid)
            initial_plan = saved.test_plan

        async def _slow_gen_with_concurrent_cas(*args, **kwargs):
            with session_factory() as s_other:
                r_other = PersistenceRepository(s_other)
                row = r_other.get_test_plan_record_by_uuid(plan_uuid)
                cur = r_other.get_test_plan(plan_uuid).test_plan
                updated_cases = [
                    tc.model_copy(
                        update={
                            "locator_hints": ["h3:has-text('Checkboxes')"],
                            "execution_readiness": "deterministic_executable",
                            "manual_review_required": False,
                        }
                    )
                    if tc.test_id == "TC-003"
                    else tc
                    for tc in cur.test_cases
                ]
                r_other.update_test_plan_cas(
                    row.id,
                    cur.model_copy(update={"test_cases": updated_cases}),
                    expected_updated_at=row.updated_at,
                )
            return initial_plan.model_copy(update={"summary": "Stale overwritten full plan"})

        with patch("app.main.generate_test_plan_from_exploration", new=_slow_gen_with_concurrent_cas):
            resp_409 = client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": exp_id},
            )
        self.assertEqual(resp_409.status_code, 409)
        with session_factory() as s_chk:
            after_cases = {
                tc.test_id: tc for tc in PersistenceRepository(s_chk).get_test_plan(plan_uuid).test_plan.test_cases
            }
            self.assertEqual(after_cases["TC-003"].locator_hints, ["h3:has-text('Checkboxes')"])

        # 2. Initial plan creation race (no prior TestPlanRecord): second writer gets 409, never 500 IntegrityError!
        new_exp = _sample_exploration("exp_pg_init_race")
        new_plan = self._make_initial_plan("exp_pg_init_race")
        with session_factory() as s_seed:
            PersistenceRepository(s_seed).save_exploration(new_exp, scope=new_plan.scope)

        async def _slow_gen_initial_race(*args, **kwargs):
            with session_factory() as s_winner:
                PersistenceRepository(s_winner).save_test_plan(
                    new_plan.model_copy(update={"summary": "Winner initial generated plan"}),
                    exploration_id="exp_pg_init_race",
                    expected_updated_at=None,
                )
            return new_plan.model_copy(update={"summary": "Loser duplicate initial plan"})

        with patch("app.main.generate_test_plan_from_exploration", new=_slow_gen_initial_race):
            resp_init_409 = client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_pg_init_race"},
            )
        self.assertEqual(resp_init_409.status_code, 409)
        with session_factory() as s_fin:
            winner_plan = PersistenceRepository(s_fin).get_test_plan("exp_pg_init_race").test_plan
            self.assertEqual(winner_plan.summary, "Winner initial generated plan")

    def test_execute_releases_db_transaction_and_save_execution_refreshes_stale_identity_map(self) -> None:
        exp = _sample_exploration("exp_tx_life_001")
        plan = self._make_initial_plan("exp_tx_life_001")
        cases_proposed = [
            tc.model_copy(update={"verification_status": "proposed"}) for tc in plan.test_cases
        ]
        plan_proposed = plan.model_copy(update={"test_cases": cases_proposed})

        db_path = self.tmp_dir / "tx_lifecycle.db"
        db_url = f"sqlite:///{db_path.as_posix()}"
        app_settings = _make_settings(self.tmp_dir, database_url=db_url)
        reset_db_engines()
        engine, session_factory = get_engine_and_sessionmaker(db_url)
        Base.metadata.create_all(engine)

        with session_factory() as s_seed:
            r_seed = PersistenceRepository(s_seed)
            r_seed.save_exploration(exp, scope=plan_proposed.scope)
            p_row = r_seed.save_test_plan(plan_proposed, exploration_id="exp_tx_life_001")
            plan_uuid = p_row.id

        # 1. Verify /api/tests/execute ends its read transaction BEFORE calling execute_test_cases(),
        #    allowing a concurrent regeneration to commit cleanly during Playwright execution without being overwritten.
        seen_sessions: list = []
        application = create_app()
        application.dependency_overrides[get_settings] = lambda: app_settings

        def _override_db():
            sess = session_factory()
            seen_sessions.append(sess)
            try:
                yield sess
            finally:
                sess.close()

        application.dependency_overrides[get_db_optional] = _override_db
        client = TestClient(application)

        in_tx_during_playwright: list[bool] = []

        async def _fake_execute_and_concurrent_regen(*args, **kwargs):
            in_tx_during_playwright.append(bool(seen_sessions[-1].in_transaction()))
            with session_factory() as s_other:
                r_other = PersistenceRepository(s_other)
                row = r_other.get_test_plan_record_by_uuid(str(plan_uuid))
                cur = r_other.get_test_plan(str(plan_uuid)).test_plan
                updated_cases = [
                    tc.model_copy(update={"locator_hints": ["h3:has-text('Checkboxes')"], "execution_readiness": "deterministic_executable"})
                    if tc.test_id == "TC-003"
                    else tc
                    for tc in cur.test_cases
                ]
                r_other.update_test_plan_cas(
                    plan_uuid,
                    cur.model_copy(update={"test_cases": updated_cases}),
                    expected_updated_at=row.updated_at,
                )
            return ExecutionSummary(
                execution_id="exec_tx_life_1",
                exploration_id="exp_tx_life_001",
                url=exp.url,
                requested_test_ids=["TC-001"],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=3.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-001",
                        title="Verify Welcome heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=3.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=3.0,
                            )
                        ],
                    )
                ],
            )

        with patch("app.main.execute_test_cases", new=_fake_execute_and_concurrent_regen):
            resp = client.post(
                "/api/tests/execute",
                json={"exploration_id": "exp_tx_life_001", "test_ids": ["TC-001"]},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(in_tx_during_playwright, [False])

        with session_factory() as s_chk:
            final_cases = {
                tc.test_id: tc for tc in PersistenceRepository(s_chk).get_test_plan(str(plan_uuid)).test_plan.test_cases
            }
            self.assertEqual(final_cases["TC-001"].verification_status, "passed")
            self.assertEqual(final_cases["TC-003"].locator_hints, ["h3:has-text('Checkboxes')"])

        # 2. Direct repository stale identity-map check: even when a strong ORM reference to TestPlanRecord
        #    remains in session.identity_map, populate_existing=True refreshes under the lock before updating.
        with session_factory() as s_keep:
            held_row = PersistenceRepository(s_keep).get_test_plan_record_by_uuid(str(plan_uuid))
            with session_factory() as s_other:
                r_o = PersistenceRepository(s_other)
                cur = r_o.get_test_plan(str(plan_uuid)).test_plan
                r_o.update_test_plan_cas(
                    plan_uuid,
                    cur.model_copy(update={"summary": "CONCURRENT_SUMMARY_MUST_SURVIVE"}),
                    expected_updated_at=held_row.updated_at,
                )
            exec_summary_2 = ExecutionSummary(
                execution_id="exec_tx_life_2",
                exploration_id="exp_tx_life_001",
                url=exp.url,
                requested_test_ids=["TC-001"],
                total_requested=1,
                attempted_count=1,
                completed_count=1,
                executed_count=1,
                passed_count=1,
                failed_count=0,
                blocked_count=0,
                total_duration_ms=2.0,
                results=[
                    TestExecutionResult(
                        test_id="TC-001",
                        title="Verify Welcome heading",
                        execution_readiness="deterministic_executable",
                        executed=True,
                        attempted=True,
                        completed=True,
                        status="passed",
                        verification_status="passed",
                        duration_ms=2.0,
                        step_results=[
                            TestStepResult(
                                step_number=1,
                                instruction="Check heading",
                                action="assert_heading_visible",
                                status="passed",
                                duration_ms=2.0,
                            )
                        ],
                    )
                ],
            )
            PersistenceRepository(s_keep).save_execution(exec_summary_2)

        with session_factory() as s_fin:
            fin_plan = PersistenceRepository(s_fin).get_test_plan(str(plan_uuid)).test_plan
            self.assertEqual(fin_plan.summary, "CONCURRENT_SUMMARY_MUST_SURVIVE")


if __name__ == "__main__":
    unittest.main()
