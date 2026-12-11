"""Phase 4.5.2 tests for the best-effort read-only Playwright DOM inspector."""

from __future__ import annotations

import asyncio
import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings, get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.exploration import (  # noqa: E402
    HeadingInfo,
    PageInfo,
    WebsiteExploration,
)
from app.services.dom_inspector import (  # noqa: E402
    _DOM_EXTRACT_JS,
    MAX_DOM_BUTTONS_PER_PAGE,
    MAX_DOM_CHECKBOXES_PER_PAGE,
    MAX_DOM_HEADINGS_PER_PAGE,
    inspect_exploration_dom,
)
from app.services.gemini import _compact_exploration_for_prompt  # noqa: E402
from app.services.step_grounding import build_evidence_index  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
PINNED_PUBLIC_IP = "93.184.216.34"


class _FakeRoute:
    def __init__(self, request: Any) -> None:
        self.request = request
        self.aborted: list[str | None] = []
        self.continued: bool = False

    async def abort(self, error_code: str | None = None) -> None:
        self.aborted.append(error_code)

    async def continue_(self) -> None:
        self.continued = True


class _FakeInspectorPage:
    def __init__(
        self,
        page_configs: dict[str, dict[str, Any]],
        *,
        order_log: list[str] | None = None,
    ) -> None:
        self.url: str = "about:blank"
        self.main_frame = object()
        self._page_configs = page_configs
        self._order_log = order_log if order_log is not None else []
        self._listeners: dict[str, list[Any]] = {}
        self.timeout_ms: int = 8000
        self.closed: bool = False

    def set_default_timeout(self, timeout_ms: int) -> None:
        self.timeout_ms = timeout_ms

    def on(self, event: str, handler: Any) -> None:
        self._listeners.setdefault(event, []).append(handler)

    async def close(self) -> None:
        self.closed = True

    async def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 8000):
        del wait_until, timeout
        self._order_log.append(f"goto:{url}")
        cfg = self._page_configs.get(url)
        if cfg is None:
            self.url = url
            resp = SimpleNamespace(status=404, url=url, headers={}, request=SimpleNamespace(resource_type="document"))
            resp.server_addr = AsyncMock(return_value={"ipAddress": PINNED_PUBLIC_IP, "port": 443})
            return resp

        if cfg.get("raise_exc") is not None:
            raise cfg["raise_exc"]

        # Simulate intercepted outgoing subresources/navigations BEFORE final load
        for sim_req in cfg.get("simulated_requests", []):
            route_handler = cfg.get("_route_handler")
            if route_handler is not None:
                req_obj = SimpleNamespace(
                    url=sim_req["url"],
                    method=sim_req.get("method", "GET"),
                    resource_type=sim_req.get("resource_type", "script"),
                    frame=sim_req.get("frame", self.main_frame),
                    redirected_from=sim_req.get("redirected_from"),
                )
                fake_route = _FakeRoute(req_obj)
                await route_handler(fake_route)
                if "expected_abort" in sim_req:
                    assert bool(fake_route.aborted) == sim_req["expected_abort"], (
                        f"Unexpected route decision for {sim_req}: aborted={fake_route.aborted}"
                    )
                if "expected_continue" in sim_req:
                    assert fake_route.continued == sim_req["expected_continue"], (
                        f"Unexpected continue decision for {sim_req}: continued={fake_route.continued}"
                    )

        # Simulate popup / download / dialog / response events if configured
        for evt_name, payload in cfg.get("events", []):
            for cb in self._listeners.get(evt_name, []):
                cb(payload)
            await asyncio.sleep(0)

        self.url = cfg.get("final_url", url)
        resp_ip = cfg.get("server_ip", _SENTINEL_UNSET)
        resp = SimpleNamespace(
            status=cfg.get("status", 200),
            url=self.url,
            headers=cfg.get("headers", {}),
            request=SimpleNamespace(resource_type="document"),
        )
        if resp_ip is _SENTINEL_UNSET:
            resp.server_addr = AsyncMock(return_value={"ipAddress": PINNED_PUBLIC_IP, "port": 443})
        elif resp_ip is _NO_SERVER_ADDR_ATTR:
            pass
        else:
            resp.server_addr = AsyncMock(return_value=resp_ip)
        return resp

    async def evaluate(self, script: str, limits: dict[str, int]) -> dict[str, Any]:
        self._order_log.append(f"evaluate:{self.url}")
        assert script == _DOM_EXTRACT_JS
        cfg = self._page_configs[self.url]
        dom_payload = cfg.get("dom", {})
        # Apply same per-category caps just like browser evaluation does
        return {
            "title": dom_payload.get("title"),
            "headings": (dom_payload.get("headings") or [])[: limits["headings"]],
            "checkboxes": (dom_payload.get("checkboxes") or [])[: limits["checkboxes"]],
            "forms": (dom_payload.get("forms") or [])[: limits["forms"]],
            "inputs": (dom_payload.get("inputs") or [])[: limits["inputs"]],
            "buttons": (dom_payload.get("buttons") or [])[: limits["buttons"]],
            "links": (dom_payload.get("links") or [])[: limits["links"]],
        }


_SENTINEL_UNSET = object()
_NO_SERVER_ADDR_ATTR = object()


def _mock_playwright_for_inspector(
    page_configs: dict[str, dict[str, Any]],
    *,
    launch_error: Exception | None = None,
):
    order_log: list[str] = []
    launch_kwargs_list: list[dict[str, Any]] = []
    context_kwargs_list: list[dict[str, Any]] = []
    created_pages: list[_FakeInspectorPage] = []

    async def _launch(**kwargs: Any):
        launch_kwargs_list.append(kwargs)
        if launch_error is not None:
            raise launch_error

        async def _new_context(**ctx_kwargs: Any):
            context_kwargs_list.append(ctx_kwargs)
            ctx_listeners: dict[str, list[Any]] = {}
            route_handler_ref: dict[str, Any] = {"fn": None}

            async def _route(pattern: str, handler: Any) -> None:
                order_log.append(f"route:{pattern}")
                route_handler_ref["fn"] = handler
                for cfg in page_configs.values():
                    cfg["_route_handler"] = handler

            async def _route_ws(pattern: str, _handler: Any) -> None:
                order_log.append(f"route_ws:{pattern}")

            async def _new_page() -> _FakeInspectorPage:
                order_log.append("new_page")
                page = _FakeInspectorPage(page_configs, order_log=order_log)
                created_pages.append(page)
                # Trigger context 'page' event for extra popup simulation if requested later
                page._ctx_listeners = ctx_listeners
                return page

            ctx = MagicMock()
            ctx.route = AsyncMock(side_effect=_route)
            ctx.route_web_socket = AsyncMock(side_effect=_route_ws)
            ctx.new_page = AsyncMock(side_effect=_new_page)
            ctx.close = AsyncMock(return_value=None)
            ctx.on = lambda evt, fn: ctx_listeners.setdefault(evt, []).append(fn)
            return ctx

        browser = MagicMock()
        browser.new_context = AsyncMock(side_effect=_new_context)
        browser.close = AsyncMock(return_value=None)
        return browser

    pw_obj = MagicMock()
    pw_obj.chromium.launch = AsyncMock(side_effect=_launch)
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=pw_obj)
    cm.__aexit__ = AsyncMock(return_value=None)
    return cm, order_log, launch_kwargs_list, context_kwargs_list, created_pages


def _public_dns_addrs(hostname: str, _port: int) -> list[str]:
    if hostname in {"localhost", "internal.local", "blocked.internal"}:
        return ["127.0.0.1"]
    return [PINNED_PUBLIC_IP]


class Phase452DomInspectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._base = Path(self._temp_dir.name)
        self.settings = Settings(
            gemini_api_key="test-gemini-key",
            tinyfish_api_key="test-tinyfish-key",
            max_explored_pages=3,
            exploration_store_dir=self._base / "explorations",
            test_plan_store_dir=self._base / "test_plans",
            execution_artifacts_dir=self._base / "executions",
            playwright_headless=True,
            playwright_timeout_ms=5000,
            playwright_dom_inspection_enabled=True,
            dom_inspection_page_timeout_ms=4000,
            dom_inspection_total_timeout_seconds=15.0,
        )

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self._temp_dir.cleanup()

    def test_01_route_guard_blocks_channels_methods_cross_origin_ssrf_and_tracks_partial(self) -> None:
        exp = WebsiteExploration(
            exploration_id="exp_452_01",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    headings=["Wrong TinyFish Heading"],
                    heading_items=[HeadingInfo(text="Wrong TinyFish Heading", tag="h3", tag_evidence="provider_reported")],
                )
            ],
        )
        other_frame = object()
        page_configs = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "simulated_requests": [
                    {"url": "https://the-internet.herokuapp.com/api/data", "resource_type": "fetch", "method": "GET", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/xhr", "resource_type": "xhr", "method": "GET", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/ws", "resource_type": "websocket", "method": "GET", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/events", "resource_type": "eventsource", "method": "GET", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/track", "resource_type": "beacon", "method": "POST", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/frame", "resource_type": "document", "frame": other_frame, "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/app.js", "resource_type": "script", "method": "POST", "expected_abort": True},
                    {"url": "https://cdn.evil.example/evil.js", "resource_type": "script", "method": "GET", "expected_abort": True},
                    {"url": "http://127.0.0.1/secret.css", "resource_type": "stylesheet", "method": "GET", "expected_abort": True},
                    {"url": "https://the-internet.herokuapp.com/unapproved-next", "resource_type": "document", "method": "GET", "expected_abort": True},
                    # Permitted same-origin GET static resources & exact target document
                    {"url": "https://the-internet.herokuapp.com/", "resource_type": "document", "method": "GET", "expected_continue": True},
                    {"url": "https://the-internet.herokuapp.com/css/app.css", "resource_type": "stylesheet", "method": "GET", "expected_continue": True},
                    {"url": "https://the-internet.herokuapp.com/js/app.js", "resource_type": "script", "method": "GET", "expected_continue": True},
                    {"url": "https://the-internet.herokuapp.com/img/logo.png", "resource_type": "image", "method": "HEAD", "expected_continue": True},
                    {"url": "https://the-internet.herokuapp.com/fonts/font.woff2", "resource_type": "font", "method": "GET", "expected_continue": True},
                ],
                "dom": {
                    "title": "The Internet",
                    "headings": [{"text": "Welcome to the-internet", "tag": "h1"}],
                    "checkboxes": [],
                    "forms": [],
                    "inputs": [{"tag": "input", "name": "filter", "type": None, "placeholder": "Filter...", "required": False, "disabled": False, "visible": True}],
                    "buttons": [],
                    "links": [{"text": "Checkboxes", "href": "/checkboxes"}],
                },
            }
        }
        cm, order_log, launch_kwargs, context_kwargs, _ = _mock_playwright_for_inspector(page_configs)
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            enriched = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        # Verify route and WebSocket interception registered BEFORE new_page() and goto()
        self.assertLess(order_log.index("route:**/*"), order_log.index("new_page"))
        self.assertLess(order_log.index("route_ws:**/*"), order_log.index("new_page"))
        self.assertLess(order_log.index("new_page"), order_log.index("goto:https://the-internet.herokuapp.com/"))

        # Verify Chromium DNS pinning and secure context options
        self.assertEqual(
            launch_kwargs[0]["args"],
            [f"--host-resolver-rules=MAP the-internet.herokuapp.com {PINNED_PUBLIC_IP}, MAP * ~NOTFOUND"],
        )
        self.assertEqual(context_kwargs[0]["accept_downloads"], False)
        self.assertEqual(context_kwargs[0]["service_workers"], "block")
        self.assertEqual(context_kwargs[0]["ignore_https_errors"], False)
        self.assertEqual(context_kwargs[0]["permissions"], [])

        # Because simulated_requests included blocked requests AND an unapproved document navigation
        # triggered policy_violation, test unapproved navigation separately from non-document blocked requests:
        page = enriched.pages[0]
        self.assertEqual(page.dom_inspection_status, "blocked")
        self.assertGreaterEqual(page.dom_blocked_requests_count, 10)
        self.assertIn("fetch:blocked_channel", page.dom_blocked_resources)
        self.assertIn("xhr:blocked_channel", page.dom_blocked_resources)
        self.assertIn("websocket:blocked_channel", page.dom_blocked_resources)
        self.assertIn("eventsource:blocked_channel", page.dom_blocked_resources)
        self.assertIn("beacon:blocked_channel", page.dom_blocked_resources)
        self.assertIn("script:cross_origin", page.dom_blocked_resources)

        # Now without unapproved document navigation, blocked fetch/cross-origin still completes as 'partial'
        page_configs["https://the-internet.herokuapp.com/"]["simulated_requests"] = [
            {"url": "https://the-internet.herokuapp.com/api/metrics", "resource_type": "fetch", "method": "GET", "expected_abort": True},
            {"url": "https://cdn.evil.example/analytics.js", "resource_type": "script", "method": "GET", "expected_abort": True},
        ]
        cm2, *_ = _mock_playwright_for_inspector(page_configs)
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm2),
        ):
            partial_exp = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        p0 = partial_exp.pages[0]
        self.assertEqual(p0.dom_inspection_status, "partial")
        self.assertEqual(p0.dom_blocked_requests_count, 2)
        self.assertEqual(p0.dom_server_ip, PINNED_PUBLIC_IP)
        self.assertEqual(p0.heading_items[0].text, "Welcome to the-internet")
        self.assertEqual(p0.heading_items[0].tag, "h1")
        self.assertEqual(p0.heading_items[0].tag_evidence, "explicit_dom")
        self.assertEqual(len(p0.inputs), 1)
        self.assertEqual(p0.inputs[0].name, "filter")
        self.assertEqual(p0.inputs[0].name_evidence, "explicit_dom")
        self.assertIsNone(p0.inputs[0].type)
        self.assertEqual(p0.inputs[0].type_evidence, "unknown")

    def test_02_fail_closed_on_unpinned_missing_or_disallowed_server_addr(self) -> None:
        exp = WebsiteExploration(
            exploration_id="exp_452_02",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    headings=["TinyFish Kept"],
                    heading_items=[HeadingInfo(text="TinyFish Kept", tag="h2", tag_evidence="provider_reported")],
                )
            ],
        )

        for bad_ip in ({"ipAddress": "127.0.0.1", "port": 443}, {"ipAddress": "198.51.100.99", "port": 443}, None, _NO_SERVER_ADDR_ATTR):
            page_configs = {
                "https://the-internet.herokuapp.com/": {
                    "status": 200,
                    "server_ip": bad_ip,
                    "dom": {
                        "title": "Should Be Discarded",
                        "headings": [{"text": "Real Heading", "tag": "h1"}],
                    },
                }
            }
            cm, *_ = _mock_playwright_for_inspector(page_configs)
            with (
                patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
                patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
                patch("app.services.dom_inspector.async_playwright", return_value=cm),
            ):
                res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))
            p0 = res.pages[0]
            self.assertEqual(p0.dom_inspection_status, "blocked")
            self.assertEqual(p0.headings, ["TinyFish Kept"])
            self.assertEqual(p0.heading_items[0].tag_evidence, "provider_reported")

    def test_03_approved_pages_deduped_and_discovered_routes_never_visited(self) -> None:
        exp = WebsiteExploration(
            exploration_id="exp_452_03",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            discovered_routes=["/secret-admin", "/checkboxes", "/login"],
            pages=[
                PageInfo(url="https://the-internet.herokuapp.com/checkboxes"),
                PageInfo(url="https://the-internet.herokuapp.com/checkboxes/"),  # duplicate normalized URL
                PageInfo(url="https://evil.example/phish"),  # cross-origin -> blocked
                PageInfo(url="https://the-internet.herokuapp.com/login"),
                PageInfo(url="https://the-internet.herokuapp.com/inputs"),  # exceeds max_explored_pages=3 -> skipped
            ],
        )
        page_configs = {
            "https://the-internet.herokuapp.com/": {"status": 200, "dom": {"headings": [{"text": "Home", "tag": "h1"}]}},
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "dom": {
                    "headings": [{"text": "Checkboxes", "tag": "h3"}],
                    "checkboxes": [
                        {"tag": "input", "order": 1, "label": "checkbox 1", "checked": False},
                        {"tag": "input", "order": 2, "label": "checkbox 2", "checked": True},
                    ],
                },
            },
            "https://the-internet.herokuapp.com/login": {
                "status": 200,
                "dom": {
                    "headings": [{"text": "Login Page", "tag": "h2"}],
                    "forms": [
                        {
                            "form_name": "login",
                            "form_id": "login",
                            "fields": [
                                {"tag": "input", "name": "username", "type": "text", "placeholder": None, "required": False, "disabled": False, "visible": True},
                                {"tag": "input", "name": "password", "type": "password", "placeholder": None, "required": False, "disabled": False, "visible": True},
                            ],
                            "submit_button_label": "Login",
                            "submit_button_tag": "button",
                            "submit_button_type": "submit",
                        }
                    ],
                    "buttons": [{"text": "Login", "tag": "button", "button_type": "submit", "element_type": "button", "form_name": "login"}],
                },
            },
        }
        cm, order_log, *_ = _mock_playwright_for_inspector(page_configs)
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        gotos = [entry for entry in order_log if entry.startswith("goto:")]
        self.assertEqual(
            gotos,
            [
                "goto:https://the-internet.herokuapp.com/",
                "goto:https://the-internet.herokuapp.com/checkboxes",
                "goto:https://the-internet.herokuapp.com/login",
            ],
        )
        self.assertNotIn("goto:https://the-internet.herokuapp.com/secret-admin", gotos)
        by_url = {p.url: p for p in res.pages}
        self.assertEqual(by_url["https://the-internet.herokuapp.com/checkboxes"].dom_inspection_status, "completed")
        self.assertEqual(by_url["https://the-internet.herokuapp.com/checkboxes"].dom_blocked_requests_count, 0)
        self.assertEqual(by_url["https://the-internet.herokuapp.com/login"].dom_inspection_status, "completed")
        self.assertEqual(by_url["https://evil.example/phish"].dom_inspection_status, "blocked")
        self.assertEqual(by_url["https://the-internet.herokuapp.com/inputs"].dom_inspection_status, "skipped")

        # Verify standalone inputs & forms index cleanly into evidence index and Gemini prompt compaction
        cb_page = by_url["https://the-internet.herokuapp.com/checkboxes"]
        self.assertEqual(cb_page.checkbox_items[0].checked_evidence, "explicit_dom")
        self.assertEqual(cb_page.checkbox_items[0].order_evidence, "explicit_dom")
        self.assertFalse(cb_page.checkbox_items[0].checked)
        self.assertTrue(cb_page.checkbox_items[1].checked)

    def test_04_redirect_popup_and_download_guards_discard_dom_cleanly(self) -> None:
        exp = WebsiteExploration(
            exploration_id="exp_452_04",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[PageInfo(url="https://the-internet.herokuapp.com/")],
        )
        mock_download = MagicMock()
        mock_download.cancel = AsyncMock(return_value=None)
        mock_popup = MagicMock()
        mock_popup.close = AsyncMock(return_value=None)
        mock_dialog = MagicMock()
        mock_dialog.dismiss = AsyncMock(return_value=None)

        redirect_resp = SimpleNamespace(
            status=302,
            url="https://the-internet.herokuapp.com/",
            headers={"location": "https://evil.example/landing"},
            request=SimpleNamespace(resource_type="document"),
            server_addr=AsyncMock(return_value={"ipAddress": PINNED_PUBLIC_IP, "port": 443}),
        )

        page_configs = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "events": [
                    ("response", redirect_resp),
                    ("download", mock_download),
                    ("popup", mock_popup),
                    ("dialog", mock_dialog),
                ],
                "dom": {"headings": [{"text": "Untrusted", "tag": "h1"}]},
            }
        }
        cm, *_ = _mock_playwright_for_inspector(page_configs)
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        mock_download.cancel.assert_awaited_once()
        mock_popup.close.assert_awaited_once()
        mock_dialog.dismiss.assert_awaited_once()
        self.assertEqual(res.pages[0].dom_inspection_status, "blocked")
        self.assertEqual(res.pages[0].headings, [])

    def test_05_js_extractor_never_reads_values_or_storage_and_caps_apply(self) -> None:
        for forbidden_token in ("document.cookie", "localStorage", "sessionStorage", ".value"):
            self.assertNotIn(forbidden_token, _DOM_EXTRACT_JS)

        exp = WebsiteExploration(
            exploration_id="exp_452_05",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[PageInfo(url="https://the-internet.herokuapp.com/")],
        )
        many_headings = [{"text": f"Heading {i}", "tag": "h2"} for i in range(120)]
        many_buttons = [{"text": f"Btn {i}", "tag": "button", "button_type": "button"} for i in range(90)]
        many_checkboxes = [{"tag": "input", "order": i + 1, "checked": False} for i in range(80)]
        page_configs = {
            "https://the-internet.herokuapp.com/": {
                "status": 200,
                "dom": {
                    "headings": many_headings,
                    "buttons": many_buttons,
                    "checkboxes": many_checkboxes,
                    "inputs": [{"tag": "input", "name": "standalone_q", "type": None, "required": False, "disabled": False, "visible": True}],
                },
            }
        }
        cm, *_ = _mock_playwright_for_inspector(page_configs)
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        p0 = res.pages[0]
        self.assertEqual(len(p0.heading_items), MAX_DOM_HEADINGS_PER_PAGE)
        self.assertEqual(len(p0.buttons), MAX_DOM_BUTTONS_PER_PAGE)
        self.assertEqual(len(p0.checkbox_items), MAX_DOM_CHECKBOXES_PER_PAGE)

        # Confirm standalone PageInfo.inputs are indexed cleanly for grounding and Gemini prompt
        _, exact_lower, tokens = build_evidence_index(res)
        self.assertIn("standalone_q", exact_lower)
        self.assertIn("standalone_q", tokens)
        compact = _compact_exploration_for_prompt(res, "search")
        self.assertEqual(compact["pages"][0]["inputs"][0]["name"], "standalone_q")

    def test_06_browser_launch_failure_and_legacy_json_compatibility(self) -> None:
        exp = WebsiteExploration(
            exploration_id="exp_452_06",
            url="https://the-internet.herokuapp.com/",
            status="completed",
            inspection_performed=True,
            pages=[
                PageInfo(
                    url="https://the-internet.herokuapp.com/",
                    headings=["Welcome"],
                    heading_items=[HeadingInfo(text="Welcome", tag="h1", tag_evidence="provider_reported")],
                )
            ],
        )
        cm, *_ = _mock_playwright_for_inspector({}, launch_error=NotImplementedError("no subprocess"))
        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))

        # Original TinyFish exploration preserved cleanly
        self.assertEqual(res.pages[0].dom_inspection_status, "failed")
        self.assertEqual(res.pages[0].headings, ["Welcome"])
        self.assertEqual(res.pages[0].heading_items[0].tag_evidence, "provider_reported")

        # Legacy JSON file loads cleanly with default values for new Phase 4.5.2 fields
        legacy_path = BACKEND_DIR / "data" / "explorations" / "exp_cc4d12612bae438d.json"
        if legacy_path.is_file():
            raw = json.loads(legacy_path.read_text(encoding="utf-8"))
            loaded = WebsiteExploration.model_validate(raw["exploration"])
            self.assertEqual(loaded.pages[0].dom_inspection_status, "not_run")
            self.assertEqual(loaded.pages[0].dom_blocked_requests_count, 0)
            self.assertEqual(loaded.pages[0].inputs, [])

    def test_07_api_run_exploration_integrates_dom_inspector_without_discarding_tinyfish(self) -> None:
        app.dependency_overrides[get_settings] = lambda: self.settings
        client = TestClient(app)

        tinyfish_envelope = {
            "run_id": "run_452_api",
            "status": "COMPLETED",
            "num_of_steps": 4,
            "result": {
                "target_accessible": True,
                "title": "The Internet",
                "exploration_summary": "Visited /checkboxes",
                "pages": [
                    {
                        "url": "https://the-internet.herokuapp.com/checkboxes",
                        "title": "The Internet",
                        "headings": ["Checkboxes"],
                        "heading_items": [{"text": "Checkboxes", "tag": "h1", "tag_evidence": "explicit_dom"}],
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
                "discovered_routes": ["/checkboxes"],
            },
        }
        mock_http = MagicMock()
        mock_http.post = AsyncMock(return_value=httpx.Response(200, json=tinyfish_envelope))
        mock_http.__aenter__ = AsyncMock(return_value=mock_http)
        mock_http.__aexit__ = AsyncMock(return_value=None)

        page_configs = {
            "https://the-internet.herokuapp.com/": {"status": 200, "dom": {"headings": [{"text": "Welcome to the-internet", "tag": "h1"}]}},
            "https://the-internet.herokuapp.com/checkboxes": {
                "status": 200,
                "dom": {
                    "headings": [{"text": "Checkboxes", "tag": "h3"}],
                    "checkboxes": [{"tag": "input", "order": 1, "checked": False}],
                },
            },
        }
        cm, *_ = _mock_playwright_for_inspector(page_configs)

        with (
            patch("app.schemas.test._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=_public_dns_addrs),
            patch("app.services.tinyfish.httpx.AsyncClient", return_value=mock_http),
            patch("app.services.dom_inspector.async_playwright", return_value=cm),
        ):
            resp = client.post(
                "/api/explorations/run",
                json={"url": "https://the-internet.herokuapp.com/", "scope": "Checkboxes"},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        cb_page = next(p for p in data["pages"] if p["url"].endswith("/checkboxes"))
        self.assertEqual(cb_page["heading_items"][0]["tag"], "h3")
        self.assertEqual(cb_page["heading_items"][0]["tag_evidence"], "explicit_dom")
        self.assertEqual(cb_page["dom_inspection_status"], "completed")

    def test_08_real_chromium_blocks_websocket_and_redirects_before_dispatch(self) -> None:
        """Real Playwright/Chromium test proving WebSockets and 3xx redirects are blocked before hitting server."""
        server_hits: list[str] = []

        class _AuditHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server_hits.append(self.path)
                if self.path == "/redir":
                    self.send_response(302)
                    self.send_header("Location", "/unapproved-target")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if self.path == "/ws-live":
                    self.send_response(400)
                    self.end_headers()
                    return
                body = (
                    b"<html><body><h1>Audit Page</h1>"
                    b"<script>window.__wsState='pending';"
                    b"try{const ws=new WebSocket('ws://'+location.host+'/ws-live');"
                    b"ws.onclose=e=>{window.__wsState='closed:'+e.code};"
                    b"ws.onopen=()=>{window.__wsState='open'};}catch(e){window.__wsState='err';}"
                    b"</script></body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _AuditHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        port = srv.server_address[1]

        try:
            with (
                patch("app.schemas.test._is_disallowed_ip", return_value=False),
                patch("app.services.dom_inspector._is_disallowed_ip", return_value=False),
                patch("app.schemas.test._resolve_hostname_addresses", side_effect=lambda _h, _p: ["127.0.0.1"]),
                patch("app.services.dom_inspector._resolve_hostname_addresses", side_effect=lambda _h, _p: ["127.0.0.1"]),
            ):
                root_url = f"http://pinned.example:{port}/"
                redir_url = f"http://pinned.example:{port}/redir"
                exp = WebsiteExploration(
                    exploration_id="exp_452_08_real_pw",
                    url=root_url,
                    status="completed",
                    inspection_performed=True,
                    pages=[
                        PageInfo(url=root_url),
                        PageInfo(url=redir_url),
                    ],
                )
                if sys.platform == "win32" and hasattr(asyncio, "ProactorEventLoop"):
                    res = asyncio.run(
                        inspect_exploration_dom(exp, settings=self.settings),
                        loop_factory=asyncio.ProactorEventLoop,
                    )
                else:
                    res = asyncio.run(inspect_exploration_dom(exp, settings=self.settings))
        finally:
            srv.shutdown()
            srv.server_close()

        by_url = {p.url: p for p in res.pages}
        # 1. WebSocket connection blocked before touching server; DOM extracted as partial with verified IP
        ws_page = by_url[root_url]
        self.assertEqual(ws_page.dom_inspection_status, "partial")
        self.assertEqual(ws_page.dom_server_ip, "127.0.0.1")
        self.assertIn("websocket:blocked_channel", ws_page.dom_blocked_resources)
        self.assertEqual(ws_page.heading_items[0].text, "Audit Page")
        self.assertEqual(ws_page.heading_items[0].tag_evidence, "explicit_dom")
        self.assertNotIn("/ws-live", server_hits)

        # 2. 302 redirect intercepted before /unapproved-target was ever requested from server
        redir_page = by_url[redir_url]
        self.assertEqual(redir_page.dom_inspection_status, "blocked")
        self.assertNotIn("/unapproved-target", server_hits)
        self.assertEqual(redir_page.heading_items, [])


if __name__ == "__main__":
    unittest.main()
