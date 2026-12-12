"""Pydantic models and URL/SSRF validation for website test plan generation."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2048

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "broadcasthost",
        "metadata",
        "metadata.google.internal",
        "metadata.aws.internal",
    }
)

BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".intranet",
    ".corp",
    ".home",
    ".lan",
    ".arpa",
)

_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")

TestCategory = Literal[
    "functional",
    "navigation",
    "forms",
    "authentication",
    "ui",
    "ui_ux",
    "responsiveness",
    "accessibility",
    "performance",
    "security",
    "error_handling",
]

TestPriority = Literal["low", "medium", "high", "critical"]

ExecutionReadiness = Literal[
    "proposed_only",
    "deterministic_executable",
    "manual_setup_required",
    "manual_review_required",
]

VerificationStatus = Literal[
    "proposed",
    "passed",
    "failed",
    "blocked",
]

StepStatus = Literal[
    "passed",
    "failed",
    "blocked",
    "skipped",
    "error",
]

ExecutionStatus = Literal[
    "passed",
    "failed",
    "blocked",
    "error",
]

StepErrorCategory = Literal[
    "website_failure",
    "automation_error",
    "safety_blocked",
    "ambiguous_element",
    "unsupported_step",
    "missing_assertion",
    "unverified_expectation",
    "missing_evidence",
]

FailureOrigin = Literal[
    "none",
    "website_failure",
    "automation_error",
    "blocked_precheck",
    "blocked_ambiguous",
    "blocked_safety",
]

FailureClassification = Literal[
    "none",
    "website_failure",
    "unverified_expectation",
    "ambiguous_selector",
    "missing_evidence",
    "automation_error",
    "safety_blocked",
]


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is loopback, private, link-local, or non-global."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_disallowed_ip(ip.ipv4_mapped)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def _parse_ip_literal(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard or shorthand IPv4/IPv6 literals; return None for domain names."""
    try:
        return ipaddress.ip_address(hostname)
    except ValueError:
        pass

    # Catch shorthand/octal/hex IPv4 forms such as 127.1, 0177.0.0.1, or 0x7f.0.0.1.
    try:
        packed = socket.inet_aton(hostname)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_public_http_url(raw_url: str) -> str:
    """Validate that a URL uses HTTP(S) and does not target localhost or internal networks."""
    url = raw_url.strip()
    if not url:
        raise ValueError("URL must not be empty.")
    if len(url) > MAX_URL_LENGTH:
        raise ValueError(f"URL must not exceed {MAX_URL_LENGTH} characters.")
    if any(ch.isspace() for ch in url):
        raise ValueError("URL must not contain whitespace.")

    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("URL must use the http or https scheme.")

    if not parsed.netloc or not parsed.hostname:
        raise ValueError("URL must include a valid hostname.")

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL must not contain embedded credentials.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL contains an invalid port number.") from exc

    if port is not None and port < 1:
        raise ValueError("URL contains an invalid port number.")

    raw_host = parsed.hostname.strip().rstrip(".").lower()
    if not raw_host or "%" in raw_host:
        raise ValueError("URL contains an invalid or unsupported hostname.")

    try:
        ascii_host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("URL hostname could not be IDNA-encoded.") from exc

    if ascii_host in BLOCKED_HOSTNAMES or ascii_host.endswith(BLOCKED_HOST_SUFFIXES):
        raise ValueError("Localhost and internal network hostnames are not allowed.")

    ip = _parse_ip_literal(ascii_host)
    if ip is not None:
        if _is_disallowed_ip(ip):
            raise ValueError(
                "Private, loopback, link-local, reserved, and non-global IP addresses are not allowed."
            )
        return url

    if "." not in ascii_host:
        raise ValueError("URL must use a fully qualified public domain name.")

    labels = ascii_host.split(".")
    if any(not _DNS_LABEL_RE.match(label) for label in labels):
        raise ValueError("URL contains an invalid domain name.")

    # Reject all-numeric TLDs to avoid ambiguous host parsing.
    if labels[-1].isdigit():
        raise ValueError("URL contains an invalid top-level domain.")

    return url


async def _resolve_hostname_addresses(hostname: str, port: int) -> list[str]:
    """Resolve a hostname asynchronously and return IP address strings."""
    loop = asyncio.get_running_loop()
    addr_info = await loop.getaddrinfo(
        hostname,
        port,
        type=socket.SOCK_STREAM,
    )
    ips: list[str] = []
    for entry in addr_info:
        sockaddr = entry[4]
        if sockaddr:
            ips.append(str(sockaddr[0]).split("%")[0])
    return ips


async def verify_public_dns_resolution(url: str) -> None:
    """Resolve hostname asynchronously and reject private/loopback/internal IP targets."""
    validated_url = validate_public_http_url(url)
    parsed = urlsplit(validated_url)
    hostname = (parsed.hostname or "").strip().rstrip(".")
    if not hostname or _parse_ip_literal(hostname) is not None:
        return

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        resolved_ips = await _resolve_hostname_addresses(hostname, port)
    except socket.gaierror:
        logger.debug("DNS resolution skipped or unavailable for hostname=%s", hostname)
        return

    for raw_ip in resolved_ips:
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_disallowed_ip(resolved_ip):
            raise ValueError(
                "Target hostname resolves to a private, loopback, link-local, or internal IP address."
            )


class WebsiteRequest(BaseModel):
    """Request payload for generating a proposed website test plan."""

    url: str = Field(
        ...,
        description="Public HTTP or HTTPS URL of the website to generate test scenarios for.",
        examples=["https://example.com"],
    )
    scope: str = Field(
        default="Core user journeys, navigation, forms, responsiveness, and error handling",
        min_length=2,
        max_length=500,
        description="Testing focus or scope (e.g., 'smoke', 'authentication and checkout', or 'full').",
        examples=["Authentication, navigation, and primary contact form"],
    )

    @field_validator("url", mode="before")
    @classmethod
    def _validate_url(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("URL must be a string.")
        return validate_public_http_url(value)

    @field_validator("scope", mode="before")
    @classmethod
    def _validate_scope(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Scope must be a string.")
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("Scope must be at least 2 non-whitespace characters.")
        return cleaned


class GenerateFromExplorationRequest(BaseModel):
    """Request payload for generating test cases from a previously saved exploration."""

    exploration_id: str = Field(
        ...,
        min_length=8,
        max_length=64,
        description="Unique identifier of a saved completed exploration.",
        examples=["exp_a1b2c3d4e5f67890"],
    )
    scope: str | None = Field(
        default=None,
        min_length=2,
        max_length=500,
        description="Optional testing scope override; defaults to the scope saved with the exploration.",
    )

    @field_validator("exploration_id", mode="before")
    @classmethod
    def _clean_exploration_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("exploration_id must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("exploration_id must not be empty.")
        return cleaned

    @field_validator("scope", mode="before")
    @classmethod
    def _clean_optional_scope(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Scope must be a string.")
        cleaned = " ".join(value.split())
        if not cleaned:
            return None
        if len(cleaned) < 2:
            raise ValueError("Scope must be at least 2 non-whitespace characters.")
        return cleaned


class TestCase(BaseModel):
    """A single proposed website test scenario."""

    test_id: str = Field(
        default="TC-001",
        min_length=2,
        max_length=40,
        description="Unique identifier for the test case within the plan.",
    )
    name: str = Field(
        default="",
        max_length=160,
        description="Human-readable test case name (synced with title).",
    )
    title: str = Field(..., min_length=3, max_length=160)
    description: str = Field(..., min_length=10, max_length=1000)
    page_url: str | None = Field(
        default=None,
        max_length=2048,
        description="Inspected page URL targeted by this test case, when known.",
    )
    category: TestCategory
    priority: TestPriority
    preconditions: list[str] = Field(
        default_factory=list,
        description="Preconditions required before executing the test steps.",
    )
    steps: list[str] = Field(..., min_length=1, max_length=15)
    expected_result: str = Field(..., min_length=5, max_length=600)
    locator_hints: list[str] = Field(
        default_factory=list,
        description="Selectors or locator hints directly supported by exploration data.",
    )
    execution_readiness: ExecutionReadiness = Field(
        default="proposed_only",
        description=(
            "Distinguishes uninspected proposed tests, deterministic executable tests, "
            "tests needing manual setup/auth, and tests requiring manual review."
        ),
    )
    manual_review_required: bool = Field(
        default=False,
        description="True when exploration evidence is insufficient or manual review is needed.",
    )
    manual_review_reason: str | None = Field(
        default=None,
        max_length=500,
        description="Explanation when manual review or manual setup is required.",
    )
    verification_status: VerificationStatus = Field(
        default="proposed",
        description="Remains 'proposed' until actual execution finishes, then reflects passed/failed/blocked.",
    )
    referenced_elements: list[str] = Field(
        default_factory=list,
        description="Discovered routes, headings, forms, buttons, or UI elements referenced by this test.",
    )
    verification_instructions: str | None = Field(
        default=None,
        max_length=600,
        description="Instructions for how a future test runner should verify this behavior.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit assumptions where live behavior could not yet be established.",
    )

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Category must be a string.")
        normalized = value.strip().lower().replace("-", "_").replace(" ", "_").replace("/", "_")
        return normalized

    @field_validator("priority", mode="before")
    @classmethod
    def _normalize_priority(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Priority must be a string.")
        return value.strip().lower()

    @field_validator("execution_readiness", mode="before")
    @classmethod
    def _normalize_readiness(cls, value: object) -> str:
        if value is None:
            return "proposed_only"
        cleaned = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        return cleaned

    @field_validator("test_id", "name", "title", "description", "expected_result", mode="before")
    @classmethod
    def _strip_text(cls, value: object) -> str:
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError("Field must be a string.")
        return value.strip()

    @field_validator("page_url", "verification_instructions", "manual_review_reason", mode="before")
    @classmethod
    def _strip_optional_text(cls, value: object) -> str | None:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("steps", mode="before")
    @classmethod
    def _clean_steps(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            raise ValueError("Steps must be a list of strings.")
        cleaned = [str(step).strip() for step in value if str(step).strip()]
        if not cleaned:
            raise ValueError("Test case must include at least one non-empty step.")
        return cleaned

    @field_validator("preconditions", "locator_hints", "referenced_elements", "assumptions", mode="before")
    @classmethod
    def _clean_optional_string_list(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            return []
        items: list[str] = []
        for item in value:
            cleaned = str(item).strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
        return items

    @model_validator(mode="after")
    def _sync_fields(self) -> TestCase:
        if not self.name:
            self.name = self.title
        if self.execution_readiness == "manual_review_required":
            self.manual_review_required = True
        return self


class TestPlan(BaseModel):
    """Structured test plan containing AI-proposed scenarios."""

    exploration_id: str | None = Field(
        default=None,
        description="Unique identifier of the saved exploration used to generate this plan, if applicable.",
    )
    url: str = Field(..., description="Target website URL provided by the user.")
    scope: str = Field(..., description="Requested testing scope.")
    model: str = Field(..., description="Gemini model used to generate the proposed plan.")
    inspection_performed: bool = Field(
        default=False,
        description="False when generated from URL/scope alone; True when backed by TinyFish exploration.",
    )
    exploration_status: Literal["completed", "partial", "failed"] | None = Field(
        default=None,
        description="Status of the underlying TinyFish exploration when inspection_performed is True.",
    )
    status: Literal["proposed"] = Field(
        default="proposed",
        description="Distinguishes unverified AI-proposed scenarios from executed/verified test results.",
    )
    disclaimer: str = Field(
        default=(
            "These test cases are AI-proposed scenarios generated from the URL and scope alone. "
            "TestPilot AI has not inspected, crawled, or verified the live website yet."
        ),
        description="Clear notice that generated scenarios are not verified website behavior.",
    )
    summary: str = Field(..., min_length=10, max_length=1000)
    test_cases: list[TestCase] = Field(..., min_length=1, max_length=12)

    @model_validator(mode="after")
    def _ensure_unique_test_ids(self) -> TestPlan:
        seen: set[str] = set()
        for idx, tc in enumerate(self.test_cases, start=1):
            candidate = tc.test_id.strip()
            if not candidate or candidate in seen:
                candidate = f"TC-{idx:03d}"
                while candidate in seen:
                    idx += 1
                    candidate = f"TC-{idx:03d}"
                tc.test_id = candidate
            seen.add(tc.test_id)
        return self


class TestExecutionRequest(BaseModel):
    """Request payload for executing selected deterministic test cases with Playwright."""

    exploration_id: str = Field(
        ...,
        min_length=8,
        max_length=64,
        description="Unique identifier of the saved exploration and generated test plan.",
        examples=["exp_cc4d12612bae438d"],
    )
    test_ids: list[str] = Field(
        ...,
        min_length=1,
        max_length=12,
        description="Explicit list of test_id values selected for deterministic execution.",
        examples=[["TC-001", "TC-003"]],
    )

    @field_validator("exploration_id", mode="before")
    @classmethod
    def _clean_execution_exploration_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("exploration_id must be a string.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("exploration_id must not be empty.")
        return cleaned

    @field_validator("test_ids", mode="before")
    @classmethod
    def _clean_test_ids(cls, value: object) -> list[str]:
        if not isinstance(value, list):
            raise ValueError("test_ids must be a list of test ID strings.")
        deduped: list[str] = []
        for item in value:
            cleaned = str(item or "").strip()
            if cleaned and cleaned not in deduped:
                deduped.append(cleaned)
        if not deduped:
            raise ValueError("At least one non-empty test_id must be selected for execution.")
        return deduped


class TestStepResult(BaseModel):
    """Outcome of a single controlled deterministic step inside Playwright execution."""

    step_number: int = Field(..., ge=1)
    instruction: str = Field(..., min_length=1, max_length=600)
    action: str = Field(..., min_length=1, max_length=80)
    target: str | None = Field(default=None, max_length=500)
    status: StepStatus
    expected: str | None = Field(default=None, max_length=600)
    actual: str | None = Field(default=None, max_length=600)
    duration_ms: float = Field(..., ge=0.0)
    error: str | None = Field(default=None, max_length=1000)
    error_category: StepErrorCategory | None = Field(default=None)


class TestExecutionResult(BaseModel):
    """Execution result for a single selected test case."""

    test_id: str = Field(..., min_length=2, max_length=40)
    title: str = Field(..., min_length=3, max_length=160)
    page_url: str | None = Field(default=None, max_length=2048)
    execution_readiness: ExecutionReadiness
    executed: bool = Field(
        ...,
        description="True when browser execution ran assertions; False if blocked or browser never launched.",
    )
    attempted: bool = Field(
        default=True,
        description="True when test was queued for Playwright execution; False if skipped by precheck/safety.",
    )
    completed: bool = Field(
        default=False,
        description="True when website verification actually completed (passed or failed assertion).",
    )
    status: ExecutionStatus
    verification_status: VerificationStatus = Field(
        ...,
        description="Remains 'proposed' unless website verification completed; then 'passed' or 'failed'.",
    )
    duration_ms: float = Field(..., ge=0.0)
    step_results: list[TestStepResult] = Field(default_factory=list)
    executed_assertions: list[str] = Field(
        default_factory=list,
        description="Assertions actually executed against the browser page during this run.",
    )
    skipped_or_unsupported_assertions: list[str] = Field(
        default_factory=list,
        description="Required assertions that were skipped, missing, or unsupported.",
    )
    actual_summary: str | None = Field(default=None, max_length=1000)
    expected_summary: str | None = Field(default=None, max_length=1000)
    screenshot_path: str | None = Field(default=None, max_length=500)
    screenshot_error: str | None = Field(
        default=None,
        max_length=500,
        description="Diagnostic error message if screenshot capture failed.",
    )
    error_details: str | None = Field(default=None, max_length=1500)
    failure_origin: FailureOrigin = Field(default="none")
    failure_classification: FailureClassification = Field(default="none")


class ExecutionSummary(BaseModel):
    """Aggregated summary for a deterministic Playwright execution run."""

    execution_id: str = Field(..., min_length=8, max_length=64)
    exploration_id: str = Field(..., min_length=8, max_length=64)
    url: str = Field(..., max_length=2048)
    requested_test_ids: list[str] = Field(..., min_length=1, max_length=12)
    total_requested: int = Field(..., ge=1)
    attempted_count: int = Field(default=0, ge=0)
    completed_count: int = Field(default=0, ge=0)
    executed_count: int = Field(..., ge=0)
    passed_count: int = Field(..., ge=0)
    failed_count: int = Field(..., ge=0)
    assertion_failure_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(..., ge=0)
    automation_error_count: int = Field(default=0, ge=0)
    executed_assertions_count: int = Field(default=0, ge=0)
    skipped_or_unsupported_assertions_count: int = Field(default=0, ge=0)
    event_loop_class: str | None = Field(default=None, max_length=120)
    total_duration_ms: float = Field(..., ge=0.0)
    results: list[TestExecutionResult] = Field(..., min_length=1)


RegenerationMode = Literal["evidence_only", "gemini_assisted"]


class RegenerateBlockedTestsRequest(BaseModel):
    """Request payload for failure-safe regeneration of blocked or failed test cases."""

    test_plan_id: str = Field(..., min_length=1, max_length=128)
    exploration_id: str | None = Field(default=None, min_length=8, max_length=64)
    execution_id: str | None = Field(default=None, min_length=8, max_length=64)
    test_ids: list[str] | None = Field(default=None, min_length=1, max_length=12)
    mode: RegenerationMode = Field(default="evidence_only")
    regenerate_passed: bool = Field(default=False)

    @field_validator("test_plan_id")
    @classmethod
    def validate_test_plan_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("test_plan_id must not be blank.")
        return cleaned

    @field_validator("exploration_id", "execution_id")
    @classmethod
    def validate_optional_ids(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("test_ids")
    @classmethod
    def validate_test_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [item.strip() for item in value if item and item.strip()]
        if not cleaned:
            raise ValueError("test_ids must include at least one non-empty test ID when provided.")
        return list(dict.fromkeys(cleaned))


class RegenerateBlockedTestsResponse(BaseModel):
    """Result of targeted, intent-preserving test-plan regeneration."""

    test_plan_id: str
    exploration_id: str
    mode: RegenerationMode
    targeted_test_ids: list[str]
    regenerated_test_ids: list[str]
    preserved_passed_test_ids: list[str]
    unchanged_test_ids: list[str]
    test_plan: TestPlan
