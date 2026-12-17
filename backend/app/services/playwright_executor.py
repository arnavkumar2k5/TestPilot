"""Deterministic, read-only Playwright execution engine for Phase 4."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from uuid import uuid4

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright.async_api import async_playwright

from app.config import Settings, get_settings
from app.runtime import event_loop_supports_subprocesses, get_event_loop_diagnostics
from app.schemas.exploration import WebsiteExploration
from app.schemas.test import (
    ExecutionStatus,
    ExecutionSummary,
    FailureClassification,
    FailureOrigin,
    StepErrorCategory,
    TestCase,
    TestExecutionResult,
    TestPlan,
    TestStepResult,
    VerificationStatus,
    validate_public_http_url,
    verify_public_dns_resolution,
)
from app.services.exploration_store import validate_exploration_id
from app.services.step_grounding import (
    CompiledAction as _CompiledAction,
    build_evidence_index as _build_evidence_index,
    build_same_origin_href_variants as _build_same_origin_href_variants,
    compile_test_case_steps as _compile_test_case_steps,
    extract_required_assertions as _extract_required_assertions,
    find_missing_or_unverified_assertions as _find_missing_or_unverified_assertions,
    normalized_url_key as _normalized_url_key,
    same_origin as _same_origin,
    validate_field_attribute_evidence as _validate_field_attribute_evidence,
)
from app.services.test_plan_store import TestPlanStore

logger = logging.getLogger(__name__)


def _sanitize_test_id_for_filename(test_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", test_id.strip()).strip("_")
    return cleaned or "test_case"


async def _capture_failure_screenshot(
    page: Any,
    *,
    artifacts_dir: Path,
    exploration_id: str,
    execution_id: str,
    test_id: str,
) -> tuple[str | None, str | None]:
    """Capture a full-page diagnostic screenshot and return (path, error_message)."""
    if page is None:
        return None, "Screenshot capture skipped: browser page unavailable."
    try:
        validated_exp = validate_exploration_id(exploration_id)
        validated_exec = validate_exploration_id(execution_id)
        base_root = artifacts_dir.resolve()
        screenshot_dir = (base_root / validated_exp / validated_exec).resolve()
        if base_root != screenshot_dir and base_root not in screenshot_dir.parents:
            raise ValueError("Resolved screenshot directory escaped artifacts root.")
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        safe_name = f"{_sanitize_test_id_for_filename(test_id)}.png"
        screenshot_file = (screenshot_dir / safe_name).resolve()
        if screenshot_dir not in screenshot_file.parents:
            raise ValueError("Resolved screenshot path escaped execution artifact directory.")
        await page.screenshot(path=str(screenshot_file), full_page=True)
        return str(screenshot_file), None
    except Exception as exc:
        err_msg = f"Screenshot capture failed ({type(exc).__name__}): {str(exc)[:300]}".strip()
        logger.warning(
            "Failed to capture diagnostic screenshot for test_id=%s execution_id=%s: %s (%s)",
            test_id,
            execution_id,
            type(exc).__name__,
            str(exc)[:200],
        )
        return None, err_msg


def _is_selector_or_runtime_error(exc: PlaywrightError) -> bool:
    msg = str(exc).lower()
    automation_markers = (
        "selector",
        "syntax",
        "unexpected token",
        "parsing",
        "browser has been closed",
        "target closed",
        "context closed",
        "target page, context or browser has been closed",
        "executable doesn't exist",
    )
    return any(marker in msg for marker in automation_markers)


async def _run_single_compiled_step(
    page: Any,
    step: _CompiledAction,
    *,
    timeout_ms: int,
    inspected_urls: dict[str, str],
    exploration_root_url: str,
) -> TestStepResult:
    started = time.monotonic()

    if step.action == "blocked_safety":
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action="blocked_safety",
            target=step.target,
            status="blocked",
            expected="Read-only deterministic action only",
            actual="Blocked before execution",
            duration_ms=0.0,
            error=step.block_reason,
            error_category="safety_blocked",
        )

    if step.action == "blocked_ambiguous":
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action="blocked",
            target=step.target,
            status="blocked",
            expected="Unambiguous grounded deterministic step",
            actual="Blocked due to ambiguity or unsupported instruction",
            duration_ms=0.0,
            error=step.block_reason,
            error_category=step.error_category or "ambiguous_element",
        )

    try:
        if step.action == "navigate":
            target_url = step.expected_url or step.target or ""
            validate_public_http_url(target_url)
            await verify_public_dns_resolution(target_url)
            response = await page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            http_status = getattr(response, "status", None) if response is not None else None
            if response is None or (isinstance(http_status, int) and http_status >= 400):
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="navigate",
                    target=target_url,
                    status="failed",
                    expected=step.expected,
                    actual=f"HTTP {http_status}" if http_status is not None else "No HTTP response received",
                    duration_ms=elapsed_ms,
                    error=f"Target page returned unsuccessful HTTP status {http_status}.",
                    error_category="website_failure",
                )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="navigate",
                target=target_url,
                status="passed",
                expected=step.expected,
                actual=f"Loaded {page.url} (HTTP {http_status})",
                duration_ms=elapsed_ms,
            )

        if step.action == "navigate_link":
            selector = step.target or ""
            locator = page.locator(selector)
            count = await locator.count()
            if count == 0:
                for alt_selector in _build_same_origin_href_variants(
                    selector,
                    current_page_url=page.url,
                    expected_url=step.expected_url,
                ):
                    alt_locator = page.locator(alt_selector)
                    alt_count = await alt_locator.count()
                    if alt_count > 0:
                        selector = alt_selector
                        locator = alt_locator
                        count = alt_count
                        break
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if count == 0:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="navigate",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="0 matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Navigation link '{selector}' was not found on {page.url}.",
                    error_category="website_failure",
                )
            if count > 1:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="navigate",
                    target=selector,
                    status="blocked",
                    expected="Unique navigation link match",
                    actual=f"{count} matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Link locator '{selector}' matched {count} elements; ambiguous target blocked.",
                    error_category="ambiguous_element",
                )
            if not await locator.is_visible():
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="navigate",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="Link element exists but is hidden",
                    duration_ms=elapsed_ms,
                    error=f"Navigation link '{selector}' is not visible.",
                    error_category="website_failure",
                )
            href = await locator.get_attribute("href")
            if href:
                resolved_href = urljoin(page.url, href)
                if not _same_origin(resolved_href, exploration_root_url):
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="navigate",
                        target=selector,
                        status="blocked",
                        expected=step.expected,
                        actual=f"Link points outside approved origin to '{resolved_href}'",
                        duration_ms=elapsed_ms,
                        error=f"Blocked cross-origin link click targeting '{resolved_href}'.",
                        error_category="safety_blocked",
                    )
                if _normalized_url_key(resolved_href) not in inspected_urls:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="navigate",
                        target=selector,
                        status="blocked",
                        expected=step.expected,
                        actual=f"Link points to uninspected URL '{resolved_href}'",
                        duration_ms=elapsed_ms,
                        error=f"Blocked click on link targeting uninspected URL '{resolved_href}'.",
                        error_category="safety_blocked",
                    )
                validate_public_http_url(resolved_href)
                await verify_public_dns_resolution(resolved_href)
            await locator.click(timeout=timeout_ms)
            await page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            actual_key = _normalized_url_key(page.url)
            expected_key = _normalized_url_key(step.expected_url or "")
            if expected_key and actual_key != expected_key:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="navigate",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual=f"Navigated to {page.url}",
                    duration_ms=elapsed_ms,
                    error=f"Expected navigation to '{step.expected_url}', but landed on '{page.url}'.",
                    error_category="website_failure",
                )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="navigate",
                target=selector,
                status="passed",
                expected=step.expected,
                actual=f"Navigated via '{selector}' to {page.url}",
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_url":
            expected_url = step.expected_url or step.target or ""
            actual_url = str(page.url or "")
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if _normalized_url_key(actual_url) != _normalized_url_key(expected_url):
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_url",
                    target=expected_url,
                    status="failed",
                    expected=expected_url,
                    actual=actual_url,
                    duration_ms=elapsed_ms,
                    error=f"Expected URL '{expected_url}', got '{actual_url}'.",
                    error_category="website_failure",
                )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_url",
                target=expected_url,
                status="passed",
                expected=expected_url,
                actual=actual_url,
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_page_title":
            expected_title = step.expected_text or ""
            actual_title = await page.title()
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if actual_title != expected_title:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_page_title",
                    target="document.title",
                    status="failed",
                    expected=expected_title,
                    actual=actual_title,
                    duration_ms=elapsed_ms,
                    error=f"Expected page title '{expected_title}', got '{actual_title}'.",
                    error_category="website_failure",
                )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_page_title",
                target="document.title",
                status="passed",
                expected=expected_title,
                actual=actual_title,
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_heading_visible":
            selectors = [s for s in [step.target, *step.extra_targets] if s]
            observed_headings: list[str] = []
            for sel_idx, selector in enumerate(selectors):
                locator = page.locator(selector)
                count = await locator.count()
                elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                if count == 0:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_heading_visible",
                        target=selector,
                        status="failed",
                        expected=step.expected,
                        actual="0 matching elements",
                        duration_ms=elapsed_ms,
                        error=f"Heading locator '{selector}' matched 0 elements.",
                        error_category="website_failure",
                    )
                if count > 1:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_heading_visible",
                        target=selector,
                        status="blocked",
                        expected="Unique heading element",
                        actual=f"{count} matching elements",
                        duration_ms=elapsed_ms,
                        error=f"Heading locator '{selector}' matched {count} elements; ambiguous target blocked.",
                        error_category="ambiguous_element",
                    )
                visible = await locator.is_visible()
                actual_text = " ".join((await locator.inner_text() or "").split())
                elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                if not visible:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_heading_visible",
                        target=selector,
                        status="failed",
                        expected=step.expected,
                        actual="Heading present in DOM but hidden",
                        duration_ms=elapsed_ms,
                        error=f"Heading '{selector}' is not visible.",
                        error_category="website_failure",
                    )
                expected_text = (
                    step.expected_texts[sel_idx]
                    if sel_idx < len(step.expected_texts) and step.expected_texts[sel_idx]
                    else step.expected_text
                )
                if not actual_text:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_heading_visible",
                        target=selector,
                        status="failed",
                        expected=expected_text or "Non-empty visible heading text",
                        actual="<empty heading>",
                        duration_ms=elapsed_ms,
                        error=f"Heading '{selector}' is empty.",
                        error_category="website_failure",
                    )
                if expected_text and expected_text.lower() not in actual_text.lower():
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_heading_visible",
                        target=selector,
                        status="failed",
                        expected=expected_text,
                        actual=actual_text,
                        duration_ms=elapsed_ms,
                        error=f"Expected heading text containing '{expected_text}', got '{actual_text}'.",
                        error_category="website_failure",
                    )
                expected_tag = (
                    step.expected_tags[sel_idx]
                    if sel_idx < len(step.expected_tags)
                    else None
                )
                if expected_tag:
                    eval_fn = getattr(locator, "evaluate", None)
                    if callable(eval_fn):
                        actual_tag = await eval_fn(
                            "el => (el && el.tagName) ? el.tagName.toLowerCase() : null"
                        )
                        if (
                            isinstance(actual_tag, str)
                            and actual_tag.lower() in {"h1", "h2", "h3", "h4", "h5", "h6"}
                            and actual_tag.lower() != expected_tag.lower()
                        ):
                            return TestStepResult(
                                step_number=step.step_number,
                                instruction=step.instruction,
                                action="assert_heading_visible",
                                target=selector,
                                status="failed",
                                expected=f"<{expected_tag}> '{expected_text or actual_text}'",
                                actual=f"<{actual_tag}> '{actual_text}'",
                                duration_ms=elapsed_ms,
                                error=f"Heading '{selector}' tag mismatch: expected <{expected_tag}>, got <{actual_tag}>.",
                                error_category="website_failure",
                            )
                observed_headings.append(f"{selector}='{actual_text}'")

            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_heading_visible",
                target=", ".join(selectors),
                status="passed",
                expected=step.expected,
                actual=f"Visible heading(s): {'; '.join(observed_headings)}",
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_input_visible":
            selectors = [step.target, *step.extra_targets]
            selectors = [s for s in selectors if s]
            observed_details: list[str] = []
            for idx_sel, selector in enumerate(selectors):
                locator = page.locator(selector)
                count = await locator.count()
                if count == 0:
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_input_visible",
                        target=selector,
                        status="failed",
                        expected=step.expected,
                        actual="0 matching elements",
                        duration_ms=elapsed_ms,
                        error=f"Input locator '{selector}' matched 0 elements.",
                        error_category="website_failure",
                    )
                if count > 1:
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_input_visible",
                        target=selector,
                        status="blocked",
                        expected="Unique input element",
                        actual=f"{count} matching elements",
                        duration_ms=elapsed_ms,
                        error=f"Input locator '{selector}' matched {count} elements; ambiguous target blocked.",
                        error_category="ambiguous_element",
                    )
                if not await locator.is_visible():
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_input_visible",
                        target=selector,
                        status="failed",
                        expected=step.expected,
                        actual="Input present in DOM but hidden",
                        duration_ms=elapsed_ms,
                        error=f"Input '{selector}' is not visible.",
                        error_category="website_failure",
                    )

                actual_type = (await locator.get_attribute("type") or "text").lower()
                actual_required = await locator.get_attribute("required") is not None
                actual_placeholder = await locator.get_attribute("placeholder")

                expected_field = (
                    step.expected_fields[idx_sel]
                    if idx_sel < len(step.expected_fields)
                    else None
                )
                step_not_req = step.check_not_required or ("not required" in step.instruction.lower())
                step_req = (step.check_required or ("required" in step.instruction.lower())) and not step_not_req
                step_ph = step.check_placeholder or ("placeholder" in step.instruction.lower())
                step_type = step.check_type
                attr_block_reason = _validate_field_attribute_evidence(
                    [expected_field] if expected_field is not None else [],
                    check_required=step_req,
                    check_not_required=step_not_req,
                    check_placeholder=step_ph,
                    check_type=step_type,
                )
                if attr_block_reason:
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_input_visible",
                        target=selector,
                        status="blocked",
                        expected="Explicit DOM attribute evidence required before deterministic assertion",
                        actual="Blocked due to unverified attribute provenance",
                        duration_ms=elapsed_ms,
                        error=attr_block_reason,
                        error_category="ambiguous_element",
                    )

                if expected_field:
                    if (
                        step_type
                        and expected_field.type
                        and expected_field.type_evidence == "explicit_dom"
                        and actual_type != expected_field.type.lower()
                    ):
                        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                        return TestStepResult(
                            step_number=step.step_number,
                            instruction=step.instruction,
                            action="assert_input_visible",
                            target=selector,
                            status="failed",
                            expected=f"type={expected_field.type}",
                            actual=f"type={actual_type}",
                            duration_ms=elapsed_ms,
                            error=f"Input '{selector}' type mismatch: expected '{expected_field.type}', got '{actual_type}'.",
                            error_category="website_failure",
                        )
                    if (
                        expected_field.required_evidence == "explicit_dom"
                        and expected_field.required is True
                        and step_req
                        and not actual_required
                    ):
                        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                        return TestStepResult(
                            step_number=step.step_number,
                            instruction=step.instruction,
                            action="assert_input_visible",
                            target=selector,
                            status="failed",
                            expected="required attribute present",
                            actual="required attribute missing",
                            duration_ms=elapsed_ms,
                            error=f"Input '{selector}' expected to have 'required' attribute, but it was absent.",
                            error_category="website_failure",
                        )
                    if (
                        expected_field.required_evidence == "explicit_dom"
                        and expected_field.required is False
                        and step_not_req
                        and actual_required
                    ):
                        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                        return TestStepResult(
                            step_number=step.step_number,
                            instruction=step.instruction,
                            action="assert_input_visible",
                            target=selector,
                            status="failed",
                            expected="required attribute absent",
                            actual="required attribute present",
                            duration_ms=elapsed_ms,
                            error=f"Input '{selector}' expected to be not required, but 'required' attribute was present.",
                            error_category="website_failure",
                        )
                    if (
                        expected_field.placeholder_evidence == "explicit_dom"
                        and expected_field.placeholder
                        and step_ph
                        and actual_placeholder != expected_field.placeholder
                    ):
                        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                        return TestStepResult(
                            step_number=step.step_number,
                            instruction=step.instruction,
                            action="assert_input_visible",
                            target=selector,
                            status="failed",
                            expected=f"placeholder='{expected_field.placeholder}'",
                            actual=f"placeholder={actual_placeholder!r}",
                            duration_ms=elapsed_ms,
                            error=f"Input '{selector}' placeholder mismatch.",
                            error_category="website_failure",
                        )

                observed_details.append(
                    f"{selector}(visible=true,type={actual_type},required={actual_required})"
                )

            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_input_visible",
                target=", ".join(selectors),
                status="passed",
                expected=step.expected,
                actual="; ".join(observed_details),
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_button_visible":
            selector = step.target or ""
            locator = page.locator(selector)
            count = await locator.count()
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if count == 0:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_button_visible",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="0 matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Button locator '{selector}' matched 0 elements.",
                    error_category="website_failure",
                )
            if count > 1:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_button_visible",
                    target=selector,
                    status="blocked",
                    expected="Unique button element",
                    actual=f"{count} matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Button locator '{selector}' matched {count} elements; ambiguous target blocked.",
                    error_category="ambiguous_element",
                )
            if not await locator.is_visible():
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_button_visible",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="Button present in DOM but hidden",
                    duration_ms=elapsed_ms,
                    error=f"Button '{selector}' is not visible.",
                    error_category="website_failure",
                )
            actual_btn_text = " ".join((await locator.inner_text() or "").split())
            if not actual_btn_text:
                actual_btn_text = " ".join((await locator.get_attribute("value") or "").split())
            if step.expected_text and actual_btn_text and step.expected_text.lower() not in actual_btn_text.lower():
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_button_visible",
                    target=selector,
                    status="failed",
                    expected=step.expected_text,
                    actual=actual_btn_text,
                    duration_ms=elapsed_ms,
                    error=f"Expected button text '{step.expected_text}', got '{actual_btn_text}'.",
                    error_category="website_failure",
                )
            if step.expected_button_tag:
                eval_fn = getattr(locator, "evaluate", None)
                if callable(eval_fn):
                    raw_tag = await eval_fn("el => el.tagName.toLowerCase()")
                    if isinstance(raw_tag, str) and raw_tag.strip() and raw_tag.strip().lower() != step.expected_button_tag.lower():
                        return TestStepResult(
                            step_number=step.step_number,
                            instruction=step.instruction,
                            action="assert_button_visible",
                            target=selector,
                            status="failed",
                            expected=f"<{step.expected_button_tag}>",
                            actual=f"<{raw_tag.strip().lower()}>",
                            duration_ms=elapsed_ms,
                            error=f"Expected button tag <{step.expected_button_tag}>, got <{raw_tag.strip().lower()}>.",
                            error_category="website_failure",
                        )
            if step.expected_button_type:
                raw_btn_type = await locator.get_attribute("type")
                actual_btn_type = raw_btn_type.strip().lower() if isinstance(raw_btn_type, str) and raw_btn_type.strip() else None
                if actual_btn_type is not None and actual_btn_type != step.expected_button_type.lower():
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_button_visible",
                        target=selector,
                        status="failed",
                        expected=f"type='{step.expected_button_type}'",
                        actual=f"type='{actual_btn_type}'",
                        duration_ms=elapsed_ms,
                        error=f"Expected button type '{step.expected_button_type}', got '{actual_btn_type}'.",
                        error_category="website_failure",
                    )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_button_visible",
                target=selector,
                status="passed",
                expected=step.expected,
                actual=(
                    f"Button '{selector}' visible (label='{actual_btn_text}')"
                    if actual_btn_text
                    else f"Button '{selector}' visible"
                ),
                duration_ms=elapsed_ms,
            )

        if step.action == "assert_checkbox_state":
            selector = step.target or ""
            locator = page.locator(selector)
            count = await locator.count()
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if count == 0:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_checkbox_state",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="0 matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Checkbox locator '{selector}' matched 0 elements.",
                    error_category="website_failure",
                )

            if step.expected_total_count is not None:
                if count != step.expected_total_count:
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_checkbox_state",
                        target=selector,
                        status="blocked",
                        expected=f"Exactly {step.expected_total_count} checkbox elements matching exploration order",
                        actual=f"{count} matching elements",
                        duration_ms=elapsed_ms,
                        error=(
                            f"Checkbox locator '{selector}' matched {count} elements, but grounded "
                            f"exploration evidence recorded {step.expected_total_count}; ambiguous target blocked."
                        ),
                        error_category="ambiguous_element",
                    )

                if step.expected_indices:
                    observed_states: list[str] = []
                    for pos, dom_idx in enumerate(step.expected_indices):
                        if dom_idx < 0 or dom_idx >= count:
                            return TestStepResult(
                                step_number=step.step_number,
                                instruction=step.instruction,
                                action="assert_checkbox_state",
                                target=f"{selector} >> nth={dom_idx}",
                                status="blocked",
                                expected=step.expected,
                                actual=f"Index {dom_idx} out of bounds for {count} checkboxes",
                                duration_ms=elapsed_ms,
                                error=f"Checkbox index {dom_idx} exceeds DOM checkbox count {count}.",
                                error_category="ambiguous_element",
                            )
                        target_locator = locator.nth(dom_idx)
                        indexed_selector = f"{selector} >> nth={dom_idx}"
                        if not await target_locator.is_visible():
                            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                            return TestStepResult(
                                step_number=step.step_number,
                                instruction=step.instruction,
                                action="assert_checkbox_state",
                                target=indexed_selector,
                                status="failed",
                                expected=step.expected,
                                actual=f"Checkbox index {dom_idx} hidden",
                                duration_ms=elapsed_ms,
                                error=f"Checkbox '{indexed_selector}' is not visible.",
                                error_category="website_failure",
                            )
                        actual_checked = bool(await target_locator.is_checked())
                        expected_val = (
                            step.expected_checked_list[pos]
                            if pos < len(step.expected_checked_list)
                            else step.expected_checked
                        )
                        if expected_val is not None and actual_checked != expected_val:
                            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                            return TestStepResult(
                                step_number=step.step_number,
                                instruction=step.instruction,
                                action="assert_checkbox_state",
                                target=indexed_selector,
                                status="failed",
                                expected=f"checked={expected_val}",
                                actual=f"checked={actual_checked}",
                                duration_ms=elapsed_ms,
                                error=(
                                    f"Checkbox '{indexed_selector}' state mismatch: "
                                    f"expected checked={expected_val}, got {actual_checked}."
                                ),
                                error_category="website_failure",
                            )
                        observed_states.append(
                            f"{indexed_selector}(visible=true,checked={actual_checked})"
                        )
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    return TestStepResult(
                        step_number=step.step_number,
                        instruction=step.instruction,
                        action="assert_checkbox_state",
                        target=", ".join(f"{selector} >> nth={i}" for i in step.expected_indices),
                        status="passed",
                        expected=step.expected,
                        actual="; ".join(observed_states),
                        duration_ms=elapsed_ms,
                    )

            if count > 1:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_checkbox_state",
                    target=selector,
                    status="blocked",
                    expected="Unique checkbox element",
                    actual=f"{count} matching elements",
                    duration_ms=elapsed_ms,
                    error=f"Checkbox locator '{selector}' matched {count} elements; ambiguous target blocked rather than guessing.",
                    error_category="ambiguous_element",
                )
            if not await locator.is_visible():
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_checkbox_state",
                    target=selector,
                    status="failed",
                    expected=step.expected,
                    actual="Checkbox present in DOM but hidden",
                    duration_ms=elapsed_ms,
                    error=f"Checkbox '{selector}' is not visible.",
                    error_category="website_failure",
                )
            actual_checked = bool(await locator.is_checked())
            elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
            if step.expected_checked is not None and actual_checked != step.expected_checked:
                return TestStepResult(
                    step_number=step.step_number,
                    instruction=step.instruction,
                    action="assert_checkbox_state",
                    target=selector,
                    status="failed",
                    expected=f"checked={step.expected_checked}",
                    actual=f"checked={actual_checked}",
                    duration_ms=elapsed_ms,
                    error=f"Checkbox '{selector}' state mismatch: expected checked={step.expected_checked}, got {actual_checked}.",
                    error_category="website_failure",
                )
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action="assert_checkbox_state",
                target=selector,
                status="passed",
                expected=step.expected,
                actual=f"visible=true, checked={actual_checked}",
                duration_ms=elapsed_ms,
            )

        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action="blocked",
            target=step.target,
            status="blocked",
            expected="Supported Phase 4 deterministic action",
            actual=f"Unsupported action '{step.action}'",
            duration_ms=0.0,
            error=f"Unsupported action '{step.action}'.",
            error_category="unsupported_step",
        )

    except PlaywrightTimeoutError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action=step.action,
            target=step.target,
            status="failed",
            expected=step.expected,
            actual=f"Timed out after {timeout_ms}ms",
            duration_ms=elapsed_ms,
            error=f"Website interaction timed out: {str(exc)[:300]}",
            error_category="website_failure",
        )
    except PlaywrightError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        if _is_selector_or_runtime_error(exc):
            return TestStepResult(
                step_number=step.step_number,
                instruction=step.instruction,
                action=step.action,
                target=step.target,
                status="error",
                expected=step.expected,
                actual=f"Playwright automation error ({type(exc).__name__})",
                duration_ms=elapsed_ms,
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
                error_category="automation_error",
            )
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action=step.action,
            target=step.target,
            status="failed",
            expected=step.expected,
            actual=f"Playwright error ({type(exc).__name__})",
            duration_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            error_category="website_failure",
        )
    except ValueError as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action=step.action,
            target=step.target,
            status="failed",
            expected=step.expected,
            actual="Validation error",
            duration_ms=elapsed_ms,
            error=str(exc),
            error_category="website_failure",
        )
    except Exception as exc:
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        return TestStepResult(
            step_number=step.step_number,
            instruction=step.instruction,
            action=step.action,
            target=step.target,
            status="error",
            expected=step.expected,
            actual=f"Unexpected automation exception ({type(exc).__name__})",
            duration_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {str(exc)[:300]}",
            error_category="automation_error",
        )


def _derive_failure_classification(
    status: str,
    *,
    failure_origin: FailureOrigin,
    step_results: list[TestStepResult],
    reason: str | None = None,
) -> FailureClassification:
    """Classify execution outcome into fine-grained failure buckets while keeping failure_origin backward compatible."""
    if status == "passed" and failure_origin == "none":
        return "none"
    if failure_origin == "website_failure":
        return "website_failure"
    if failure_origin == "automation_error":
        return "automation_error"
    if failure_origin == "blocked_safety":
        return "safety_blocked"

    for sr in step_results:
        if sr.status in {"blocked", "failed", "error"}:
            if sr.error_category == "unverified_expectation":
                return "unverified_expectation"
            if sr.error_category == "ambiguous_element":
                return "ambiguous_selector"
            if sr.error_category in {"missing_evidence", "unsupported_step", "missing_assertion"}:
                if sr.error and any(
                    tok in sr.error.lower()
                    for tok in ("explicit_dom", "provider_reported", "unverified", "provenance")
                ):
                    return "unverified_expectation"
                return "missing_evidence"

    lower_reason = (reason or "").lower()
    if any(tok in lower_reason for tok in ("explicit_dom", "provider_reported", "unverified", "provenance")):
        return "unverified_expectation"
    if any(tok in lower_reason for tok in ("ambiguous", "conflicting", "multiple")):
        return "ambiguous_selector"
    if failure_origin == "blocked_precheck":
        return "missing_evidence"
    return "missing_evidence"


def _blocked_precheck_result(test_case: TestCase, reason: str, *, origin: FailureOrigin) -> TestExecutionResult:
    step_results = [
        TestStepResult(
            step_number=1,
            instruction=test_case.steps[0] if test_case.steps else test_case.title,
            action="precheck",
            target=test_case.page_url,
            status="blocked",
            expected="execution_readiness='deterministic_executable' and manual_review_required=false",
            actual=(
                f"execution_readiness='{test_case.execution_readiness}', "
                f"manual_review_required={test_case.manual_review_required}"
            ),
            duration_ms=0.0,
            error=reason,
            error_category="safety_blocked" if origin == "blocked_safety" else "unsupported_step",
        )
    ]
    return TestExecutionResult(
        test_id=test_case.test_id,
        title=test_case.title,
        page_url=test_case.page_url,
        execution_readiness=test_case.execution_readiness,
        executed=False,
        attempted=False,
        completed=False,
        status="blocked",
        verification_status="proposed",
        duration_ms=0.0,
        step_results=step_results,
        actual_summary=reason,
        expected_summary=test_case.expected_result,
        skipped_or_unsupported_assertions=[reason],
        screenshot_path=None,
        error_details=reason,
        failure_origin=origin,
        failure_classification=_derive_failure_classification(
            "blocked",
            failure_origin=origin,
            step_results=step_results,
            reason=reason,
        ),
    )


async def _run_playwright_queue(
    executable_queue: list[tuple[TestCase, list[_CompiledAction]]],
    *,
    exploration: WebsiteExploration,
    exploration_id: str,
    execution_id: str,
    active_settings: Settings,
    inspected_urls: dict[str, str],
    exploration_root_url: str,
) -> tuple[dict[str, TestExecutionResult], str]:
    """Launch Chromium, run all queued test cases, capture failure screenshots, and clean up."""
    diag = get_event_loop_diagnostics()
    loop_class = str(diag["loop_class"])
    logger.info(
        "Launching Playwright runtime: execution_id=%s platform=%s loop_class=%s subprocess_supported=%s",
        execution_id,
        diag["platform"],
        loop_class,
        diag["subprocess_supported"],
    )

    executed_results: dict[str, TestExecutionResult] = {}
    timeout_ms = active_settings.playwright_timeout_ms
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=active_settings.playwright_headless)
            try:
                for tc, compiled_steps in executable_queue:
                    tc_started = time.monotonic()
                    context = None
                    page = None
                    step_results: list[TestStepResult] = []
                    tc_status: ExecutionStatus = "passed"
                    failure_origin: FailureOrigin = "none"
                    screenshot_path: str | None = None
                    screenshot_error: str | None = None
                    error_details: str | None = None
                    has_loaded_page = False
                    compiled_by_num = {s.step_number: s for s in compiled_steps}
                    required_assertions = _extract_required_assertions(
                        tc,
                        exploration,
                        compiled_steps=compiled_steps,
                        inspected_urls=inspected_urls,
                        initial_page_url=tc.page_url,
                    )
                    unverified_assertions: list[str] = []
                    try:
                        context = await browser.new_context()
                        page = await context.new_page()
                        page.set_default_timeout(timeout_ms)

                        init_outcome_failed = False
                        first_is_nav = bool(compiled_steps and compiled_steps[0].action == "navigate")
                        if not first_is_nav and tc.page_url:
                            init_step = _CompiledAction(
                                step_number=1,
                                instruction=f"Open {tc.page_url}",
                                action="navigate",
                                target=tc.page_url,
                                expected=f"Load {tc.page_url}",
                                expected_url=tc.page_url,
                            )
                            init_outcome = await _run_single_compiled_step(
                                page,
                                init_step,
                                timeout_ms=timeout_ms,
                                inspected_urls=inspected_urls,
                                exploration_root_url=exploration_root_url,
                            )
                            if init_outcome.status in {"passed", "failed"}:
                                has_loaded_page = True
                            if init_outcome.status != "passed":
                                init_outcome_failed = True
                                step_results.append(init_outcome)
                                if init_outcome.error_category == "automation_error" or init_outcome.status == "error":
                                    tc_status = "error"
                                    failure_origin = "automation_error"
                                else:
                                    tc_status = "failed"
                                    failure_origin = "website_failure"
                                error_details = init_outcome.error
                                next_skip_num = init_outcome.step_number + 1
                                step_results.extend(
                                    TestStepResult(
                                        step_number=next_skip_num + skip_offset,
                                        instruction=skipped.instruction,
                                        action=skipped.action,
                                        target=skipped.target,
                                        status="skipped",
                                        duration_ms=0.0,
                                    )
                                    for skip_offset, skipped in enumerate(compiled_steps)
                                )

                        if tc_status == "passed":
                            for compiled_idx, step in enumerate(compiled_steps):
                                outcome = await _run_single_compiled_step(
                                    page,
                                    step,
                                    timeout_ms=timeout_ms,
                                    inspected_urls=inspected_urls,
                                    exploration_root_url=exploration_root_url,
                                )
                                next_step_num = (
                                    max((sr.step_number for sr in step_results), default=0) + 1
                                )
                                if outcome.step_number < next_step_num:
                                    outcome = outcome.model_copy(update={"step_number": next_step_num})
                                step_results.append(outcome)
                                if step.action in {"navigate", "navigate_link"} and outcome.status in {"passed", "failed"}:
                                    has_loaded_page = True
                                if outcome.status in {"blocked", "failed", "error"}:
                                    if outcome.status == "blocked":
                                        tc_status = "blocked"
                                        failure_origin = (
                                            "blocked_safety"
                                            if outcome.error_category == "safety_blocked"
                                            else "blocked_ambiguous"
                                        )
                                    elif outcome.status == "error" or outcome.error_category == "automation_error":
                                        tc_status = "error"
                                        failure_origin = "automation_error"
                                    else:
                                        tc_status = "failed"
                                        failure_origin = "website_failure"
                                    error_details = outcome.error
                                    skip_start = outcome.step_number + 1
                                    step_results.extend(
                                        TestStepResult(
                                            step_number=max(skipped.step_number, skip_start + skip_offset),
                                            instruction=skipped.instruction,
                                            action=skipped.action,
                                            target=skipped.target,
                                            status="skipped",
                                            duration_ms=0.0,
                                        )
                                        for skip_offset, skipped in enumerate(
                                            compiled_steps[compiled_idx + 1 :]
                                        )
                                    )
                                    break

                        unverified_assertions = _find_missing_or_unverified_assertions(
                            required_assertions,
                            compiled_steps,
                            executed_results=step_results,
                        )
                        if tc_status == "passed" and (unverified_assertions or not step_results):
                            missing_desc = "; ".join(unverified_assertions) or "No assertions executed."
                            step_results.append(
                                TestStepResult(
                                    step_number=max((sr.step_number for sr in step_results), default=0) + 1,
                                    instruction=f"Verify expected assertions: {tc.expected_result[:200]}",
                                    action="assert_completeness",
                                    target=tc.page_url,
                                    status="blocked",
                                    expected=missing_desc[:600],
                                    actual="Required expected assertion was missing, skipped, or unsupported",
                                    duration_ms=0.0,
                                    error=f"Cannot mark test passed without verifying: {missing_desc}",
                                    error_category="missing_assertion",
                                )
                            )
                            tc_status = "blocked"
                            failure_origin = "blocked_ambiguous"
                            error_details = f"Missing required assertion(s): {missing_desc}"

                        if tc_status in {"failed", "error"} or (tc_status == "blocked" and has_loaded_page):
                            screenshot_path, screenshot_error = await _capture_failure_screenshot(
                                page,
                                artifacts_dir=active_settings.execution_artifacts_dir,
                                exploration_id=exploration_id,
                                execution_id=execution_id,
                                test_id=tc.test_id,
                            )
                    except Exception as exc:
                        tc_status = "error"
                        failure_origin = "automation_error"
                        error_details = f"{type(exc).__name__}: {str(exc)[:400]}"
                        unverified_assertions = _find_missing_or_unverified_assertions(
                            required_assertions,
                            compiled_steps,
                            executed_results=step_results,
                        )
                        screenshot_path, screenshot_error = await _capture_failure_screenshot(
                            page,
                            artifacts_dir=active_settings.execution_artifacts_dir,
                            exploration_id=exploration_id,
                            execution_id=execution_id,
                            test_id=tc.test_id,
                        )
                    finally:
                        if context is not None:
                            try:
                                await context.close()
                            except Exception:
                                pass

                    tc_duration_ms = round((time.monotonic() - tc_started) * 1000.0, 2)
                    executed_assertions = [
                        f"{sr.action}:{sr.target or sr.instruction}"
                        for sr in step_results
                        if sr.status in {"passed", "failed"}
                        and (
                            sr.action.startswith("assert_")
                            or (
                                not init_outcome_failed
                                and sr.action == "navigate"
                                and compiled_by_num.get(sr.step_number) is not None
                                and compiled_by_num[sr.step_number].action == "navigate_link"
                            )
                        )
                    ]
                    completed = (
                        tc_status in {"passed", "failed"}
                        and (tc_status == "failed" or len(unverified_assertions) == 0)
                    )
                    ver_status: VerificationStatus = tc_status if completed else "proposed"
                    actual_parts = [s.actual for s in step_results if s.actual]
                    executed_results[tc.test_id] = TestExecutionResult(
                        test_id=tc.test_id,
                        title=tc.title,
                        page_url=tc.page_url,
                        execution_readiness=tc.execution_readiness,
                        executed=True,
                        attempted=True,
                        completed=completed,
                        status=tc_status,
                        verification_status=ver_status,
                        duration_ms=tc_duration_ms,
                        step_results=step_results,
                        executed_assertions=executed_assertions,
                        skipped_or_unsupported_assertions=unverified_assertions,
                        actual_summary="; ".join(actual_parts)[:1000] if actual_parts else None,
                        expected_summary=tc.expected_result,
                        screenshot_path=screenshot_path,
                        screenshot_error=screenshot_error,
                        error_details=error_details,
                        failure_origin=failure_origin,
                        failure_classification=_derive_failure_classification(
                            tc_status,
                            failure_origin=failure_origin,
                            step_results=step_results,
                            reason=error_details,
                        ),
                    )
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass
    except Exception as exc:
        err_msg = f"Playwright browser automation error ({type(exc).__name__}): {str(exc)[:350]}"
        logger.exception("Playwright browser launch/runtime failure in execution_id=%s", execution_id)
        for tc, compiled_steps in executable_queue:
            if tc.test_id not in executed_results:
                executed_results[tc.test_id] = TestExecutionResult(
                    test_id=tc.test_id,
                    title=tc.title,
                    page_url=tc.page_url,
                    execution_readiness=tc.execution_readiness,
                    executed=False,
                    attempted=True,
                    completed=False,
                    status="error",
                    verification_status="proposed",
                    duration_ms=0.0,
                    step_results=[
                        TestStepResult(
                            step_number=1,
                            instruction=tc.steps[0] if tc.steps else tc.title,
                            action="browser_launch",
                            target=tc.page_url,
                            status="error",
                            expected="Launch headless Chromium browser",
                            actual=f"Playwright exception ({type(exc).__name__})",
                            duration_ms=0.0,
                            error=err_msg,
                            error_category="automation_error",
                        )
                    ],
                    skipped_or_unsupported_assertions=[st.instruction for st in compiled_steps],
                    actual_summary=err_msg[:1000],
                    expected_summary=tc.expected_result,
                    screenshot_path=None,
                    error_details=err_msg,
                    failure_origin="automation_error",
                    failure_classification="automation_error",
                )

    return executed_results, loop_class


async def execute_test_cases(
    exploration: WebsiteExploration,
    test_plan: TestPlan,
    test_ids: list[str],
    *,
    settings: Settings | None = None,
    plan_store: TestPlanStore | None = None,
) -> ExecutionSummary:
    """Execute selected deterministic TestCases in isolated Playwright contexts."""
    active_settings = settings or get_settings()
    exploration_id = validate_exploration_id(exploration.exploration_id or test_plan.exploration_id or "")
    execution_id = f"exec_{uuid4().hex[:16]}"
    run_started = time.monotonic()

    cases_by_id = {tc.test_id: tc for tc in test_plan.test_cases}
    missing_ids = [tid for tid in test_ids if tid not in cases_by_id]
    if missing_ids:
        raise ValueError(
            f"Requested test_id(s) not found in saved test plan for '{exploration_id}': {', '.join(missing_ids)}"
        )

    inspected_urls, exact_lower, evidence_tokens = _build_evidence_index(exploration)
    selected_cases = [cases_by_id[tid] for tid in test_ids]

    precheck_results: dict[str, TestExecutionResult] = {}
    executable_queue: list[tuple[TestCase, list[_CompiledAction]]] = []

    for tc in selected_cases:
        if tc.execution_readiness != "deterministic_executable" or tc.manual_review_required:
            reason = (
                f"Skipped Playwright execution: test '{tc.test_id}' has "
                f"execution_readiness='{tc.execution_readiness}' and "
                f"manual_review_required={tc.manual_review_required}."
            )
            precheck_results[tc.test_id] = _blocked_precheck_result(
                tc, reason, origin="blocked_precheck"
            )
            continue

        if not tc.page_url or _normalized_url_key(tc.page_url) not in inspected_urls:
            reason = (
                f"Blocked test '{tc.test_id}': page_url '{tc.page_url}' is missing or not in inspected pages."
            )
            precheck_results[tc.test_id] = _blocked_precheck_result(
                tc, reason, origin="blocked_precheck"
            )
            continue

        validate_public_http_url(tc.page_url)
        await verify_public_dns_resolution(tc.page_url)

        compiled_steps = _compile_test_case_steps(
            tc,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        safety_steps = [s for s in compiled_steps if s.action == "blocked_safety"]
        if safety_steps:
            precheck_results[tc.test_id] = _blocked_precheck_result(
                tc,
                safety_steps[0].block_reason or "Blocked unsafe step in Phase 4.",
                origin="blocked_safety",
            )
            continue

        executable_queue.append((tc, compiled_steps))

    executed_results: dict[str, TestExecutionResult] = {}
    caller_diag = get_event_loop_diagnostics()
    active_loop_class = str(caller_diag["loop_class"])

    if executable_queue:
        if event_loop_supports_subprocesses():
            executed_results, active_loop_class = await _run_playwright_queue(
                executable_queue,
                exploration=exploration,
                exploration_id=exploration_id,
                execution_id=execution_id,
                active_settings=active_settings,
                inspected_urls=inspected_urls,
                exploration_root_url=exploration.url,
            )
        else:
            logger.warning(
                "Current event loop %s on %s does not support subprocesses; "
                "executing Playwright workflow inside a dedicated ProactorEventLoop.",
                caller_diag["loop_class"],
                caller_diag["platform"],
            )

            def _run_on_proactor_loop() -> tuple[dict[str, TestExecutionResult], str]:
                coro = _run_playwright_queue(
                    executable_queue,
                    exploration=exploration,
                    exploration_id=exploration_id,
                    execution_id=execution_id,
                    active_settings=active_settings,
                    inspected_urls=inspected_urls,
                    exploration_root_url=exploration.url,
                )
                if sys.platform == "win32" and hasattr(asyncio, "ProactorEventLoop"):
                    return asyncio.run(coro, loop_factory=asyncio.ProactorEventLoop)
                return asyncio.run(coro)

            executed_results, active_loop_class = await asyncio.to_thread(_run_on_proactor_loop)

    ordered_results = [
        precheck_results[tc.test_id] if tc.test_id in precheck_results else executed_results[tc.test_id]
        for tc in selected_cases
    ]

    if plan_store is not None:
        plan_store.update_verification_statuses(exploration_id, ordered_results)

    total_duration_ms = round((time.monotonic() - run_started) * 1000.0, 2)
    attempted_count = sum(1 for r in ordered_results if r.attempted)
    completed_count = sum(1 for r in ordered_results if r.completed)
    executed_count = sum(1 for r in ordered_results if r.executed)
    passed_count = sum(1 for r in ordered_results if r.status == "passed")
    failed_count = sum(1 for r in ordered_results if r.status == "failed")
    blocked_count = sum(1 for r in ordered_results if r.status == "blocked")
    automation_error_count = sum(1 for r in ordered_results if r.status == "error")
    executed_assertions_count = sum(len(r.executed_assertions) for r in ordered_results)
    skipped_or_unsupported_assertions_count = sum(
        len(r.skipped_or_unsupported_assertions) for r in ordered_results
    )

    logger.info(
        "Playwright execution completed: execution_id=%s exploration_id=%s loop_class=%s "
        "requested=%d attempted=%d completed=%d executed=%d passed=%d failed=%d blocked=%d automation_errors=%d duration_ms=%.2f",
        execution_id,
        exploration_id,
        active_loop_class,
        len(ordered_results),
        attempted_count,
        completed_count,
        executed_count,
        passed_count,
        failed_count,
        blocked_count,
        automation_error_count,
        total_duration_ms,
    )

    return ExecutionSummary(
        execution_id=execution_id,
        exploration_id=exploration_id,
        url=exploration.url,
        requested_test_ids=list(test_ids),
        total_requested=len(ordered_results),
        attempted_count=attempted_count,
        completed_count=completed_count,
        executed_count=executed_count,
        passed_count=passed_count,
        failed_count=failed_count,
        assertion_failure_count=failed_count,
        blocked_count=blocked_count,
        automation_error_count=automation_error_count,
        executed_assertions_count=executed_assertions_count,
        skipped_or_unsupported_assertions_count=skipped_or_unsupported_assertions_count,
        event_loop_class=active_loop_class,
        total_duration_ms=total_duration_ms,
        results=ordered_results,
    )
