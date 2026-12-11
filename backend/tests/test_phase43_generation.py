"""Mocked unit tests for Phase 4.3 test generation quality, coverage, priority, readiness, and deduplication."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from app.schemas import (
    ButtonInfo,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    TestPlan,
    WebsiteExploration,
)
from app.services.exploration_store import ExplorationStore
from app.services.gemini import (
    GeminiServiceError,
    _normalize_test_priority,
    generate_test_plan_from_exploration,
)
from app.services.step_grounding import assess_deterministic_readiness, build_evidence_index


def _mock_genai(payload: dict | None = None, *, raw_text: str | None = None) -> MagicMock:
    mock_aio = MagicMock()
    text_val = raw_text if raw_text is not None else json.dumps(payload or {})
    mock_aio.models.generate_content = AsyncMock(
        return_value=SimpleNamespace(parsed=None, text=text_val)
    )
    mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
    mock_aio.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(aio=mock_aio)


def _multi_page_exploration() -> WebsiteExploration:
    return WebsiteExploration(
        exploration_id="exp_phase43_multi",
        url="https://the-internet.herokuapp.com/",
        status="completed",
        inspection_performed=True,
        title="The Internet",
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
                    ),
                    LinkInfo(
                        text="Checkboxes",
                        text_evidence="explicit_dom",
                        url="https://the-internet.herokuapp.com/checkboxes",
                        href_evidence="explicit_dom",
                        link_type="internal",
                        page_url="https://the-internet.herokuapp.com/",
                    ),
                ],
                forms=[
                    FormInfo(
                        form_name="Filter examples",
                        page_url="https://the-internet.herokuapp.com/",
                        fields=[
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="q",
                                name_evidence="explicit_dom",
                                type="text",
                                type_evidence="explicit_dom",
                                placeholder="Filter examples",
                                placeholder_evidence="explicit_dom",
                                required=False,
                                required_evidence="explicit_dom",
                            )
                        ],
                    )
                ],
                page_sections=["[/] Main: Welcome heading", "[/] Main: Available Examples"],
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
                                required=None,
                                required_evidence="unknown",
                            ),
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="password",
                                name_evidence="explicit_dom",
                                type="password",
                                type_evidence="explicit_dom",
                                required=True,
                                required_evidence="provider_reported",
                            ),
                            FieldInfo(
                                tag="input",
                                tag_evidence="explicit_dom",
                                name="tenant",
                                name_evidence="explicit_dom",
                                type="text",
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
        accessibility_notes=["Heading hierarchy flows from H1 to H2 on homepage"],
    )


class Phase43GenerationQualityTests(unittest.TestCase):
    """Focused unit tests covering Phase 4.3 test generation quality, coverage, and dedup."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.settings = Settings(
            gemini_api_key="test-gemini-secret-key",
            gemini_model="gemini-3.5-flash-lite",
            tinyfish_api_key="test-tinyfish-secret-key",
            exploration_store_dir=f"{self._temp_dir.name}/explorations",
            test_plan_storage_dir=f"{self._temp_dir.name}/test_plans",
            execution_artifacts_dir=f"{self._temp_dir.name}/executions",
        )

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self._temp_dir.cleanup()

    def test_multi_page_coverage_and_boilerplate_ref_handling(self) -> None:
        exploration = _multi_page_exploration()
        payload = {
            "summary": "Multi-page grounded plan covering homepage, login, and checkboxes.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify homepage headings render cleanly",
                    "description": "Verify main and section headings on the homepage.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Verify heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "Heading 'Welcome to the-internet' is visible on the homepage.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    # Bare HTML tag 'h1' alongside grounded heading locator should not trigger false downgrade
                    "referenced_elements": ["h1"],
                    "verification_instructions": "Assert heading visibility.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify login form fields and submit button visibility",
                    "description": "Verify username, password, and Login button render on /login.",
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
                {
                    "test_id": "TC-003",
                    "title": "Verify ordered checkboxes default states",
                    "description": "Confirm checkbox 1 is unchecked and checkbox 2 is checked on /checkboxes.",
                    "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    "category": "functional",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/checkboxes",
                        "Verify checkbox 1 is unchecked by default",
                        "Verify checkbox 2 is checked by default",
                    ],
                    "expected_result": "Checkbox 1 is unchecked and Checkbox 2 is checked by default.",
                    "locator_hints": ["input[type='checkbox']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["checkbox 1", "checkbox 2"],
                    "verification_instructions": "Verify checkbox states.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "full coverage", settings=self.settings))

        self.assertEqual(len(plan.test_cases), 3)
        self.assertEqual(
            {tc.page_url for tc in plan.test_cases},
            {
                "https://the-internet.herokuapp.com/",
                "https://the-internet.herokuapp.com/login",
                "https://the-internet.herokuapp.com/checkboxes",
            },
        )
        self.assertTrue(all(tc.execution_readiness == "deterministic_executable" for tc in plan.test_cases))

    def test_navigation_requires_grounded_link_evidence_and_assertion_completeness(self) -> None:
        exploration = _multi_page_exploration()
        payload = {
            "summary": "Navigation grounding and completeness checks.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Valid navigation from homepage to Checkboxes page",
                    "description": "Follow Checkboxes link and assert destination URL and heading.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Click 'Checkboxes' link",
                        "Assert current URL is https://the-internet.herokuapp.com/checkboxes",
                        "Verify heading 'Checkboxes' is visible",
                    ],
                    "expected_result": "Browser navigates to /checkboxes and displays 'Checkboxes' heading.",
                    "locator_hints": ["a[href='/checkboxes']", "h3:has-text('Checkboxes')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Checkboxes"],
                    "verification_instructions": "Click link, assert URL and heading.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Navigation without source link evidence on /login",
                    "description": "Claims link from /login to /checkboxes where none exists.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Click 'Checkboxes' link",
                    ],
                    "expected_result": "Browser navigates to https://the-internet.herokuapp.com/checkboxes.",
                    "locator_hints": ["a[href='/checkboxes']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Checkboxes"],
                    "verification_instructions": "Click link.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",
                    "title": "Navigation claiming destination heading without verifying it",
                    "description": "Mentions heading in expected_result but omits heading verification step.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Click 'Form Authentication' link",
                    ],
                    "expected_result": "Navigates to /login and displays 'Login Page' heading.",
                    "locator_hints": ["a[href='/login']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Form Authentication"],
                    "verification_instructions": "Check navigation.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "navigation", settings=self.settings))

        self.assertEqual(plan.test_cases[0].execution_readiness, "deterministic_executable")
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")
        self.assertEqual(plan.test_cases[2].execution_readiness, "manual_review_required")

    def test_input_attribute_provenance_enforced(self) -> None:
        exploration = _multi_page_exploration()
        payload = {
            "summary": "Input attribute provenance enforcement.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Explicit DOM required attribute allowed",
                    "description": "Tenant input has required_evidence=explicit_dom and required=true.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify tenant input is visible and has required attribute",
                    ],
                    "expected_result": "Tenant input is visible and has required attribute.",
                    "locator_hints": ["input[name='tenant']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["tenant"],
                    "verification_instructions": "Verify attribute.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Unknown required attribute downgraded",
                    "description": "Username input has unknown required provenance.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify username input is visible and has required attribute",
                    ],
                    "expected_result": "Username input is visible and required.",
                    "locator_hints": ["input[name='username']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username"],
                    "verification_instructions": "Verify attribute.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",
                    "title": "Provider reported required attribute downgraded",
                    "description": "Password input only has provider_reported required=true.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify password input is visible and has required attribute",
                    ],
                    "expected_result": "Password input is visible and required.",
                    "locator_hints": ["input[name='password']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["password"],
                    "verification_instructions": "Verify attribute.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "forms", settings=self.settings))

        self.assertEqual(plan.test_cases[0].execution_readiness, "deterministic_executable")
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")
        self.assertEqual(plan.test_cases[2].execution_readiness, "manual_review_required")

    def test_semantic_deduplication_removes_duplicates_preserves_distinct_and_unique_ids(self) -> None:
        exploration = _multi_page_exploration()
        payload = {
            "summary": "Plan containing redundant duplicates and distinct tests with similar titles.",
            "test_cases": [
                # 1a & 1b: Duplicate heading checks with different titles and wording (1b is higher quality)
                {
                    "test_id": "TC-001",
                    "title": "Check Main Heading",
                    "description": "Check homepage heading.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Verify heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "Heading Welcome to the-internet is displayed.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "manual_review_required",
                    "manual_review_required": True,
                    "referenced_elements": [],
                    "verification_instructions": "Verify heading.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify Homepage Title Banner Rendering",
                    "description": "Confirm main heading text displays cleanly on landing page.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": ["Homepage is accessible."],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/",
                        "Check that heading 'Welcome to the-internet' is visible",
                    ],
                    "expected_result": "The Welcome to the-internet heading renders visibly.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Verify heading visibility.",
                    "assumptions": [],
                },
                # 2a & 2b: Duplicate navigation checks for same link and destination
                {
                    "test_id": "TC-003",
                    "title": "Navigate to Form Authentication",
                    "description": "Click Form Authentication link on homepage.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Click 'Form Authentication' link",
                        "Assert current URL is https://the-internet.herokuapp.com/login",
                    ],
                    "expected_result": "URL navigates to https://the-internet.herokuapp.com/login.",
                    "locator_hints": ["a[href='/login']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Form Authentication"],
                    "verification_instructions": "Assert URL.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",  # Intentional colliding ID on duplicate nav test
                    "title": "Follow Login Navigation Link from Home",
                    "description": "Ensure homepage link navigates to /login.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Load https://the-internet.herokuapp.com/",
                        "Click Form Authentication link",
                        "Verify URL is https://the-internet.herokuapp.com/login",
                    ],
                    "expected_result": "Browser lands on https://the-internet.herokuapp.com/login.",
                    "locator_hints": ["a[href='/login']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Form Authentication"],
                    "verification_instructions": "Verify URL.",
                    "assumptions": [],
                },
                # 3a & 3b: Distinct input tests WITH IDENTICAL TITLES (must BOTH be preserved!)
                {
                    "test_id": "TC-010",
                    "title": "Verify Input Visibility",
                    "description": "Check username input field renders on login page.",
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
                    "verification_instructions": "Verify input.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-010",  # Intentionally colliding ID on distinct test -> must become unique
                    "title": "Verify Input Visibility",
                    "description": "Check password input field renders on login page.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Verify password input is visible",
                    ],
                    "expected_result": "Password input is visible.",
                    "locator_hints": ["input[name='password']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["password"],
                    "verification_instructions": "Verify input.",
                    "assumptions": [],
                },
                # 3c: Duplicate of username input visibility test -> must be removed
                {
                    "test_id": "TC-011",
                    "title": "Confirm Username Input Renders",
                    "description": "Check username input presence on /login.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Navigate to https://the-internet.herokuapp.com/login",
                        "Confirm username input visibility",
                    ],
                    "expected_result": "Username field is visible.",
                    "locator_hints": ["input[name='username']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username"],
                    "verification_instructions": "Verify input.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "dedup test", settings=self.settings))

        # Expected survivors: 1 heading (kept better TC-002), 1 nav (TC-003), 2 distinct inputs (username & password) = 4
        self.assertEqual(len(plan.test_cases), 4)
        self.assertEqual(plan.test_cases[0].execution_readiness, "deterministic_executable")
        ids = [tc.test_id for tc in plan.test_cases]
        self.assertEqual(len(ids), len(set(ids)), f"Duplicate test IDs remained: {ids}")
        targets = [tuple(tc.locator_hints) for tc in plan.test_cases]
        self.assertIn(("input[name='username']",), targets)
        self.assertIn(("input[name='password']",), targets)

    def test_priority_normalization_and_calibration(self) -> None:
        self.assertEqual(_normalize_test_priority("P0"), "critical")
        self.assertEqual(_normalize_test_priority("Essential"), "high")
        self.assertEqual(_normalize_test_priority("High (core)"), "high")
        self.assertEqual(_normalize_test_priority("med"), "medium")
        self.assertEqual(_normalize_test_priority("minor"), "low")
        self.assertEqual(_normalize_test_priority("trivial cosmetic"), "low")
        self.assertEqual(_normalize_test_priority(None), "medium")
        self.assertEqual(_normalize_test_priority("unrecognized-value"), "medium")

        exploration = _multi_page_exploration()
        payload = {
            "summary": "Priority calibration test.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Accessibility heading hierarchy observation",
                    "description": "Accessibility check mislabeled as high priority.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "accessibility",
                    "priority": "urgent",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Inspect heading hierarchy from H1 to H2",
                    ],
                    "expected_result": "Heading hierarchy flows cleanly from H1 to H2.",
                    "locator_hints": [],
                    "execution_readiness": "manual_review_required",
                    "manual_review_required": True,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Inspect DOM.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify filter input visibility",
                    "description": "Secondary filter control visibility on homepage.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "forms",
                    "priority": "med",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/",
                        "Verify q filter input is visible",
                    ],
                    "expected_result": "Filter input 'q' is visible on homepage.",
                    "locator_hints": ["input[name='q']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["q"],
                    "verification_instructions": "Verify input.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "priority", settings=self.settings))

        # Accessibility / supplementary checks capped to low; grounded filter input keeps medium
        self.assertEqual(plan.test_cases[0].priority, "low")
        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertEqual(plan.test_cases[1].priority, "medium")

    def test_unsupported_actions_missing_or_vague_expected_and_uninspected_url_downgraded(self) -> None:
        exploration = _multi_page_exploration()
        inspected_urls, exact_lower, evidence_tokens = build_evidence_index(exploration)

        # Direct readiness check: missing expected_result or vague expected_result NEVER executable
        missing_exp_candidate = SimpleNamespace(
            title="Verify login inputs are visible",
            page_url="https://the-internet.herokuapp.com/login",
            steps=["Open https://the-internet.herokuapp.com/login", "Verify username input is visible"],
            locator_hints=["input[name='username']"],
            expected_result="",
        )
        ok_missing, reasons_missing = assess_deterministic_readiness(
            missing_exp_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/login",
        )
        self.assertFalse(ok_missing)
        self.assertTrue(any("expected_result" in r.lower() for r in reasons_missing))

        vague_candidate = SimpleNamespace(
            title="Verify website works",
            page_url="https://the-internet.herokuapp.com/",
            steps=["Open https://the-internet.herokuapp.com/", "Verify heading 'Welcome to the-internet' is visible"],
            locator_hints=["h1:has-text('Welcome to the-internet')"],
            expected_result="Verify everything is correct.",
        )
        ok_vague, reasons_vague = assess_deterministic_readiness(
            vague_candidate,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
            resolved_page_url="https://the-internet.herokuapp.com/",
        )
        self.assertFalse(ok_vague)
        self.assertTrue(any("vague" in r.lower() for r in reasons_vague))

        # End-to-end generation downgrade checks
        payload = {
            "summary": "Unsupported, vague, missing expected_result, and uninspected page checks.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Submit login form with credentials",
                    "description": "Unsafe state-mutating login submission must never be executable.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "authentication",
                    "priority": "high",
                    "preconditions": [],
                    "steps": [
                        "Open https://the-internet.herokuapp.com/login",
                        "Enter username and password",
                        "Click Login button",
                    ],
                    "expected_result": "User logs in and reaches authenticated area.",
                    "locator_hints": ["input[name='username']", "input[name='password']", "button[type='submit']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username", "password", "Login"],
                    "verification_instructions": "Requires manual credentials.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Missing expected result test",
                    "description": "Model returned empty expected_result.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/"],
                    "expected_result": "",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",
                    "title": "Check uninspected settings page",
                    "description": "Targets an uninspected URL.",
                    "page_url": "https://the-internet.herokuapp.com/unvisited_settings",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/unvisited_settings"],
                    "expected_result": "Settings page renders cleanly.",
                    "locator_hints": [],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": [],
                    "verification_instructions": "Manual check.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai(payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(generate_test_plan_from_exploration(exploration, "safety + quality", settings=self.settings))

        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[0].manual_review_required)
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[1].manual_review_required)
        self.assertIsNone(plan.test_cases[2].page_url)
        self.assertEqual(plan.test_cases[2].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[2].manual_review_required)

    def test_malformed_gemini_responses_handled_safely_without_secrets(self) -> None:
        exploration = _multi_page_exploration()
        store = ExplorationStore(self.settings.exploration_store_dir)
        store.save(exploration, scope="multi-page check")
        app.dependency_overrides[get_settings] = lambda: self.settings
        client = TestClient(app)

        for label, bad_raw in (
            ("invalid_json", "{broken json"),
            ("empty_response", ""),
            ("missing_steps", json.dumps({"summary": "Missing steps array", "test_cases": [{"title": "Login", "description": "Valid length description", "category": "forms", "priority": "high", "expected_result": "Visible"}]})),
            ("zero_cases", json.dumps({"summary": "Empty test list response", "test_cases": []})),
        ):
            mock_genai = _mock_genai(raw_text=bad_raw)
            with (
                patch("app.services.gemini.genai.Client", return_value=mock_genai),
                self.subTest(case=label),
            ):
                resp = client.post(
                    "/api/tests/generate-from-exploration",
                    json={"exploration_id": exploration.exploration_id},
                )
                self.assertEqual(resp.status_code, 502)
                self.assertNotIn("test-gemini-secret-key", resp.text)


if __name__ == "__main__":
    unittest.main()
