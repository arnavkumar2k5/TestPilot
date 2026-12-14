"""Automated unit tests for TinyFish exploration, Gemini generation, and FastAPI endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.config import Settings, get_settings
from app.main import app
from app.schemas import InspectAndGenerateResponse, LinkInfo, TestPlan, WebsiteExploration
from app.services.exploration_store import ExplorationStore, StoredExplorationRecord
from app.services.gemini import (
    GeminiServiceError,
    _build_exploration_prompt,
    _compact_exploration_for_prompt,
    _thinking_config_for_model,
    generate_test_plan_from_exploration,
)
from app.services.tinyfish import _TINYFISH_OUTPUT_SCHEMA

_ACTIVE_STORE_DIR: Path | None = None


def _test_settings(
    *,
    gemini_api_key: str = "test-gemini-secret-key",
    gemini_timeout_seconds: int = 60,
    tinyfish_api_key: str = "test-tinyfish-secret-key",
    tinyfish_timeout_seconds: int = 180,
    max_explored_pages: int = 3,
    exploration_store_dir: Path | None = None,
) -> Settings:
    store_dir = exploration_store_dir or _ACTIVE_STORE_DIR or Path(tempfile.gettempdir()) / "testpilot_tests"
    return Settings(
        gemini_api_key=gemini_api_key,
        gemini_model="gemini-3.5-flash-lite",
        gemini_timeout_seconds=gemini_timeout_seconds,
        tinyfish_api_key=tinyfish_api_key,
        tinyfish_base_url="https://agent.tinyfish.ai",
        tinyfish_timeout_seconds=tinyfish_timeout_seconds,
        max_explored_pages=max_explored_pages,
        exploration_store_dir=store_dir,
        test_plan_store_dir=store_dir / "test_plans",
        execution_artifacts_dir=store_dir / "executions",
        playwright_dom_inspection_enabled=False,
        frontend_url="http://localhost:3000",
    )


def _sample_tinyfish_envelope() -> dict:
    return {
        "run_id": "run_test_123",
        "status": "COMPLETED",
        "num_of_steps": 6,
        "result": {
            "target_accessible": True,
            "title": "Example Domain",
            "description": "Illustrative example website",
            "exploration_summary": "Inspected homepage and primary documentation link.",
            "authentication_required": False,
            "pages": [
                {
                    "url": "https://example.com/",
                    "title": "Example Domain",
                    "headings": ["Example Domain"],
                    "description": "Example landing page",
                    "visible_text_summary": "This domain is for use in illustrative examples.",
                }
            ],
            "navigation": [
                {"text": "More information...", "url": "https://www.iana.org/domains/example", "link_type": "external"}
            ],
            "links": [
                {"text": "More information...", "url": "https://www.iana.org/domains/example", "link_type": "external"}
            ],
            "buttons": [
                {"text": "Learn More", "element_type": "button", "location_or_context": "hero"}
            ],
            "forms": [
                {
                    "form_name": "Newsletter",
                    "fields": [
                        {"name": "email", "type": "email", "placeholder": "you@example.com", "required": True}
                    ],
                    "submit_button_label": "Subscribe",
                    "submission_performed": False,
                }
            ],
            "interactive_elements": ["Newsletter email input", "Hero Learn More button"],
            "page_sections": ["Hero section"],
            "discovered_routes": ["/"],
            "accessibility_notes": ["Single h1 heading present"],
            "unavailable_or_undiscovered": ["No user login form discovered"],
        },
    }


def _sample_gemini_exploration_plan() -> dict:
    return {
        "summary": "Website-specific test plan grounded in TinyFish exploration of example.com.",
        "test_cases": [
            {
                "title": f"Verify discovered section {i}",
                "description": "Validate discovered UI element and route behavior without prior execution.",
                "category": "UI" if i == 1 else "functional",
                "priority": "high",
                "steps": [
                    "Open https://example.com/",
                    "Locate the Example Domain heading and Learn More button",
                    "Verify expected presentation and interaction",
                ],
                "expected_result": "Discovered element renders and responds cleanly without console or HTTP errors.",
                "referenced_elements": ["/", "h1: Example Domain", "button: Learn More"],
                "verification_instructions": "Assert heading visibility and HTTP 200 status in Playwright.",
                "assumptions": ["Learn More button target behavior is unverified prior to execution."],
            }
            for i in range(1, 6)
        ],
    }


def _sample_gemini_url_only_plan() -> dict:
    return {
        "summary": "Proposed baseline test strategy generated from URL and scope only.",
        "test_cases": [
            {
                "title": f"Proposed Baseline Check {i}",
                "description": "Proposed functional check prior to website inspection.",
                "category": "navigation",
                "priority": "medium",
                "steps": ["Navigate to target URL", "Inspect primary layout"],
                "expected_result": "Page loads cleanly without errors.",
            }
            for i in range(1, 6)
        ],
    }


def _mock_httpx_async_client(
    *,
    response: httpx.Response | None = None,
    side_effect: Exception | None = None,
) -> MagicMock:
    mock_client = MagicMock()
    if side_effect is not None:
        mock_client.post = AsyncMock(side_effect=side_effect)
    else:
        mock_client.post = AsyncMock(return_value=response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    return mock_client


def _mock_genai_client(*, payload: dict | None = None, side_effect: Exception | None = None) -> MagicMock:
    mock_aio = MagicMock()
    if side_effect is not None:
        mock_aio.models.generate_content = AsyncMock(side_effect=side_effect)
    else:
        mock_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text=json.dumps(payload or {}))
        )
    mock_aio.__aenter__ = AsyncMock(return_value=mock_aio)
    mock_aio.__aexit__ = AsyncMock(return_value=None)
    return MagicMock(aio=mock_aio)


async def _public_resolve(_hostname: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


async def _private_resolve(_hostname: str, _port: int) -> list[str]:
    return ["127.0.0.1"]


class TestPilotBackendPhase2Tests(unittest.TestCase):
    def setUp(self) -> None:
        global _ACTIVE_STORE_DIR
        self._temp_dir = tempfile.TemporaryDirectory()
        _ACTIVE_STORE_DIR = Path(self._temp_dir.name)
        app.state.inflight_explorations.clear()
        self.client = TestClient(app)
        app.dependency_overrides[get_settings] = _test_settings

    def tearDown(self) -> None:
        global _ACTIVE_STORE_DIR
        app.dependency_overrides.clear()
        app.state.inflight_explorations.clear()
        _ACTIVE_STORE_DIR = None
        self._temp_dir.cleanup()

    def test_existing_endpoints_regression(self) -> None:
        r_root = self.client.get("/")
        self.assertEqual(r_root.status_code, 200)
        self.assertIn("TestPilot AI", r_root.json()["message"])

        r_health = self.client.get("/health")
        self.assertEqual(r_health.status_code, 200)
        health_data = r_health.json()
        self.assertEqual(health_data["status"], "ok")
        self.assertTrue(health_data["gemini_configured"])
        self.assertTrue(health_data["tinyfish_configured"])
        self.assertNotIn("test-gemini-secret-key", r_health.text)
        self.assertNotIn("test-tinyfish-secret-key", r_health.text)

        r_cors = self.client.options(
            "/api/tests/generate",
            headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
        )
        self.assertEqual(r_cors.status_code, 200)
        self.assertEqual(r_cors.headers.get("access-control-allow-origin"), "http://localhost:3000")

        mock_genai = _mock_genai_client(payload=_sample_gemini_url_only_plan())
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            r_gen = self.client.post(
                "/api/tests/generate",
                json={"url": "https://example.com", "scope": "Navigation and core content"},
            )
        self.assertEqual(r_gen.status_code, 200, r_gen.text)
        plan = TestPlan.model_validate(r_gen.json())
        self.assertFalse(plan.inspection_performed)
        self.assertEqual(plan.status, "proposed")
        self.assertEqual(len(plan.test_cases), 5)

    def test_url_and_ssrf_validation(self) -> None:
        blocked_urls = [
            "http://localhost:3000",
            "http://127.0.0.1:8000",
            "http://127.1",
            "http://0177.0.0.1",
            "http://10.0.0.1",
            "http://172.16.0.1",
            "http://192.168.1.1",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]:8080",
            "http://[::ffff:127.0.0.1]/",
            "http://[fe80::1%eth0]/",
            "http://redis:6379",
            "http://internal.corp",
            "file:///etc/passwd",
            "https://user:pass@example.com",
        ]
        for endpoint in ("/api/tests/generate", "/api/explorations/run", "/api/tests/inspect-and-generate"):
            for bad_url in blocked_urls:
                resp = self.client.post(endpoint, json={"url": bad_url, "scope": "smoke"})
                self.assertEqual(resp.status_code, 422, f"{endpoint} accepted {bad_url}: {resp.text}")

        # DNS rebinding / hostname resolving to private IP must be rejected before TinyFish call
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_private_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://rebind.example.com", "scope": "smoke"},
            )
        self.assertEqual(resp.status_code, 422)
        mock_http.post.assert_not_called()

    def test_successful_tinyfish_exploration_and_safe_logging(self) -> None:
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            self.assertLogs("app.services.tinyfish", level=logging.INFO) as captured_logs,
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "Navigation and core content"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())
        self.assertTrue(exploration.inspection_performed)
        self.assertEqual(exploration.status, "completed")
        self.assertEqual(len(exploration.pages), 1)
        self.assertEqual(len(exploration.forms), 1)
        self.assertFalse(exploration.forms[0].submission_performed)

        # Verify official TinyFish endpoint, X-API-Key header, and core payload
        call_args = mock_http.post.call_args
        self.assertEqual(call_args.args[0], "https://agent.tinyfish.ai/v1/automation/run")
        self.assertEqual(call_args.kwargs["headers"]["X-API-Key"], "test-tinyfish-secret-key")
        self.assertEqual(call_args.kwargs["json"]["url"], "https://example.com")
        self.assertIn("STRICTLY READ-ONLY", call_args.kwargs["json"]["goal"])
        self.assertIn("output_schema", call_args.kwargs["json"])

        joined_logs = "\n".join(captured_logs.output)
        self.assertIn("Exploration started: hostname=example.com", joined_logs)
        self.assertIn("max_pages=3", joined_logs)
        self.assertIn("timeout_seconds=180", joined_logs)
        self.assertIn("Exploration completed: hostname=example.com", joined_logs)
        self.assertIn("duration_seconds=", joined_logs)
        self.assertIn("run_id=run_test_123", joined_logs)
        self.assertIn("steps_taken=6", joined_logs)
        self.assertNotIn("test-tinyfish-secret-key", joined_logs)

    def test_tinyfish_missing_and_invalid_api_key(self) -> None:
        app.dependency_overrides[get_settings] = lambda: _test_settings(tinyfish_api_key="")
        r_missing = self.client.post(
            "/api/explorations/run",
            json={"url": "https://example.com", "scope": "smoke"},
        )
        self.assertEqual(r_missing.status_code, 503)

        app.dependency_overrides[get_settings] = _test_settings
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(
                401,
                json={"error": {"code": "INVALID_API_KEY", "message": "Invalid or expired API key"}},
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            r_invalid = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(r_invalid.status_code, 502)
        self.assertIn("TINYFISH_API_KEY", r_invalid.json()["detail"])
        self.assertNotIn("test-tinyfish-secret-key", r_invalid.text)

    def test_tinyfish_insufficient_credits_and_rate_limiting(self) -> None:
        mock_402 = _mock_httpx_async_client(
            response=httpx.Response(
                402,
                json={"error": {"code": "INSUFFICIENT_CREDITS", "message": "Wallet balance too low"}},
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_402),
        ):
            r_402 = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(r_402.status_code, 402)

        mock_429 = _mock_httpx_async_client(
            response=httpx.Response(
                429,
                headers={"Retry-After": "15"},
                json={"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests"}},
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_429),
        ):
            r_429 = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(r_429.status_code, 429)
        self.assertIn("15s", r_429.json()["detail"])

    def test_tinyfish_timeout_no_blind_retry(self) -> None:
        mock_http = _mock_httpx_async_client(
            side_effect=httpx.ReadTimeout("Timed out waiting for TinyFish")
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            self.assertLogs("app.services.tinyfish", level=logging.INFO) as captured_logs,
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(resp.status_code, 504)
        detail = resp.json()["detail"].lower()
        self.assertIn("180s", detail)
        self.assertIn("not a confirmed remote failure", detail)
        self.assertIn("uncertain", detail)
        self.assertIn("not marked completed", detail)
        self.assertIn("no automatic retry", detail)
        self.assertEqual(mock_http.post.await_count, 1)
        joined_logs = "\n".join(captured_logs.output)
        self.assertIn("Exploration timed out: hostname=example.com", joined_logs)
        self.assertIn("duration_seconds=", joined_logs)
        self.assertIn("error_category=timeout", joined_logs)
        self.assertNotIn("test-tinyfish-secret-key", joined_logs)

    def test_tinyfish_invalid_and_empty_responses(self) -> None:
        # 1. Non-JSON response
        mock_non_json = _mock_httpx_async_client(response=httpx.Response(200, text="<html>bad</html>"))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_non_json),
        ):
            r1 = self.client.post("/api/explorations/run", json={"url": "https://example.com", "scope": "smoke"})
        self.assertEqual(r1.status_code, 502)

        # 2. Failed run envelope
        mock_failed = _mock_httpx_async_client(
            response=httpx.Response(200, json={"run_id": "r1", "status": "FAILED", "error": {"message": "Blocked"}})
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_failed),
        ):
            r2 = self.client.post("/api/explorations/run", json={"url": "https://example.com", "scope": "smoke"})
        self.assertEqual(r2.status_code, 502)

        # 3. Empty exploration result
        mock_empty = _mock_httpx_async_client(
            response=httpx.Response(200, json={"run_id": "r2", "status": "COMPLETED", "result": {}})
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_empty),
        ):
            r3 = self.client.post("/api/explorations/run", json={"url": "https://example.com", "scope": "smoke"})
        self.assertEqual(r3.status_code, 502)
        self.assertIn("empty", r3.json()["detail"].lower())

        # 4. Target inaccessible
        mock_inaccessible = _mock_httpx_async_client(
            response=httpx.Response(
                200,
                json={
                    "run_id": "r3",
                    "status": "COMPLETED",
                    "result": {"target_accessible": False, "inaccessible_reason": "DNS NXDOMAIN"},
                },
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_inaccessible),
        ):
            r4 = self.client.post("/api/explorations/run", json={"url": "https://example.com", "scope": "smoke"})
        self.assertEqual(r4.status_code, 502)
        self.assertIn("inaccessible", r4.json()["detail"].lower())

    def test_inspect_and_generate_success(self) -> None:
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())

        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
        ):
            resp = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "Navigation and core content rendering"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        parsed = InspectAndGenerateResponse.model_validate(resp.json())
        self.assertTrue(parsed.success)
        self.assertIsNone(parsed.error)
        self.assertIsNotNone(parsed.exploration)
        self.assertIsNotNone(parsed.test_plan)
        self.assertTrue(parsed.exploration.inspection_performed)
        self.assertTrue(parsed.test_plan.inspection_performed)
        self.assertEqual(parsed.test_plan.status, "proposed")
        self.assertEqual(parsed.test_plan.test_cases[0].category, "ui")
        self.assertTrue(len(parsed.test_plan.test_cases[0].referenced_elements) > 0)
        self.assertIsNotNone(parsed.test_plan.test_cases[0].verification_instructions)

        # Ensure Gemini received the TinyFish exploration details in its prompt
        gemini_call_kwargs = mock_genai.aio.models.generate_content.call_args.kwargs
        self.assertIn("Example Domain", gemini_call_kwargs["contents"])
        self.assertIn("Newsletter", gemini_call_kwargs["contents"])

    def test_inspect_and_generate_tinyfish_failure_does_not_call_gemini(self) -> None:
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(503, json={"error": {"message": "TinyFish maintenance"}})
        )
        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())

        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
        ):
            resp = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "smoke"},
            )

        self.assertEqual(resp.status_code, 502)
        mock_genai.aio.models.generate_content.assert_not_called()

    def test_inspect_and_generate_gemini_failure_preserves_exploration(self) -> None:
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        mock_genai = _mock_genai_client(
            side_effect=genai_errors.ServerError(
                503,
                {"error": {"message": "Gemini overloaded", "status": "UNAVAILABLE"}},
            )
        )

        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
        ):
            resp = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "Navigation"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        parsed = InspectAndGenerateResponse.model_validate(resp.json())
        self.assertFalse(parsed.success)
        self.assertIsNotNone(parsed.exploration)
        self.assertTrue(parsed.exploration.inspection_performed)
        self.assertIsNone(parsed.test_plan)
        self.assertIsNotNone(parsed.error)
        self.assertIn("exploration succeeded", parsed.error.lower())

    def test_tinyfish_output_schema_uses_nullable_not_type_arrays(self) -> None:
        def _walk_schema(node: object, path: str = "#") -> None:
            if isinstance(node, dict):
                if "type" in node and not path.endswith("/properties"):
                    self.assertIsInstance(
                        node["type"],
                        str,
                        f"Unsupported type array found at {path}: {node['type']}",
                    )
                for key, value in node.items():
                    _walk_schema(value, f"{path}/{key}")
            elif isinstance(node, list):
                for idx, item in enumerate(node):
                    _walk_schema(item, f"{path}[{idx}]")

        _walk_schema(_TINYFISH_OUTPUT_SCHEMA)

        props = _TINYFISH_OUTPUT_SCHEMA["properties"]
        self.assertEqual(props["inaccessible_reason"], {"type": "string", "nullable": True})
        self.assertEqual(props["title"], {"type": "string", "nullable": True})
        self.assertEqual(
            props["forms"]["items"]["properties"]["fields"]["items"]["properties"]["required"],
            {"type": "boolean", "nullable": True},
        )
        # Normal string arrays remain intact
        self.assertEqual(props["interactive_elements"], {"type": "array", "items": {"type": "string"}})
        self.assertEqual(props["discovered_routes"], {"type": "array", "items": {"type": "string"}})
        # Arrays of objects remain intact
        self.assertEqual(props["pages"]["type"], "array")
        self.assertEqual(props["pages"]["items"]["type"], "object")
        self.assertEqual(props["navigation"]["type"], "array")
        self.assertEqual(props["navigation"]["items"]["type"], "object")
        self.assertEqual(props["forms"]["type"], "array")
        self.assertEqual(props["forms"]["items"]["type"], "object")

    def test_tinyfish_nullable_and_missing_optional_fields_normalize_safely(self) -> None:
        sparse_envelope = {
            "run_id": "run_sparse_1",
            "status": "COMPLETED",
            "num_of_steps": 3,
            "result": {
                "target_accessible": True,
                "inaccessible_reason": None,
                "title": "Example Domain",
                "description": None,
                "exploration_summary": None,
                "pages": [
                    {
                        "url": "https://example.com/",
                        "title": None,
                        "headings": ["Example Domain"],
                        "description": None,
                        "visible_text_summary": None,
                    }
                ],
                "navigation": [{"text": None, "url": "https://example.com/about", "link_type": "internal"}],
                "forms": [
                    {
                        "form_name": None,
                        "fields": [{"name": "q", "type": None, "placeholder": None, "required": None}],
                        "submit_button_label": None,
                        "submission_performed": False,
                    }
                ],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=sparse_envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "Homepage inspection"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        exploration = WebsiteExploration.model_validate(data)
        self.assertIsNone(exploration.description)
        self.assertIsNone(exploration.pages[0].title)
        self.assertIsInstance(data["pages"], list)
        self.assertIsInstance(data["navigation"], list)
        self.assertIsInstance(data["links"], list)
        self.assertIsInstance(data["buttons"], list)
        self.assertIsInstance(data["forms"], list)
        self.assertIsInstance(data["interactive_elements"], list)
        self.assertIsInstance(data["discovered_routes"], list)
        self.assertEqual(exploration.discovered_routes, ["/"])

    def test_per_page_extraction_aggregation_and_link_deduplication(self) -> None:
        multi_page_envelope = {
            "run_id": "run_multi_1",
            "status": "COMPLETED",
            "num_of_steps": 14,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "description": "Demo testing sandbox",
                "exploration_summary": "Visited subpages for login, checkboxes, and dropdown.",
                "authentication_required": False,
                "navigation": [
                    {"text": "Home", "url": "https://the-internet.herokuapp.com/", "link_type": "internal"},
                    {"text": "Elemental Selenium", "url": "http://elementalselenium.com/", "link_type": "external"},
                ],
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/login",
                        "title": "The Internet",
                        "headings": ["Login Page"],
                        "links": [
                            {"text": None, "url": "/forgot_password", "link_type": "internal"},
                            {"text": "Forgot Password", "url": "https://the-internet.herokuapp.com/forgot_password/", "link_type": "internal"},
                        ],
                        "buttons": [
                            {"text": "Login", "element_type": "button", "location_or_context": "login form"}
                        ],
                        "forms": [
                            {
                                "form_name": "Login Form",
                                "fields": [
                                    {"name": "username", "type": "text", "placeholder": None, "required": True},
                                    {"name": "password", "type": "password", "placeholder": None, "required": True},
                                ],
                                "submit_button_label": "Login",
                                "submission_performed": False,
                            }
                        ],
                        "interactive_elements": ["Username text input", "Password masked input"],
                        "page_sections": ["Login form container"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                        "links": [
                            {"text": "Elemental Selenium", "url": "http://elementalselenium.com/", "link_type": "external"},
                        ],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": ["checkbox 1 (unchecked)", "checkbox 2 (checked)"],
                        "page_sections": ["Checkboxes list"],
                    },
                ],
                "links": [
                    {"text": "here", "url": "/forgot_password", "link_type": "internal"},
                ],
                "buttons": [],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/abtest", "/add_remove_elements", "/dropdown"],
                "unavailable_or_undiscovered": ["No payment checkout page present"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=multi_page_envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "Forms and controls"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())

        # Homepage preserved first + 2 visited pages; discovered_routes NOT promoted to pages
        self.assertEqual(len(exploration.pages), 3)
        self.assertEqual(exploration.pages[0].url, "https://the-internet.herokuapp.com/")
        self.assertIn("/abtest", exploration.discovered_routes)
        self.assertNotIn("https://the-internet.herokuapp.com/abtest", [p.url for p in exploration.pages])

        # Navigation remains separate from general links
        self.assertEqual(len(exploration.navigation), 2)
        self.assertEqual([n.text for n in exploration.navigation], ["Home", "Elemental Selenium"])

        # Links aggregated from pages + deduplicated by normalized URL without losing richer text
        forgot_links = [l for l in exploration.links if "forgot_password" in (l.url or "")]
        self.assertEqual(len(forgot_links), 1)
        self.assertEqual(forgot_links[0].text, "Forgot Password")
        self.assertEqual(forgot_links[0].link_type, "internal")

        # Buttons aggregated with page context
        self.assertEqual(len(exploration.buttons), 1)
        self.assertEqual(exploration.buttons[0].text, "Login")
        self.assertIn("/login", exploration.buttons[0].location_or_context or "")

        # Forms & fields normalized with page_url and submission_performed=False
        self.assertEqual(len(exploration.forms), 1)
        self.assertEqual(exploration.forms[0].form_name, "Login Form")
        self.assertEqual(exploration.forms[0].page_url, "https://the-internet.herokuapp.com/login")
        self.assertFalse(exploration.forms[0].submission_performed)
        self.assertEqual(len(exploration.forms[0].fields), 2)
        self.assertEqual(exploration.forms[0].fields[0].name, "username")
        self.assertTrue(exploration.forms[0].fields[0].required)

        # Interactive elements and page sections preserve page context
        self.assertTrue(any("/checkboxes" in el and "checkbox 1" in el for el in exploration.interactive_elements))
        self.assertTrue(any("/login" in sec and "Login form container" in sec for sec in exploration.page_sections))

        # Status remains completed and unavailable_or_undiscovered is preserved
        self.assertEqual(exploration.status, "completed")
        self.assertEqual(exploration.unavailable_or_undiscovered, ["No payment checkout page present"])

    def test_empty_arrays_not_invented_from_summary_and_partial_status_preserved(self) -> None:
        # Summary mentions buttons/forms, but structured arrays are empty -> must stay empty!
        summary_only_envelope = {
            "run_id": "run_partial_1",
            "status": "COMPLETED",
            "num_of_steps": 4,
            "result": {
                "target_accessible": True,
                "status": "partial",
                "title": "Protected Portal",
                "exploration_summary": "The page describes a Submit button and Login form behind auth.",
                "authentication_required": True,
                "pages": [
                    {
                        "url": "https://example.com/",
                        "title": "Protected Portal",
                        "headings": ["Sign In"],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": [],
                    }
                ],
                "navigation": [],
                "links": [],
                "buttons": [],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/dashboard"],
                "unavailable_or_undiscovered": ["Dashboard gated behind authentication"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=summary_only_envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "Full site"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())
        self.assertEqual(exploration.status, "partial")
        self.assertTrue(exploration.authentication_required)
        self.assertEqual(exploration.links, [])
        self.assertEqual(exploration.buttons, [])
        self.assertEqual(exploration.forms, [])
        self.assertEqual(exploration.interactive_elements, [])
        self.assertEqual(exploration.page_sections, [])
        self.assertEqual(len(exploration.pages), 1)

    def test_form_submission_safety_violation_rejected(self) -> None:
        unsafe_envelope = {
            "run_id": "run_unsafe_1",
            "status": "COMPLETED",
            "result": {
                "target_accessible": True,
                "title": "Unsafe",
                "forms": [
                    {
                        "form_name": "Contact",
                        "fields": [{"name": "email", "type": "email"}],
                        "submission_performed": True,
                    }
                ],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=unsafe_envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "Contact form"},
            )
        self.assertEqual(resp.status_code, 502)
        self.assertIn("safety violation", resp.json()["detail"].lower())

    def test_configurable_max_explored_pages_and_prioritized_goal(self) -> None:
        default_settings = Settings()
        self.assertEqual(default_settings.tinyfish_timeout_seconds, 180)
        self.assertEqual(default_settings.max_explored_pages, 3)

        app.dependency_overrides[get_settings] = lambda: _test_settings(max_explored_pages=3)
        excess_pages_envelope = {
            "run_id": "run_limit_3",
            "status": "COMPLETED",
            "num_of_steps": 9,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "exploration_summary": "Focused exploration of top prioritized pages.",
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/abtest",
                        "title": "The Internet",
                        "headings": ["A/B Test Variation 1"],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["A/B content"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/login",
                        "title": "The Internet",
                        "headings": ["Login Page"],
                        "links": [],
                        "buttons": [{"text": "Login", "element_type": "button", "location_or_context": "form"}],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["Login form"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/login/",
                        "title": "The Internet",
                        "headings": ["Login Page Duplicate"],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": [],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/",
                        "title": "The Internet",
                        "headings": ["Welcome to the-internet"],
                        "links": [{"text": "Form Authentication", "url": "/login", "link_type": "internal"}],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["Header", "Available Examples list"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": ["checkbox 1", "checkbox 2"],
                        "page_sections": ["Checkbox list"],
                    },
                ],
                "navigation": [],
                "links": [],
                "buttons": [],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/", "/abtest", "/login", "/checkboxes", "/dropdown", "/dynamic_loading"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=excess_pages_envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "homepage + login, checkboxes"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())
        self.assertEqual(len(exploration.pages), 3)
        self.assertEqual(
            [p.url for p in exploration.pages],
            [
                "https://the-internet.herokuapp.com/",
                "https://the-internet.herokuapp.com/login",
                "https://the-internet.herokuapp.com/checkboxes",
            ],
        )
        # Aggregated structured extraction preserved with page_url context
        self.assertEqual(exploration.links[0].page_url, "https://the-internet.herokuapp.com/")
        self.assertEqual(exploration.buttons[0].text, "Login")
        self.assertIn("/login", exploration.buttons[0].location_or_context or "")
        self.assertTrue(any("/checkboxes" in item for item in exploration.interactive_elements))
        # Unvisited discovered routes are NOT promoted into inspected pages
        self.assertIn("/dropdown", exploration.discovered_routes)
        self.assertNotIn("https://the-internet.herokuapp.com/dropdown", [p.url for p in exploration.pages])

        goal = mock_http.post.call_args.kwargs["json"]["goal"]
        self.assertIn("MAXIMUM: 3 unique pages total", goal)
        self.assertIn("up to 2 additional page(s)", goal)
        self.assertIn("Always inspect the starting homepage", goal)
        self.assertIn("Do NOT explore unrelated routes outside the requested scope", goal)
        self.assertIn("Do NOT revisit any page that was already inspected", goal)
        self.assertIn("Do NOT treat discovered links or `discovered_routes` as proof that a page was visited", goal)

    def _real_shaped_exploration(self, *, status: str = "completed", auth_required: bool = False) -> WebsiteExploration:
        return WebsiteExploration(
            url="https://the-internet.herokuapp.com/",
            title="The Internet",
            description="Automated browser testing sandbox",
            status=status,
            authentication_required=auth_required,
            inspection_performed=True,
            pages=[
                {
                    "url": "https://the-internet.herokuapp.com/",
                    "title": "The Internet",
                    "headings": ["Welcome to the-internet", "Available Examples"],
                    "heading_items": [
                        {
                            "text": "Welcome to the-internet",
                            "tag": "h1",
                            "page_url": "https://the-internet.herokuapp.com/",
                            "tag_evidence": "explicit_dom",
                        },
                        {
                            "text": "Available Examples",
                            "tag": "h2",
                            "page_url": "https://the-internet.herokuapp.com/",
                            "tag_evidence": "explicit_dom",
                        },
                    ],
                    "links": [
                        {"text": "Form Authentication", "url": "https://the-internet.herokuapp.com/login", "link_type": "internal"},
                        {"text": "Checkboxes", "url": "https://the-internet.herokuapp.com/checkboxes", "link_type": "internal"},
                        {"text": "Dropdown", "url": "https://the-internet.herokuapp.com/dropdown", "link_type": "internal"},
                        {"text": "Dynamic Loading", "url": "https://the-internet.herokuapp.com/dynamic_loading", "link_type": "internal"},
                    ],
                    "buttons": [],
                    "forms": [],
                    "interactive_elements": ["[/] Available Examples link list"],
                    "page_sections": ["[/] Header", "[/] Available Examples list", "[/] Footer"],
                },
                {
                    "url": "https://the-internet.herokuapp.com/login",
                    "title": "The Internet",
                    "headings": ["Login Page"],
                    "links": [],
                    "buttons": [
                        {"text": "Login", "element_type": "button", "location_or_context": "/login — login form"}
                    ],
                    "forms": [
                        {
                            "form_name": "Login Form",
                            "page_url": "https://the-internet.herokuapp.com/login",
                            "fields": [
                                {"name": "username", "type": "text", "placeholder": None, "required": True},
                                {"name": "password", "type": "password", "placeholder": None, "required": True},
                            ],
                            "submit_button_label": "Login",
                            "submission_performed": False,
                        }
                    ],
                    "interactive_elements": ["/login username input", "/login password input"],
                    "page_sections": ["/login Login Form section"],
                },
                {
                    "url": "https://the-internet.herokuapp.com/checkboxes",
                    "title": "The Internet",
                    "headings": ["Checkboxes"],
                    "links": [],
                    "buttons": [],
                    "forms": [],
                    "interactive_elements": ["/checkboxes checkbox 1 (unchecked)", "/checkboxes checkbox 2 (checked)"],
                    "page_sections": ["/checkboxes Checkboxes form"],
                },
                {
                    "url": "https://the-internet.herokuapp.com/dropdown",
                    "title": "The Internet",
                    "headings": ["Dropdown List"],
                    "links": [],
                    "buttons": [],
                    "forms": [],
                    "interactive_elements": ["/dropdown select#dropdown (Please select an option, Option 1, Option 2)"],
                    "page_sections": ["/dropdown Dropdown List section"],
                },
                {
                    "url": "https://the-internet.herokuapp.com/dynamic_loading",
                    "title": "The Internet",
                    "headings": ["Dynamically Loaded Page Elements"],
                    "links": [
                        {"text": "Example 1: Element on page that is hidden", "url": "https://the-internet.herokuapp.com/dynamic_loading/1", "link_type": "internal"}
                    ],
                    "buttons": [],
                    "forms": [],
                    "interactive_elements": ["/dynamic_loading Example 1 trigger link"],
                    "page_sections": ["/dynamic_loading Dynamic Loading examples"],
                },
            ],
            navigation=[
                {"text": "Elemental Selenium", "url": "http://elementalselenium.com/", "link_type": "external"}
            ],
            links=[
                {"text": "Form Authentication", "url": "https://the-internet.herokuapp.com/login", "link_type": "internal"},
                {"text": "Checkboxes", "url": "https://the-internet.herokuapp.com/checkboxes", "link_type": "internal"},
                {"text": "Dropdown", "url": "https://the-internet.herokuapp.com/dropdown", "link_type": "internal"},
                {"text": "Dynamic Loading", "url": "https://the-internet.herokuapp.com/dynamic_loading", "link_type": "internal"},
            ],
            buttons=[
                {"text": "Login", "element_type": "button", "location_or_context": "/login — login form"}
            ],
            forms=[
                {
                    "form_name": "Login Form",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "fields": [
                        {"name": "username", "type": "text", "placeholder": None, "required": True},
                        {"name": "password", "type": "password", "placeholder": None, "required": True},
                    ],
                    "submit_button_label": "Login",
                    "submission_performed": False,
                }
            ],
            interactive_elements=[
                "[/checkboxes] checkbox 1 (unchecked)",
                "[/checkboxes] checkbox 2 (checked)",
                "[/dropdown] select#dropdown (Option 1, Option 2)",
                "[/dynamic_loading] Example 1 trigger link",
            ],
            page_sections=[
                "[/] Header",
                "[/] Available Examples list",
                "[/login] Login Form section",
                "[/checkboxes] Checkboxes form",
                "[/dropdown] Dropdown List section",
                "[/dynamic_loading] Dynamic Loading examples",
            ],
            discovered_routes=["/", "/login", "/checkboxes", "/dropdown", "/dynamic_loading"],
            accessibility_notes=["[/] Single h1 heading present", "[/login] Username and password inputs observed"],
            unavailable_or_undiscovered=["Valid login credentials unknown in read-only exploration"],
            exploration_summary="Inspected 5 prioritized pages on the-internet.herokuapp.com.",
        )

    def test_phase3_generation_from_real_shaped_exploration(self) -> None:
        exploration = self._real_shaped_exploration()
        gemini_payload = {
            "summary": "Grounded test plan covering rendering, navigation, forms, checkboxes, dropdown, dynamic content, and accessibility.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify homepage rendering and main headings",
                    "description": "Confirm the homepage renders primary headings and Available Examples section.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "ui",
                    "priority": "high",
                    "preconditions": ["Site homepage is reachable."],
                    "steps": ["Open https://the-internet.herokuapp.com/", "Verify headings are visible."],
                    "expected_result": "Headings 'Welcome to the-internet' and 'Available Examples' are visible.",
                    "locator_hints": ["h1: Welcome to the-internet", "h2: Available Examples"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet", "Available Examples"],
                    "verification_instructions": "Assert heading text visibility in Playwright.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify internal navigation from homepage to Form Authentication",
                    "description": "Navigate via the observed Form Authentication link to /login.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "navigation",
                    "priority": "high",
                    "preconditions": ["Homepage is loaded."],
                    "steps": ["Click 'Form Authentication' link", "Wait for URL /login"],
                    "expected_result": "Browser navigates to https://the-internet.herokuapp.com/login and displays Login Page.",
                    "locator_hints": ["a:has-text('Form Authentication')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Form Authentication", "/login"],
                    "verification_instructions": "Assert URL ends with /login.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",
                    "title": "Verify Login form field visibility and authentication setup",
                    "description": "Inspect username and password fields, required attributes, and Login button.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "authentication",
                    "priority": "critical",
                    "preconditions": ["Valid test credentials must be provisioned before live sign-in testing."],
                    "steps": ["Open /login", "Check username and password inputs and Login button visibility."],
                    "expected_result": "Username and password inputs and Login button are visible and marked required.",
                    "locator_hints": ["input[name='username']", "input[name='password']", "button:has-text('Login')"],
                    "execution_readiness": "manual_setup_required",
                    "manual_review_required": False,
                    "manual_review_reason": "Valid credentials are required for end-to-end authentication.",
                    "referenced_elements": ["Login Form", "username", "password", "Login"],
                    "verification_instructions": "Verify input visibility and required attributes before credential test.",
                    "assumptions": ["Valid test account credentials were not collected in read-only exploration."],
                },
                {
                    "test_id": "TC-004",
                    "title": "Verify checkbox default states on /checkboxes",
                    "description": "Check default checked/unchecked states observed on /checkboxes.",
                    "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    "category": "functional",
                    "priority": "medium",
                    "preconditions": ["/checkboxes page is loaded."],
                    "steps": ["Open /checkboxes", "Inspect checkbox 1 and checkbox 2 states."],
                    "expected_result": "Checkbox 1 is unchecked by default and checkbox 2 is checked by default.",
                    "locator_hints": ["input[type='checkbox']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["checkbox 1", "checkbox 2"],
                    "verification_instructions": "Assert checkbox 1 not checked and checkbox 2 checked.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-005",
                    "title": "Verify dropdown options on /dropdown",
                    "description": "Verify select#dropdown renders observed options.",
                    "page_url": "https://the-internet.herokuapp.com/dropdown",
                    "category": "functional",
                    "priority": "medium",
                    "preconditions": ["/dropdown page is loaded."],
                    "steps": ["Open /dropdown", "Inspect select#dropdown option elements."],
                    "expected_result": "Dropdown lists 'Option 1' and 'Option 2'.",
                    "locator_hints": ["select#dropdown"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["select#dropdown", "Option 1", "Option 2"],
                    "verification_instructions": "Assert select#dropdown contains Option 1 and Option 2.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-006",
                    "title": "Verify dynamic loading example link and accessibility landmarks",
                    "description": "Verify dynamic loading entry link and basic accessibility observations.",
                    "page_url": "https://the-internet.herokuapp.com/dynamic_loading",
                    "category": "accessibility",
                    "priority": "medium",
                    "preconditions": ["/dynamic_loading page is loaded."],
                    "steps": ["Open /dynamic_loading", "Check heading hierarchy and Example 1 trigger link."],
                    "expected_result": "Heading and Example 1 link render cleanly; async completion timing needs verification.",
                    "locator_hints": ["a:has-text('Example 1')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Dynamically Loaded Page Elements", "Example 1"],
                    "verification_instructions": "Check single h1 and Example 1 link visibility.",
                    "assumptions": ["Dynamic async reveal timing was not executed in read-only mode."],
                },
            ],
        }
        mock_genai = _mock_genai_client(payload=gemini_payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(
                    exploration,
                    "Full interactive and accessibility check",
                    settings=_test_settings(),
                )
            )

        self.assertTrue(plan.inspection_performed)
        self.assertEqual(plan.exploration_status, "completed")
        self.assertEqual(plan.status, "proposed")
        self.assertEqual(len(plan.test_cases), 6)
        self.assertEqual(len({tc.test_id for tc in plan.test_cases}), 6)
        self.assertTrue(all(tc.verification_status == "proposed" for tc in plan.test_cases))
        self.assertEqual(plan.test_cases[0].name, plan.test_cases[0].title)
        self.assertEqual(plan.test_cases[0].execution_readiness, "deterministic_executable")
        self.assertEqual(plan.test_cases[2].execution_readiness, "manual_setup_required")
        self.assertEqual(plan.test_cases[4].locator_hints, ["select#dropdown"])

        # Ensure full structured exploration was passed to Gemini
        prompt_sent = mock_genai.aio.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("select#dropdown", prompt_sent)
        self.assertIn("checkbox 1", prompt_sent)

    def test_phase3_empty_exploration_rejected(self) -> None:
        empty_exploration = WebsiteExploration(
            url="https://example.com/",
            inspection_performed=False,
            pages=[],
        )
        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            with self.assertRaises(ValueError):
                asyncio.run(
                    generate_test_plan_from_exploration(
                        empty_exploration,
                        "Smoke",
                        settings=_test_settings(),
                    )
                )
        mock_genai.aio.models.generate_content.assert_not_called()

    def test_phase3_partial_exploration_and_missing_selectors(self) -> None:
        partial_exploration = self._real_shaped_exploration(status="partial", auth_required=True)
        gemini_payload = {
            "summary": "Partial exploration test plan with manual setup and missing-selector review.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Verify gated authentication flow requires manual setup",
                    "description": "Login form discovered before auth wall; requires manual credentials.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "authentication",
                    "priority": "high",
                    "preconditions": ["Valid test credentials supplied manually."],
                    "steps": ["Open /login", "Enter valid credentials and submit"],
                    "expected_result": "User session is authenticated (requires live verification).",
                    "locator_hints": ["input[name='username']", "input[name='password']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Login Form"],
                    "verification_instructions": "Supply credentials via test secrets.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify dynamic loading behavior with missing selector evidence",
                    "description": "Dynamic loading section observed without reliable button selector.",
                    "page_url": "https://the-internet.herokuapp.com/dynamic_loading",
                    "category": "functional",
                    "priority": "medium",
                    "preconditions": ["/dynamic_loading page is accessible."],
                    "steps": ["Open /dynamic_loading", "Inspect dynamic content trigger"],
                    "expected_result": "Dynamic loading trigger behaves as expected once verified.",
                    "locator_hints": [],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": [],
                    "verification_instructions": "Inspect exact DOM trigger before automating.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai_client(payload=gemini_payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(
                    partial_exploration,
                    "Auth and dynamic content",
                    settings=_test_settings(),
                )
            )

        self.assertEqual(plan.exploration_status, "partial")
        # Auth test downgraded from deterministic_executable -> manual_setup_required on gated exploration
        self.assertEqual(plan.test_cases[0].execution_readiness, "manual_setup_required")
        # Missing selectors & no grounded elements -> downgraded to manual_review_required with empty locator_hints
        self.assertEqual(plan.test_cases[1].locator_hints, [])
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[1].manual_review_required)
        self.assertTrue(len(plan.test_cases[1].assumptions) > 0)

    def test_phase3_no_hallucinated_page_elements_allowed(self) -> None:
        exploration = self._real_shaped_exploration()
        hallucinated_payload = {
            "summary": "Plan containing fabricated URL and selectors to test grounding guard.",
            "test_cases": [
                {
                    "test_id": "TC-001",
                    "title": "Fabricated checkout flow check",
                    "description": "Tests a checkout page and selector not present in exploration.",
                    "page_url": "https://the-internet.herokuapp.com/checkout",
                    "category": "forms",
                    "priority": "high",
                    "preconditions": ["Cart contains items."],
                    "steps": ["Open /checkout", "Click #magic-checkout-btn"],
                    "expected_result": "Order confirmation appears.",
                    "locator_hints": ["#magic-checkout-btn", "input[name='credit_card_cvv']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Checkout Cart", "Payment Gateway"],
                    "verification_instructions": "Check order confirmation.",
                    "assumptions": [],
                }
            ],
        }
        mock_genai = _mock_genai_client(payload=hallucinated_payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            plan = asyncio.run(
                generate_test_plan_from_exploration(
                    exploration,
                    "Checkout",
                    settings=_test_settings(),
                )
            )

        tc = plan.test_cases[0]
        self.assertIsNone(tc.page_url)
        self.assertEqual(tc.locator_hints, [])
        self.assertEqual(tc.referenced_elements, [])
        self.assertEqual(tc.execution_readiness, "manual_review_required")
        self.assertTrue(tc.manual_review_required)
        self.assertIsNotNone(tc.manual_review_reason)

    def test_phase3_invalid_gemini_json_and_api_failure_handled_safely(self) -> None:
        exploration = self._real_shaped_exploration()

        # 1. Invalid JSON from Gemini
        bad_json_aio = MagicMock()
        bad_json_aio.models.generate_content = AsyncMock(
            return_value=SimpleNamespace(parsed=None, text="{not valid json")
        )
        bad_json_aio.__aenter__ = AsyncMock(return_value=bad_json_aio)
        bad_json_aio.__aexit__ = AsyncMock(return_value=None)
        with patch("app.services.gemini.genai.Client", return_value=MagicMock(aio=bad_json_aio)):
            with self.assertRaises(GeminiServiceError) as ctx:
                asyncio.run(
                    generate_test_plan_from_exploration(
                        exploration,
                        "Smoke",
                        settings=_test_settings(),
                    )
                )
        self.assertEqual(ctx.exception.status_code, 502)

        # 2. Gemini API failure via /api/tests/inspect-and-generate preserves exploration
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        rate_limit_genai = _mock_genai_client(
            side_effect=genai_errors.ClientError(
                429,
                {"error": {"message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=rate_limit_genai),
        ):
            resp = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "Navigation"},
            )
        self.assertEqual(resp.status_code, 200)
        parsed = InspectAndGenerateResponse.model_validate(resp.json())
        self.assertFalse(parsed.success)
        self.assertIsNotNone(parsed.exploration)
        self.assertIsNone(parsed.test_plan)
        self.assertIn("rate limit", (parsed.error or "").lower())

    def test_tinyfish_deduplicates_interactive_elements_and_page_sections(self) -> None:
        envelope = {
            "run_id": "run_dedupe_strings",
            "status": "COMPLETED",
            "num_of_steps": 5,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "exploration_summary": "Checked homepage and checkboxes.",
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/",
                        "title": "The Internet",
                        "headings": ["Welcome to the-internet"],
                        "links": [{"text": "Checkboxes", "url": "/checkboxes", "link_type": "internal"}],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": ["Available Examples link list"],
                        "page_sections": ["Header", "Available Examples list", "Header"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                        "links": [],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": ["checkbox 1 (unchecked)", "checkbox 2 (checked)"],
                        "page_sections": ["Checkboxes section"],
                    },
                ],
                "navigation": [],
                "links": [],
                "buttons": [],
                "forms": [],
                "interactive_elements": [
                    "Available Examples link list",
                    "[/] Available Examples link list",
                    "checkbox 1 (unchecked)",
                    "[/checkboxes] checkbox 2 (checked)",
                ],
                "page_sections": [
                    "Header",
                    "[/] Header",
                    "Available Examples list",
                    "Checkboxes section",
                ],
                "discovered_routes": ["/", "/checkboxes"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "homepage + checkboxes"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())

        self.assertEqual(
            exploration.interactive_elements,
            [
                "[/] Available Examples link list",
                "[/checkboxes] checkbox 1 (unchecked)",
                "[/checkboxes] checkbox 2 (checked)",
            ],
        )
        self.assertEqual(
            exploration.page_sections,
            [
                "[/] Header",
                "[/] Available Examples list",
                "[/checkboxes] Checkboxes section",
            ],
        )

    def test_tinyfish_anchor_links_not_classified_as_buttons(self) -> None:
        envelope = {
            "run_id": "run_anchor_vs_button",
            "status": "COMPLETED",
            "num_of_steps": 4,
            "result": {
                "target_accessible": True,
                "title": "Test Site",
                "exploration_summary": "Checked skip links and buttons.",
                "pages": [
                    {
                        "url": "https://example.com/",
                        "title": "Test Site",
                        "headings": ["Home"],
                        "links": [],
                        "buttons": [
                            {"text": "Skip to content", "element_type": "a", "location_or_context": "top"},
                            {"text": "Read Docs", "element_type": "anchor link", "url": "/docs", "location_or_context": "hero"},
                            {"text": "Get Started", "element_type": "button", "location_or_context": "hero"},
                        ],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["Hero"],
                    }
                ],
                "navigation": [],
                "links": [],
                "buttons": [
                    {"text": "Skip to content", "element_type": "button", "location_or_context": "header"},
                    {"text": "Subscribe", "element_type": "submit", "location_or_context": "footer"},
                ],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com/", "scope": "homepage"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())

        button_texts = [b.text for b in exploration.buttons]
        self.assertEqual(button_texts, ["Get Started", "Subscribe"])
        self.assertNotIn("Skip to content", button_texts)
        self.assertNotIn("Read Docs", button_texts)

        link_texts = [l.text for l in exploration.links]
        self.assertIn("Skip to content", link_texts)
        self.assertIn("Read Docs", link_texts)
        docs_link = next(l for l in exploration.links if l.text == "Read Docs")
        self.assertEqual(docs_link.url, "https://example.com/docs")
        self.assertEqual(docs_link.page_url, "https://example.com/")
        self.assertEqual(docs_link.link_type, "internal")

    def test_tinyfish_link_page_url_always_tracks_source_page_not_destination(self) -> None:
        envelope = {
            "run_id": "run_link_source_url",
            "status": "COMPLETED",
            "num_of_steps": 6,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "exploration_summary": "Checked homepage and login links.",
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/",
                        "title": "The Internet",
                        "headings": ["Welcome to the-internet"],
                        "links": [
                            {
                                "text": "Form Authentication",
                                "url": "https://the-internet.herokuapp.com/login",
                                "link_type": "internal",
                                "page_url": "https://the-internet.herokuapp.com/login",
                            },
                            {
                                "text": "Home",
                                "url": "https://the-internet.herokuapp.com/",
                                "link_type": "internal",
                                "page_url": "https://the-internet.herokuapp.com/",
                            },
                        ],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["Header"],
                    },
                    {
                        "url": "https://the-internet.herokuapp.com/login",
                        "title": "The Internet",
                        "headings": ["Login Page"],
                        "links": [
                            {
                                "text": "Elemental Selenium",
                                "url": "http://elementalselenium.com/",
                                "link_type": "external",
                                "page_url": "http://elementalselenium.com/",
                            }
                        ],
                        "buttons": [],
                        "forms": [],
                        "interactive_elements": [],
                        "page_sections": ["Login section"],
                    },
                ],
                "navigation": [],
                "links": [
                    {
                        "text": "Checkboxes",
                        "url": "/checkboxes",
                        "link_type": "internal",
                        "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    }
                ],
                "buttons": [],
                "forms": [],
                "interactive_elements": [],
                "page_sections": [],
                "discovered_routes": ["/", "/login", "/checkboxes"],
            },
        }
        mock_http = _mock_httpx_async_client(response=httpx.Response(200, json=envelope))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "homepage + login"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        exploration = WebsiteExploration.model_validate(resp.json())

        by_text = {l.text: l for l in exploration.links}
        self.assertEqual(by_text["Form Authentication"].url, "https://the-internet.herokuapp.com/login")
        self.assertEqual(by_text["Form Authentication"].page_url, "https://the-internet.herokuapp.com/")
        self.assertEqual(by_text["Home"].url, "https://the-internet.herokuapp.com/")
        self.assertEqual(by_text["Home"].page_url, "https://the-internet.herokuapp.com/")
        self.assertEqual(by_text["Elemental Selenium"].url, "http://elementalselenium.com/")
        self.assertEqual(by_text["Elemental Selenium"].page_url, "https://the-internet.herokuapp.com/login")
        self.assertEqual(by_text["Checkboxes"].url, "https://the-internet.herokuapp.com/checkboxes")
        self.assertEqual(by_text["Checkboxes"].page_url, "https://the-internet.herokuapp.com/")

    def test_exploration_persistence_and_generate_from_exploration_retry_after_gemini_failure(self) -> None:
        # 1. TinyFish succeeds and saves exploration BEFORE Gemini fails
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        failing_genai = _mock_genai_client(
            side_effect=genai_errors.ServerError(
                503,
                {"error": {"message": "Gemini temporary outage", "status": "UNAVAILABLE"}},
            )
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=failing_genai),
        ):
            r_initial = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "Navigation and core content"},
            )

        self.assertEqual(r_initial.status_code, 200, r_initial.text)
        initial = InspectAndGenerateResponse.model_validate(r_initial.json())
        self.assertFalse(initial.success)
        self.assertIsNotNone(initial.exploration_id)
        self.assertIsNotNone(initial.exploration)
        self.assertEqual(initial.exploration.exploration_id, initial.exploration_id)
        self.assertIsNone(initial.test_plan)
        self.assertEqual(mock_http.post.await_count, 1)

        # Verify persisted file exists on disk
        saved_file = _ACTIVE_STORE_DIR / f"{initial.exploration_id}.json"
        self.assertTrue(saved_file.is_file())

        # 2. Retry via POST /api/tests/generate-from-exploration WITHOUT calling TinyFish again
        working_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        with (
            patch("app.services.tinyfish.httpx.AsyncClient", side_effect=AssertionError("TinyFish should not be called")),
            patch("app.services.gemini.genai.Client", return_value=working_genai),
        ):
            r_retry = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": initial.exploration_id},
            )

        self.assertEqual(r_retry.status_code, 200, r_retry.text)
        retried = InspectAndGenerateResponse.model_validate(r_retry.json())
        self.assertTrue(retried.success)
        self.assertEqual(retried.exploration_id, initial.exploration_id)
        self.assertIsNone(retried.test_plan_id)
        self.assertIsNotNone(retried.test_plan)
        self.assertEqual(retried.test_plan.exploration_id, initial.exploration_id)
        self.assertTrue(retried.test_plan.inspection_performed)
        self.assertEqual(retried.test_plan.status, "proposed")
        self.assertTrue(all(tc.verification_status == "proposed" for tc in retried.test_plan.test_cases))
        self.assertEqual(mock_http.post.await_count, 1)

        # 3. Duplicate generate-from-exploration request succeeds safely without mutating saved record
        with (
            patch("app.services.tinyfish.httpx.AsyncClient", side_effect=AssertionError("TinyFish should not be called")),
            patch("app.services.gemini.genai.Client", return_value=working_genai),
        ):
            r_dup = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": initial.exploration_id, "scope": "Forms and buttons"},
            )
        self.assertEqual(r_dup.status_code, 200, r_dup.text)
        dup_resp = InspectAndGenerateResponse.model_validate(r_dup.json())
        self.assertTrue(dup_resp.success)
        self.assertEqual(dup_resp.test_plan.scope, "Forms and buttons")

    def test_generate_from_exploration_missing_and_invalid_ids(self) -> None:
        # Missing ID -> 404
        r_missing = self.client.post(
            "/api/tests/generate-from-exploration",
            json={"exploration_id": "exp_doesnotexist123"},
        )
        self.assertEqual(r_missing.status_code, 404)

        # Path traversal / invalid ID format -> 422
        for bad_id in ("../etc/passwd", "exp..bad", "short", "bad/id/here"):
            r_bad = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": bad_id},
            )
            self.assertEqual(r_bad.status_code, 422, f"Expected 422 for {bad_id}, got {r_bad.text}")

    def test_timeout_never_saves_exploration_and_incomplete_explorations_rejected(self) -> None:
        # 1. TinyFish timeout -> 504, nothing persisted
        mock_timeout = _mock_httpx_async_client(side_effect=httpx.ReadTimeout("Timeout"))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_timeout),
        ):
            r_timeout = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(r_timeout.status_code, 504)
        self.assertEqual(list(_ACTIVE_STORE_DIR.glob("*.json")), [])

        # 2. Directly placed incomplete/unverified records in store must be rejected by generate-from-exploration
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())

        incomplete_cases = [
            (
                "exp_uninspected1234",
                WebsiteExploration(url="https://example.com/", inspection_performed=False, pages=[]),
            ),
            (
                "exp_failedrun123456",
                WebsiteExploration(
                    url="https://example.com/",
                    inspection_performed=True,
                    status="failed",
                    pages=[{"url": "https://example.com/", "title": "Fail"}],
                ),
            ),
            (
                "exp_nopages12345678",
                WebsiteExploration(
                    url="https://example.com/",
                    inspection_performed=True,
                    status="partial",
                    exploration_summary="Partial without pages",
                    pages=[],
                ),
            ),
        ]

        for exp_id, bad_exploration in incomplete_cases:
            # Verify store.save itself refuses to persist incomplete/failed/uninspected data
            with self.assertRaises(Exception):
                store.save(bad_exploration, scope="smoke")

            # Even if a malformed/incomplete JSON file exists on disk, store.get & endpoint reject it
            record = StoredExplorationRecord(
                exploration_id=exp_id,
                scope="smoke",
                saved_at="2026-11-29T04:00:00Z",
                exploration=bad_exploration,
            )
            (_ACTIVE_STORE_DIR / f"{exp_id}.json").write_text(record.model_dump_json(), encoding="utf-8")

            with patch("app.services.gemini.genai.Client", return_value=mock_genai):
                resp = self.client.post(
                    "/api/tests/generate-from-exploration",
                    json={"exploration_id": exp_id},
                )
            self.assertEqual(resp.status_code, 422, f"Expected 422 for {exp_id}: {resp.text}")
        mock_genai.aio.models.generate_content.assert_not_called()

    def test_duplicate_inflight_exploration_request_blocked(self) -> None:
        app.state.inflight_explorations.add(("https://example.com/", "smoke"))
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
        ):
            resp = self.client.post(
                "/api/explorations/run",
                json={"url": "https://example.com", "scope": "smoke"},
            )
        self.assertEqual(resp.status_code, 409)
        mock_http.post.assert_not_called()

    def test_simplified_gemini_schema_has_no_fsm_bloating_constraints(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login, checkboxes, dropdown, dynamic loading")

        lightweight_response = {
            "summary": "Proposed tests grounded in saved TinyFish exploration exp_cc4d12612bae438d.",
            "test_cases": [
                {
                    "test_id": "",
                    "title": "Verify homepage headings render",
                    "description": "Confirm Welcome to the-internet and Available Examples headings appear.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "UI",
                    "priority": "high",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/", "Verify headings."],
                    "expected_result": "Both headings are visible on the page.",
                    "locator_hints": ["h1: Welcome to the-internet"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "manual_review_reason": "",
                    "referenced_elements": ["Welcome to the-internet", "Available Examples"],
                    "verification_instructions": "Check visibility of headings.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-001",
                    "title": "Verify hallucinated selector is stripped and downgraded",
                    "description": "Tests selector grounding when Gemini proposes an unverified ID.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "forms",
                    "priority": "medium",
                    "preconditions": ["Login page loaded."],
                    "steps": ["Locate #nonexistent-login-widget"],
                    "expected_result": "Widget renders.",
                    "locator_hints": ["#nonexistent-login-widget"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "manual_review_reason": "",
                    "referenced_elements": ["Login Form"],
                    "verification_instructions": "",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-001",
                    "title": "Verify uninspected page URL is cleared and downgraded",
                    "description": "Tests URL grounding when Gemini targets an uninspected page.",
                    "page_url": "https://the-internet.herokuapp.com/unvisited-admin",
                    "category": "navigation",
                    "priority": "low",
                    "preconditions": [],
                    "steps": ["Navigate to /unvisited-admin"],
                    "expected_result": "Admin page loads.",
                    "locator_hints": [],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "manual_review_reason": "",
                    "referenced_elements": [],
                    "verification_instructions": "Verify page status.",
                    "assumptions": [],
                },
            ],
        }
        mock_genai = _mock_genai_client(payload=lightweight_response)
        with (
            patch("app.services.tinyfish.httpx.AsyncClient", side_effect=AssertionError("TinyFish must not be called")),
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
        ):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        parsed = InspectAndGenerateResponse.model_validate(resp.json())
        self.assertTrue(parsed.success)
        self.assertEqual(parsed.exploration_id, "exp_cc4d12612bae438d")
        plan = parsed.test_plan
        self.assertIsNotNone(plan)
        self.assertEqual(plan.exploration_id, "exp_cc4d12612bae438d")
        self.assertTrue(plan.inspection_performed)
        self.assertEqual(plan.status, "proposed")

        # 1. Verify response_schema passed to Gemini has NO length/item/union constraints
        sent_config = mock_genai.aio.models.generate_content.call_args.kwargs["config"]
        sent_schema = sent_config.response_schema.model_json_schema()
        serialized_schema = json.dumps(sent_schema)
        for forbidden_key in ('"minLength"', '"maxLength"', '"minItems"', '"maxItems"', '"anyOf"'):
            self.assertNotIn(forbidden_key, serialized_schema)

        # 2. Verify conversion into TestPlan/TestCase with unique IDs & proposed status
        self.assertEqual(len({tc.test_id for tc in plan.test_cases}), 3)
        self.assertTrue(all(tc.verification_status == "proposed" for tc in plan.test_cases))
        self.assertEqual(plan.test_cases[0].execution_readiness, "deterministic_executable")
        self.assertEqual(plan.test_cases[0].locator_hints, ["h1: Welcome to the-internet"])

        # 3. Hallucinated selector stripped & downgraded to manual_review_required
        self.assertEqual(plan.test_cases[1].locator_hints, [])
        self.assertEqual(plan.test_cases[1].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[1].manual_review_required)

        # 4. Invalid/uninspected page_url cleared & downgraded to manual_review_required
        self.assertIsNone(plan.test_cases[2].page_url)
        self.assertEqual(plan.test_cases[2].execution_readiness, "manual_review_required")
        self.assertTrue(plan.test_cases[2].manual_review_required)

    def test_generate_from_exploration_handles_gemini_400_and_preserves_saved_exploration(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login")

        bad_schema_err = _mock_genai_client(
            side_effect=genai_errors.ClientError(
                400,
                {
                    "error": {
                        "code": 400,
                        "message": "The specified schema produces a constraint that has too many states for serving.",
                        "status": "INVALID_ARGUMENT",
                    }
                },
            )
        )
        with patch("app.services.gemini.genai.Client", return_value=bad_schema_err):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 502)
        self.assertIn("too many states", resp.json()["detail"].lower())
        # Saved exploration remains intact on disk for retry
        reloaded = store.get("exp_cc4d12612bae438d")
        self.assertEqual(reloaded.exploration.url, "https://the-internet.herokuapp.com/")

    def test_gemini_timeout_enforced_with_finite_504_and_timing_logs(self) -> None:
        self.assertEqual(Settings().gemini_timeout_seconds, 60)

        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login")

        app.dependency_overrides[get_settings] = lambda: _test_settings(gemini_timeout_seconds=1)

        async def _slow_generate(*_args, **_kwargs):
            await asyncio.sleep(5)
            return SimpleNamespace(parsed=None, text="{}")

        slow_aio = MagicMock()
        slow_aio.models.generate_content = AsyncMock(side_effect=_slow_generate)
        slow_aio.__aenter__ = AsyncMock(return_value=slow_aio)
        slow_aio.__aexit__ = AsyncMock(return_value=None)
        slow_client = MagicMock(aio=slow_aio)

        with (
            patch("app.services.tinyfish.httpx.AsyncClient", side_effect=AssertionError("TinyFish must not be called")),
            patch("app.services.gemini.genai.Client", return_value=slow_client) as mock_client_cls,
            self.assertLogs("app", level=logging.INFO) as captured_logs,
        ):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 504)
        self.assertIn("timed out after 1s", resp.json()["detail"].lower())

        # Verify HttpOptions(timeout=1000) was passed to genai.Client
        client_kwargs = mock_client_cls.call_args.kwargs
        self.assertEqual(client_kwargs["http_options"].timeout, 1000)

        joined_logs = "\n".join(captured_logs.output)
        self.assertIn("Loaded saved exploration: exploration_id=exp_cc4d12612bae438d", joined_logs)
        self.assertIn("Built Gemini exploration prompt: exploration_id=exp_cc4d12612bae438d", joined_logs)
        self.assertIn("Sending Gemini request: operation=generate_from_exploration", joined_logs)
        self.assertIn("Gemini request timed out: operation=generate_from_exploration", joined_logs)
        self.assertNotIn("test-gemini-secret-key", joined_logs)

        # Saved exploration remains intact on disk for retry
        self.assertEqual(store.get("exp_cc4d12612bae438d").exploration_id, "exp_cc4d12612bae438d")

    def test_generate_from_exploration_stage_timing_logs_and_503_failure(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login")

        working_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        with (
            patch("app.services.gemini.genai.Client", return_value=working_genai),
            self.assertLogs("app", level=logging.INFO) as captured_logs,
        ):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        joined_logs = "\n".join(captured_logs.output)
        for expected_log in (
            "Loaded saved exploration:",
            "Built Gemini exploration prompt:",
            "Sending Gemini request:",
            "Received Gemini response:",
            "Parsed and validated Gemini test plan:",
        ):
            self.assertIn(expected_log, joined_logs)

        # Also verify 503 ServerError returns 503 cleanly without corrupting exploration
        failing_genai = _mock_genai_client(
            side_effect=genai_errors.ServerError(
                503,
                {"error": {"message": "Gemini backend unavailable", "status": "UNAVAILABLE"}},
            )
        )
        with patch("app.services.gemini.genai.Client", return_value=failing_genai):
            r_err = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )
        self.assertEqual(r_err.status_code, 503)
        self.assertEqual(store.get("exp_cc4d12612bae438d").exploration_id, "exp_cc4d12612bae438d")

    def test_gemini_model_configuration_and_thinking_config(self) -> None:
        self.assertEqual(Settings().gemini_model, "gemini-3.5-flash-lite")
        custom_settings = Settings(gemini_model="gemini-3.8-flash")
        self.assertEqual(custom_settings.gemini_model, "gemini-3.8-flash")

        cfg_35_lite = _thinking_config_for_model("models/gemini-3.5-flash-lite")
        self.assertIsNotNone(cfg_35_lite)
        self.assertEqual(cfg_35_lite.thinking_level, genai_types.ThinkingLevel.MINIMAL)

        cfg_38 = _thinking_config_for_model("gemini-3.8-flash")
        self.assertIsNotNone(cfg_38)
        self.assertEqual(cfg_38.thinking_level, genai_types.ThinkingLevel.LOW)

        cfg_25 = _thinking_config_for_model("gemini-2.5-flash")
        self.assertIsNotNone(cfg_25)
        self.assertEqual(cfg_25.thinking_budget, 0)

        self.assertIsNone(_thinking_config_for_model("gemini-2.0-flash"))
        self.assertIsNone(_thinking_config_for_model("gemini-2.5-flash-image"))
        self.assertIsNone(_thinking_config_for_model("custom-unknown-model"))

        # Verify GenerateContentConfig passes the low-latency thinking_config for gemini-3.5-flash-lite
        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        exploration = self._real_shaped_exploration()
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            asyncio.run(
                generate_test_plan_from_exploration(
                    exploration,
                    "Navigation and login",
                    settings=_test_settings(),
                )
            )
        call_kwargs = mock_genai.aio.models.generate_content.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.5-flash-lite")
        sent_config = call_kwargs["config"]
        self.assertEqual(sent_config.thinking_config.thinking_level, genai_types.ThinkingLevel.MINIMAL)

    def test_diagnostic_generation_request_config_and_504_preservation(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_diag_test_001"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login, checkboxes")

        mock_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        with patch("app.services.gemini.genai.Client", return_value=mock_genai) as mock_client_cls:
            response = self.client.post(
                "/api/tests/generate-from-exploration",
                json={
                    "exploration_id": "exp_diag_test_001",
                    "feature_description": "Verify navigation and login form",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["exploration_id"], "exp_diag_test_001")

        client_kwargs = mock_client_cls.call_args.kwargs
        self.assertEqual(client_kwargs["http_options"].timeout, 60000)

        call_kwargs = mock_genai.aio.models.generate_content.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.5-flash-lite")
        sent_config = call_kwargs["config"]
        self.assertEqual(sent_config.response_mime_type, "application/json")
        self.assertIsNotNone(sent_config.response_schema)
        self.assertEqual(sent_config.thinking_config.thinking_level, genai_types.ThinkingLevel.MINIMAL)

    def test_prompt_compaction_removes_redundancy_and_preserves_grounding_evidence(self) -> None:
        exploration = self._real_shaped_exploration()
        # Add 50 unvisited off-scope links to simulate large directory homepage
        for idx in range(1, 51):
            exploration.links.append(
                LinkInfo(
                    text=f"Unrelated Example {idx}",
                    url=f"https://the-internet.herokuapp.com/example_{idx}",
                    link_type="internal",
                    page_url="https://the-internet.herokuapp.com/",
                )
            )
            exploration.discovered_routes.append(f"/example_{idx}")

        raw_size = len(
            json.dumps(
                exploration.model_dump(exclude={"run_id", "duration_seconds"}, exclude_none=True),
                indent=2,
                ensure_ascii=False,
            )
        )
        compacted = _compact_exploration_for_prompt(exploration, "homepage + login, checkboxes")
        prompt = _build_exploration_prompt(exploration, "homepage + login, checkboxes")

        # Prompt must be substantially smaller than raw pretty JSON
        self.assertLess(len(prompt), raw_size * 0.65)
        # Redundant top-level duplicates already present in pages must be omitted
        self.assertNotIn("buttons", compacted)
        self.assertNotIn("forms", compacted)
        # Truncation count is reported honestly instead of silently dropping info
        self.assertGreater(compacted.get("additional_unvisited_links_count", 0), 0)
        # All inspected page URLs, headings, forms, fields, buttons, and interactive elements remain
        for page_url in (
            "https://the-internet.herokuapp.com/",
            "https://the-internet.herokuapp.com/login",
            "https://the-internet.herokuapp.com/checkboxes",
        ):
            self.assertIn(page_url, prompt)
        for required_evidence in ("Welcome to the-internet", "Login Form", "username", "password", "checkbox 1"):
            self.assertIn(required_evidence, prompt)

    def test_upstream_gemini_504_deadline_exceeded_preserved_as_504(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login")

        deadline_err = _mock_genai_client(
            side_effect=genai_errors.ServerError(
                504,
                {
                    "error": {
                        "code": 504,
                        "message": "Deadline expired before operation could complete.",
                        "status": "DEADLINE_EXCEEDED",
                    }
                },
            )
        )
        with patch("app.services.gemini.genai.Client", return_value=deadline_err):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 504)
        self.assertIn("timed out", resp.json()["detail"].lower())
        self.assertEqual(store.get("exp_cc4d12612bae438d").exploration_id, "exp_cc4d12612bae438d")

    def test_gemini_descriptive_categories_and_bounds_normalized_to_test_plan(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login, checkboxes")

        payload = {
            "summary": "Proposed grounded test plan for the-internet. " + ("Details. " * 140),
            "test_cases": [
                {
                    "test_id": "1",
                    "title": "Verify homepage main heading and rendering",
                    "description": "Confirm the homepage renders the Welcome to the-internet heading.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "Page rendering and headings",
                    "priority": "high",
                    "preconditions": [],
                    "steps": ["Open https://the-internet.herokuapp.com/", "Inspect the main heading."],
                    "expected_result": "The heading Welcome to the-internet is visible.",
                    "locator_hints": ["h1:has-text('Welcome to the-internet')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Assert the heading text matches.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-002",
                    "title": "Verify login form fields and attributes",
                    "description": "Check username and password inputs and Login button on the login page.",
                    "page_url": "https://the-internet.herokuapp.com/login",
                    "category": "Form field visibility and required attributes",
                    "priority": "P1",
                    "preconditions": [],
                    "steps": [f"Step {i}: inspect field" for i in range(1, 18)],
                    "expected_result": "Username, password inputs, and Login button are visible.",
                    "locator_hints": ["input[name='username']", "input[name='password']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["username", "password", "Login"],
                    "verification_instructions": "Verify fields. " + ("Check label alignment. " * 40),
                    "assumptions": [],
                },
                {
                    "test_id": "TC-003",
                    "title": "Verify Form Authentication link navigation",
                    "description": "Navigate from homepage to the login page using the observed link.",
                    "page_url": "https://the-internet.herokuapp.com/",
                    "category": "Internal navigation",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": ["Open homepage.", "Locate Form Authentication link."],
                    "expected_result": "Navigating opens /login.",
                    "locator_hints": ["a:has-text('Form Authentication')"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Form Authentication"],
                    "verification_instructions": "Verify URL changes to /login.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-004",
                    "title": "Verify checkbox default states on checkboxes page",
                    "description": "Verify initial checked/unchecked state of checkbox 1 and checkbox 2.",
                    "page_url": "https://the-internet.herokuapp.com/checkboxes",
                    "category": "Checkbox default states",
                    "priority": "medium",
                    "preconditions": [],
                    "steps": ["Open checkboxes page.", "Inspect checkbox 1 and checkbox 2."],
                    "expected_result": "Initial states match observed page state.",
                    "locator_hints": ["input[type='checkbox']"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["checkbox 1", "checkbox 2"],
                    "verification_instructions": "Check default checked attributes.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-005",
                    "title": "Verify basic accessibility observations and ungrounded review",
                    "description": "Verify accessibility landmarks while still rejecting ungrounded locators.",
                    "page_url": "https://the-internet.herokuapp.com/unvisited-fake",
                    "category": "Basic accessibility observations",
                    "priority": "low",
                    "preconditions": [],
                    "steps": ["Open page.", "Inspect headings and labels."],
                    "expected_result": "Landmarks are present.",
                    "locator_hints": ["#invented-secret-selector"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "manual_review_reason": "Extra note. " * 45,
                    "referenced_elements": ["Welcome to the-internet"],
                    "verification_instructions": "Check landmarks.",
                    "assumptions": [],
                },
                {
                    "test_id": "TC-006",
                    "title": "Verify dropdown options interaction",
                    "description": "Verify interactive dropdown option list behavior.",
                    "page_url": "https://the-internet.herokuapp.com/dropdown",
                    "category": "Dropdown options",
                    "priority": "normal",
                    "preconditions": [],
                    "steps": ["Open dropdown page.", "Inspect select options."],
                    "expected_result": "Options 1 and 2 are available.",
                    "locator_hints": ["select#dropdown"],
                    "execution_readiness": "deterministic_executable",
                    "manual_review_required": False,
                    "referenced_elements": ["Dropdown"],
                    "verification_instructions": "Check option list.",
                    "assumptions": [],
                },
            ],
        }

        mock_genai = _mock_genai_client(payload=payload)
        with patch("app.services.gemini.genai.Client", return_value=mock_genai):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        plan = body["test_plan"]
        self.assertLessEqual(len(plan["summary"]), 1000)

        cases = plan["test_cases"]
        self.assertEqual(len(cases), 6)
        self.assertEqual(
            [tc["category"] for tc in cases],
            ["ui", "forms", "navigation", "functional", "accessibility", "functional"],
        )
        self.assertEqual(cases[0]["test_id"], "TC-001")
        self.assertEqual(cases[1]["priority"], "high")
        self.assertEqual(len(cases[1]["steps"]), 15)
        self.assertLessEqual(len(cases[1]["verification_instructions"]), 600)
        self.assertEqual(cases[5]["priority"], "medium")
        for tc in cases:
            self.assertEqual(tc["verification_status"], "proposed")

        # Ungrounded page_url & selector must still fail grounding checks (never silently accepted)
        tc5 = cases[4]
        self.assertIsNone(tc5["page_url"])
        self.assertEqual(tc5["locator_hints"], [])
        self.assertEqual(tc5["execution_readiness"], "manual_review_required")
        self.assertTrue(tc5["manual_review_required"])
        self.assertLessEqual(len(tc5["manual_review_reason"]), 500)

    def test_gemini_incomplete_output_returns_sanitized_validation_details(self) -> None:
        exploration = self._real_shaped_exploration()
        exploration.exploration_id = "exp_cc4d12612bae438d"
        store = ExplorationStore(_ACTIVE_STORE_DIR)
        store.save(exploration, scope="homepage + login")

        incomplete_payload = {
            "summary": "Incomplete test plan missing required steps.",
            "test_cases": [
                {
                    "title": "Verify login form",
                    "description": "Missing steps array from malformed Gemini response.",
                    "category": "forms",
                    "priority": "high",
                    "expected_result": "Login form is visible.",
                }
            ],
        }
        mock_genai = _mock_genai_client(payload=incomplete_payload)
        with (
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
            self.assertLogs("app.services.gemini", level="ERROR") as captured_logs,
        ):
            resp = self.client.post(
                "/api/tests/generate-from-exploration",
                json={"exploration_id": "exp_cc4d12612bae438d"},
            )

        self.assertEqual(resp.status_code, 502)
        detail = resp.json()["detail"]
        self.assertIn("failed schema validation", detail.lower())
        self.assertIn("test_cases.0.steps", detail)
        self.assertIn("missing", detail)
        self.assertNotIn("test-gemini-secret-key", detail)
        combined_logs = "\n".join(captured_logs.output)
        self.assertIn("response_shape=", combined_logs)
        self.assertNotIn("test-gemini-secret-key", combined_logs)

    def test_url_only_generate_logs_operation_and_makes_no_target_network_calls(self) -> None:
        mock_genai = _mock_genai_client(payload=_sample_gemini_url_only_plan())
        with (
            patch(
                "app.schemas.test._resolve_hostname_addresses",
                side_effect=AssertionError("URL-only generation should not resolve target DNS"),
            ),
            patch(
                "app.services.tinyfish.httpx.AsyncClient",
                side_effect=AssertionError("URL-only generation should not call TinyFish"),
            ),
            patch(
                "app.main.inspect_exploration_dom",
                side_effect=AssertionError("URL-only generation should not run Playwright DOM inspection"),
            ),
            patch("app.services.gemini.genai.Client", return_value=mock_genai),
            self.assertLogs("app.services.gemini", level="INFO") as captured_logs,
        ):
            r_gen = self.client.post(
                "/api/tests/generate",
                json={"url": "https://example.com", "scope": "Core smoke navigation"},
            )

        self.assertEqual(r_gen.status_code, 200, r_gen.text)
        body = r_gen.json()
        self.assertNotIn("test_plan_id", body)
        plan = TestPlan.model_validate(body)
        self.assertFalse(plan.inspection_performed)
        self.assertIsNone(plan.exploration_id)
        self.assertTrue(all(tc.execution_readiness == "proposed_only" for tc in plan.test_cases))
        combined_logs = "\n".join(captured_logs.output)
        self.assertIn("operation=url_only_generate", combined_logs)

        # Verify JSON-fallback mode leaves test_plan_id=None on InspectAndGenerateResponse
        mock_http = _mock_httpx_async_client(
            response=httpx.Response(200, json=_sample_tinyfish_envelope())
        )
        mock_exp_genai = _mock_genai_client(payload=_sample_gemini_exploration_plan())
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_resolve),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.gemini.genai.Client", return_value=mock_exp_genai),
        ):
            r_combined = self.client.post(
                "/api/tests/inspect-and-generate",
                json={"url": "https://example.com", "scope": "Navigation and forms"},
            )
        self.assertEqual(r_combined.status_code, 200, r_combined.text)
        parsed = InspectAndGenerateResponse.model_validate(r_combined.json())
        self.assertTrue(parsed.success)
        self.assertIsNone(parsed.test_plan_id)


if __name__ == "__main__":
    unittest.main()
