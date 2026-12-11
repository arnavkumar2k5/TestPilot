"""Shared evidence-grounding, controlled step compilation, and readiness enforcement."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from app.schemas.exploration import (
    ButtonInfo,
    CheckboxInfo,
    FieldInfo,
    FormInfo,
    HeadingInfo,
    LinkInfo,
    PageInfo,
    WebsiteExploration,
)
from app.schemas.test import StepErrorCategory, TestCase, TestStepResult

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,}")
_SELECTOR_IDENTIFIER_RE = re.compile(
    r"""(?:#([a-z0-9_-]+)|\[(?:name|id|type|href|placeholder|aria-label|data-testid)=['"]?([^'"\]]+)['"]?\]|:has-text\(['"]([^'"]+)['"]\))""",
    re.IGNORECASE,
)
_HREF_ATTR_RE = re.compile(r"""\[href\s*=\s*['"]([^'"]+)['"]\]""", re.IGNORECASE)
_NAME_ATTR_RE = re.compile(r"""\[name\s*=\s*['"]([^'"]+)['"]\]""", re.IGNORECASE)
_SELECTOR_TYPE_ATTR_RE = re.compile(r"""\[type\s*=\s*['"]([^'"]+)['"]\]""", re.IGNORECASE)
_SELECTOR_TAG_PREFIX_RE = re.compile(r"^\s*(input|button|select|textarea|a)(?:\b|[:.#\[])", re.IGNORECASE)
_BOILERPLATE_TOKENS = frozenset(
    {
        "div",
        "span",
        "html",
        "body",
        "input",
        "button",
        "select",
        "textarea",
        "form",
        "option",
        "label",
        "h1",
        "h2",
        "h3",
        "h4",
        "nav",
        "header",
        "footer",
        "main",
        "section",
        "type",
        "name",
        "value",
        "class",
        "href",
        "src",
        "css",
        "xpath",
        "has",
        "has-text",
        "text",
        "nth",
        "first",
        "last",
        "role",
        "data",
        "aria",
        "http",
        "https",
        "www",
        "com",
        "org",
        "net",
    }
)

_DISCLAIMER_NO_SUBMIT_RE = re.compile(
    r"\b(?:do\s+not|don't|never|without)\s+(?:submit|log\s*in|sign\s*in|enter\s+credentials)\b[^.;]*",
    re.IGNORECASE,
)
_CREDENTIAL_ENTRY_RE = re.compile(
    r"\b(?:enter|type|fill|insert|provide|supply|set)\b.{0,45}\b(?:username|password|credentials?|passcode|token|secret|search\s+term|query|text)\b"
    r"|\binput\b\s+(?:the\s+|a\s+|valid\s+|invalid\s+|dummy\s+|test\s+)?(?:username|password|credentials?|passcode|token|secret|search\s+term|query)\b",
    re.IGNORECASE,
)
_FORM_SUBMIT_RE = re.compile(
    r"(?:\bsubmit\s+(?:the\s+)?(?:login|auth|sign[\s-]?in)?\s*form\b|"
    r"\b(?:click|press|tap|trigger)\s+(?:the\s+)?(?:login|sign[\s-]?in|submit)\s*(?:button|btn)?\b|"
    r"\b(?:log\s*in|sign\s*in|sign\s*up|register)\s+(?:as|with|using)\b)",
    re.IGNORECASE,
)
_CHECKBOX_MUTATE_RE = re.compile(
    r"(?:\b(?:toggle|click)\s+(?:the\s+)?checkbox\b|^\s*(?:check|uncheck)\s+(?:the\s+)?checkbox\b|"
    r"\bselect\s+(?:an\s+)?option\b|\bchange\s+(?:the\s+)?dropdown\b)",
    re.IGNORECASE,
)
_DESTRUCTIVE_RE = re.compile(
    r"\b(?:delete|remove|destroy|drop|create|update|modify|purchase|checkout|pay)\b.{0,35}\b(?:account|user|item|record|data|order|entry)\b",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?:^|\s)(/[A-Za-z0-9_./-]*)(?=$|[\s.,;:!?)'\"])")
_QUOTED_TEXT_RE = re.compile(r"""['"]([^'"]{2,120})['"]""")
_SELECTOR_PREFIX_RE = re.compile(
    r"^(?:#|\.|\[|[a-z]+\[|[a-z]+#|[a-z]+\.|[a-z]+:has-text\(|h[1-6]\b|input\b|button\b|a\b|select\b|textarea\b|form\b)",
    re.IGNORECASE,
)
_CHECKBOX_ORDINAL_RE = re.compile(r"\bcheckbox\s*#?\s*(\d+)\b", re.IGNORECASE)

_NAV_VERBS_RE = re.compile(r"\b(?:open|navigate|go\s+to|visit|load|follow)\b", re.IGNORECASE)
_CLICK_LINK_RE = re.compile(r"\b(?:click|follow|activate)\b.{0,45}\blink\b", re.IGNORECASE)
_URL_ASSERT_RE = re.compile(r"\b(?:url|address|path|redirect|redirects)\b", re.IGNORECASE)
_HEADING_HIERARCHY_RE = re.compile(r"\b(?:hierarchy|followed\s+by|heading\s+order|skip[\s-]?to[\s-]?content|landmark|wcag|tab\s+order)\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"\b(?:heading|headings|subheading|subheadings|h1|h2|h3|header|banner)\b", re.IGNORECASE)
_CHECKBOX_RE = re.compile(r"\b(?:checkbox|checkboxes|checked|unchecked)\b", re.IGNORECASE)
_INPUT_RE = re.compile(
    r"\b(?:input|inputs|field|fields|textbox|username|password|placeholder|required|attribute|attributes|type=|dropdown|select)\b",
    re.IGNORECASE,
)
_BUTTON_RE = re.compile(r"\b(?:button|buttons)\b", re.IGNORECASE)
_REQUIRED_ATTR_RE = re.compile(r"\brequired\b", re.IGNORECASE)
_NOT_REQUIRED_ATTR_RE = re.compile(
    r"\bnot\s+required\b|\boptional\b(?:\s+(?:field|input|attribute))?\b",
    re.IGNORECASE,
)
_TYPE_ATTR_RE = re.compile(r"\btype\s*(?:=|attribute\b|is\s+['\"]?[a-z]+)", re.IGNORECASE)
_VAGUE_PHRASE_RE = re.compile(
    r"^(?:verify|check|test|confirm|ensure|validate)?\s*"
    r"(?:the\s+|that\s+)?(?:website|site|web\s*app|application|page|everything|all\s+elements?|all\s+features?|it)"
    r"(?:\s+(?:works?|loads?|renders?|functions?|behaves?|is\s+(?:correct|working|fine|okay|ok|good|properly)|as\s+expected)){1,2}[.!]?$",
    re.IGNORECASE,
)
_OBSERVABLE_CONCRETE_RE = re.compile(
    r"(?:heading|h[1-6]|input|field|textbox|button|link|checkbox|select|dropdown|form|url|path|redirect|"
    r"status|200|error|placeholder|required|label|title|text|section|landmark|nav|visible|checked|unchecked|/|https?://)",
    re.IGNORECASE,
)


_EXPECTED_UNSUPPORTED_RE = re.compile(
    r"(?:\b(?:heading\s+hierarchy|skip[\s-]?to[\s-]?content|skip\s+link|accessibility\s+(?:landmarks?|tree|structure)|structural\s+elements)\b|"
    r"\b(?:logs?\s+(?:the\s+)?user\s+in|authenticated\s+area|submits?\s+successfully|search\s+results?\s+(?:update|filter|display)|filters?\s+the\s+list)\b)",
    re.IGNORECASE,
)
_EXPECTED_INPUT_OR_FORM_RE = re.compile(
    r"\b(?:input|inputs|field|fields|username|password|placeholder|required|authentication\s+form|login\s+form|displays\s+(?:the\s+)?form)\b",
    re.IGNORECASE,
)
_EXPECTED_URL_NAV_RE = re.compile(
    r"\b(?:navigates?\s+to|lands?\s+on|redirects?\s+to|opens?\s+/|url\s+(?:is|matches|contains|changes))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CheckboxExpectation:
    ordinal: int | None
    label: str
    expected_checked: bool | None


@dataclass(frozen=True)
class OrderedCheckboxEvidence:
    order_established: bool
    items: list[CheckboxExpectation]
    block_reason: str | None = None
    error_category: StepErrorCategory | None = None


@dataclass(frozen=True)
class RequiredAssertion:
    kind: str
    description: str
    target_terms: tuple[str, ...] = ()
    expected_url: str | None = None
    ordinal: int | None = None


@dataclass
class CompiledAction:
    step_number: int
    instruction: str
    action: str
    target: str | None = None
    expected: str | None = None
    expected_url: str | None = None
    expected_text: str | None = None
    expected_texts: list[str] = field(default_factory=list)
    expected_tags: list[str | None] = field(default_factory=list)
    expected_button_tag: str | None = None
    expected_button_type: str | None = None
    expected_checked: bool | None = None
    expected_indices: list[int] = field(default_factory=list)
    expected_checked_list: list[bool | None] = field(default_factory=list)
    expected_total_count: int | None = None
    expected_fields: list[FieldInfo] = field(default_factory=list)
    check_required: bool = False
    check_not_required: bool = False
    check_placeholder: bool = False
    check_type: bool = False
    extra_targets: list[str] = field(default_factory=list)
    block_reason: str | None = None
    error_category: StepErrorCategory | None = None


_HEADING_TAG_PREFIX_RE = re.compile(r"^\s*(h[1-6])(?:\b|[:.#\[])", re.IGNORECASE)
_HAS_TEXT_RE = re.compile(r":has-text\(\s*['\"]([^'\"]+)['\"]\s*\)", re.IGNORECASE)


def extract_heading_selector_tag(selector: str) -> str | None:
    """Return the heading tag level (h1..h6) implied by a heading selector, if any."""
    match = _HEADING_TAG_PREFIX_RE.match(selector or "")
    return match.group(1).lower() if match else None


def validate_heading_selector_evidence(
    selector: str,
    *,
    expected_text: str | None,
    heading_items: list[HeadingInfo],
    page_headings: list[str],
    current_page_url: str,
) -> tuple[str | None, str | None, str | None, StepErrorCategory | None]:
    """Validate that a heading selector matches structured explicit_dom evidence on current_page_url.

    Returns (verified_tag, resolved_heading_text, block_reason, error_category).
    """
    requested_tag = extract_heading_selector_tag(selector)
    has_text_match = _HAS_TEXT_RE.search(selector or "")
    sel_text = " ".join(has_text_match.group(1).split()).strip() if has_text_match else None
    target_text = " ".join((expected_text or sel_text or "").split()).strip() or None

    if not target_text:
        if not requested_tag:
            return (
                None,
                None,
                f"Heading selector '{selector}' has neither explicit heading text nor tag level.",
                "missing_evidence",
            )
        explicit_by_tag = [
            h
            for h in heading_items
            if h.tag == requested_tag and h.tag_evidence == "explicit_dom"
        ]
        if len(explicit_by_tag) == 1:
            return requested_tag, explicit_by_tag[0].text, None, None
        if len(explicit_by_tag) > 1:
            return (
                None,
                None,
                f"Generic heading selector '{selector}' matches multiple <{requested_tag}> headings on '{current_page_url}'.",
                "ambiguous_element",
            )
        return (
            None,
            None,
            f"Heading selector '{selector}' lacks explicit_dom <{requested_tag}> evidence on '{current_page_url}'.",
            "unverified_expectation",
        )

    target_lower = target_text.lower()
    # Deduplicate exact identical heading records safely while keeping distinct tags/provenances visible.
    deduped_items: list[HeadingInfo] = []
    seen_heading_sigs: set[tuple[str, str | None, str]] = set()
    for h in heading_items:
        sig = (h.text.strip().lower(), h.tag, h.tag_evidence)
        if sig not in seen_heading_sigs:
            seen_heading_sigs.add(sig)
            deduped_items.append(h)

    matching_items = [
        h
        for h in deduped_items
        if h.text.strip().lower() == target_lower
    ]
    if not matching_items:
        matching_items = [
            h
            for h in deduped_items
            if target_lower in h.text.strip().lower() or h.text.strip().lower() in target_lower
        ]

    if matching_items:
        distinct_tags = sorted({h.tag for h in matching_items if h.tag})
        if len(distinct_tags) > 1:
            return (
                None,
                None,
                f"Conflicting heading tag evidence for '{target_text}' on '{current_page_url}' ([{', '.join(distinct_tags)}]); downgraded to manual review.",
                "ambiguous_element",
            )
        if any(h.tag_evidence == "unknown" for h in matching_items) and len(matching_items) > 1:
            return (
                None,
                None,
                f"Conflicting/uncertain heading evidence for '{target_text}' on '{current_page_url}'; downgraded to manual review.",
                "ambiguous_element",
            )

    if not matching_items:
        if requested_tag:
            in_page_headings = any(
                target_lower == h.strip().lower() or target_lower in h.strip().lower()
                for h in page_headings
            )
            if in_page_headings:
                return (
                    None,
                    None,
                    f"Heading '{target_text}' on '{current_page_url}' lacks explicit_dom tag provenance; cannot verify '{selector}' (<{requested_tag}>) deterministically.",
                    "unverified_expectation",
                )
            return (
                None,
                None,
                f"Heading '{target_text}' was not found in structured exploration evidence for '{current_page_url}'.",
                "missing_evidence",
            )
        # Non-tagged heading selector: still verify unique presence on current_page_url.
        text_matches = [
            h for h in page_headings if target_lower == h.strip().lower() or target_lower in h.strip().lower()
        ]
        if len(text_matches) == 1:
            return None, text_matches[0], None, None
        if not text_matches:
            return (
                None,
                None,
                f"Heading '{target_text}' was not found in exploration evidence on '{current_page_url}'.",
                "missing_evidence",
            )
        return (
            None,
            None,
            f"Heading '{target_text}' matched multiple headings on '{current_page_url}'; ambiguous target blocked.",
            "ambiguous_element",
        )

    if requested_tag:
        explicit_matching = [
            h for h in matching_items if h.tag_evidence == "explicit_dom"
        ]
        if not explicit_matching:
            raw_tags = sorted({f"<{h.tag}> ({h.tag_evidence})" if h.tag else f"unknown ({h.tag_evidence})" for h in matching_items})
            return (
                None,
                None,
                f"Heading '{target_text}' on '{current_page_url}' has unverified tag evidence [{', '.join(raw_tags)}]; cannot verify '{selector}' (<{requested_tag}>) deterministically.",
                "unverified_expectation",
            )
        exact_tag_matches = [h for h in explicit_matching if h.tag == requested_tag]
        if not exact_tag_matches:
            observed_tags = sorted({h.tag or "unknown" for h in explicit_matching})
            return (
                None,
                None,
                f"Heading selector '{selector}' specifies <{requested_tag}>, which contradicts explicit_dom heading tag <{', '.join(observed_tags)}> for '{target_text}' on '{current_page_url}'.",
                "unverified_expectation",
            )
        if len(exact_tag_matches) > 1:
            return (
                None,
                None,
                f"Heading selector '{selector}' matches multiple explicit_dom <{requested_tag}> headings for '{target_text}' on '{current_page_url}'.",
                "ambiguous_element",
            )
        return requested_tag, exact_tag_matches[0].text, None, None

    if len(matching_items) > 1:
        return (
            None,
            None,
            f"Heading '{target_text}' matched multiple headings on '{current_page_url}'; ambiguous target blocked.",
            "ambiguous_element",
        )
    return matching_items[0].tag if matching_items[0].tag_evidence == "explicit_dom" else None, matching_items[0].text, None, None


def validate_field_attribute_evidence(
    matched_fields: list[FieldInfo],
    *,
    check_required: bool,
    check_not_required: bool,
    check_placeholder: bool,
    check_type: bool = False,
) -> str | None:
    """Return a block reason when asserted input attributes lack explicit_dom provenance."""
    if not (check_required or check_not_required or check_placeholder or check_type):
        return None
    if not matched_fields:
        return (
            "Asserted input attribute(s) (required/placeholder/type) are not backed by "
            "structured FieldInfo with explicit DOM provenance."
        )
    for fld in matched_fields:
        label = fld.name or "input"
        if check_required and (fld.required_evidence != "explicit_dom" or fld.required is not True):
            return (
                f"Field '{label}' required attribute assertion is not backed by explicit_dom evidence "
                f"(required={fld.required!r}, required_evidence={fld.required_evidence!r})."
            )
        if check_not_required and (fld.required_evidence != "explicit_dom" or fld.required is not False):
            return (
                f"Field '{label}' not-required attribute assertion is not backed by explicit_dom evidence "
                f"(required={fld.required!r}, required_evidence={fld.required_evidence!r})."
            )
        if check_placeholder and (fld.placeholder_evidence != "explicit_dom" or not fld.placeholder):
            return (
                f"Field '{label}' placeholder assertion is not backed by explicit_dom evidence "
                f"(placeholder={fld.placeholder!r}, placeholder_evidence={fld.placeholder_evidence!r})."
            )
        if check_type and (fld.type_evidence != "explicit_dom" or not fld.type):
            return (
                f"Field '{label}' type assertion is not backed by explicit_dom evidence "
                f"(type={fld.type!r}, type_evidence={fld.type_evidence!r})."
            )
    return None


def _has_conflicting_fields(candidates: list[FieldInfo]) -> str | None:
    """Return a diagnostic message if candidate FieldInfo records disagree on tag, type, required, or placeholder."""
    if len(candidates) <= 1:
        return None
    tags = {(f.tag or "").lower() for f in candidates if f.tag}
    types = {(f.type or "").lower() for f in candidates if f.type}
    reqs = {f.required for f in candidates if f.required is not None}
    placeholders = {f.placeholder.strip() for f in candidates if f.placeholder}
    if len(tags) > 1 or len(types) > 1 or len(reqs) > 1 or len(placeholders) > 1:
        name = next((f.name for f in candidates if f.name), "input")
        return f"Conflicting field attribute records for '{name}' (tags={sorted(tags)}, types={sorted(types)})."
    return None


def validate_input_selector_evidence(
    selectors: list[str],
    *,
    matched_fields: list[FieldInfo],
    all_fields: list[FieldInfo],
    buttons: list[ButtonInfo],
    current_page_url: str,
) -> tuple[str | None, StepErrorCategory | None]:
    """Validate that input selectors use only verified DOM tag, name, type, and non-button evidence."""
    button_labels = {
        " ".join(b.text.split()).lower()
        for b in buttons
        if b.text and b.text.strip()
    }
    for sel in selectors:
        tag_match = _SELECTOR_TAG_PREFIX_RE.match(sel or "")
        req_tag = tag_match.group(1).lower() if tag_match else None
        name_match = _NAME_ATTR_RE.search(sel or "")
        req_name = name_match.group(1).strip() if name_match else None
        type_match = _SELECTOR_TYPE_ATTR_RE.search(sel or "")
        req_type = type_match.group(1).strip().lower() if type_match else None

        candidates: list[FieldInfo]
        if req_name:
            candidates = [f for f in all_fields if f.name and f.name.strip().lower() == req_name.lower()]
            if not candidates:
                if req_name.lower() in button_labels:
                    return (
                        f"Selector '{sel}' treats button label '{req_name}' as an input [name] attribute without explicit_dom field evidence.",
                        "unverified_expectation",
                    )
                return (
                    f"Input selector '{sel}' references [name='{req_name}'] not grounded on '{current_page_url}'.",
                    "missing_evidence",
                )
            conflict = _has_conflicting_fields(candidates)
            if conflict:
                return f"{conflict} Cannot execute '{sel}' on '{current_page_url}'.", "ambiguous_element"
            if any(f.name_evidence != "explicit_dom" for f in candidates):
                ev = candidates[0].name_evidence
                return (
                    f"Input selector '{sel}' uses [name='{req_name}'] with provenance '{ev}' rather than 'explicit_dom'; downgraded to manual review.",
                    "unverified_expectation",
                )
        else:
            candidates = list(matched_fields)
            if req_type and not candidates:
                candidates = [f for f in all_fields if f.type and f.type.strip().lower() == req_type]
            conflict = _has_conflicting_fields(candidates)
            if conflict:
                return f"{conflict} Cannot execute '{sel}' on '{current_page_url}'.", "ambiguous_element"

        if req_type:
            if not candidates:
                return (
                    f"Input selector '{sel}' requires type='{req_type}' without grounded field evidence on '{current_page_url}'.",
                    "missing_evidence",
                )
            target_fld = candidates[0]
            if target_fld.type_evidence != "explicit_dom" or (target_fld.type or "").lower() != req_type:
                return (
                    f"Input selector '{sel}' type='{req_type}' lacks matching explicit_dom type evidence "
                    f"(type={target_fld.type!r}, type_evidence={target_fld.type_evidence!r}).",
                    "unverified_expectation",
                )

        if req_tag and candidates:
            target_fld = candidates[0]
            if target_fld.tag_evidence != "explicit_dom":
                return (
                    f"Input selector '{sel}' expects <{req_tag}> without explicit_dom tag provenance "
                    f"(tag={target_fld.tag!r}, tag_evidence={target_fld.tag_evidence!r}).",
                    "unverified_expectation",
                )
            if target_fld.tag and target_fld.tag.lower() != req_tag:
                return (
                    f"Input selector '{sel}' expects <{req_tag}>, which conflicts with grounded <{target_fld.tag}> on '{current_page_url}'.",
                    "unverified_expectation",
                )

    return None, None


def validate_button_selector_evidence(
    selector: str,
    *,
    expected_text: str | None,
    buttons: list[ButtonInfo],
    forms: list[FormInfo],
    current_page_url: str,
) -> tuple[str | None, str | None, str | None, str | None, StepErrorCategory | None]:
    """Validate button selector tag (<button> vs <input>), type, and label provenance.

    Returns (expected_tag, expected_type, resolved_text, block_reason, error_category).
    """
    tag_match = _SELECTOR_TAG_PREFIX_RE.match(selector or "")
    req_tag = tag_match.group(1).lower() if tag_match else None
    type_match = _SELECTOR_TYPE_ATTR_RE.search(selector or "")
    req_type = type_match.group(1).strip().lower() if type_match else None
    has_text_match = _HAS_TEXT_RE.search(selector or "")
    sel_text = " ".join(has_text_match.group(1).split()).strip() if has_text_match else None
    target_text = " ".join((expected_text or sel_text or "").split()).strip() or None

    matching: list[ButtonInfo] = []
    if target_text:
        t_low = target_text.lower()
        matching = [b for b in buttons if b.text and b.text.strip().lower() == t_low]
        if not matching:
            matching = [
                b for b in buttons
                if b.text and (t_low in b.text.strip().lower() or b.text.strip().lower() in t_low)
            ]
    elif len(buttons) == 1:
        matching = [buttons[0]]
    elif req_type:
        matching = [b for b in buttons if b.button_type and b.button_type.lower() == req_type]

    if not matching:
        has_legacy_form_label = any(
            f.submit_button_label and (not target_text or target_text.lower() in f.submit_button_label.lower())
            for f in forms
        )
        if has_legacy_form_label or buttons:
            return (
                None,
                None,
                None,
                f"Button selector '{selector}' on '{current_page_url}' lacks verified explicit_dom ButtonInfo evidence.",
                "unverified_expectation",
            )
        return (
            None,
            None,
            None,
            f"Button '{target_text or selector}' was not found in structured exploration evidence on '{current_page_url}'.",
            "missing_evidence",
        )

    distinct_tags = {(b.tag or "").lower() for b in matching if b.tag}
    distinct_types = {(b.button_type or "").lower() for b in matching if b.button_type}
    if len(distinct_tags) > 1 or len(distinct_types) > 1 or len(matching) > 1:
        return (
            None,
            None,
            None,
            f"Ambiguous or conflicting button evidence for '{target_text or selector}' on '{current_page_url}'.",
            "ambiguous_element",
        )

    btn = matching[0]
    if req_tag:
        if btn.tag and btn.tag.lower() != req_tag:
            return (
                None,
                None,
                None,
                f"Button selector '{selector}' expects <{req_tag}>, but grounded DOM element is <{btn.tag}>.",
                "unverified_expectation",
            )
        if btn.tag_evidence != "explicit_dom":
            return (
                None,
                None,
                None,
                f"Button selector '{selector}' <{req_tag}> lacks explicit_dom tag provenance (tag_evidence='{btn.tag_evidence}').",
                "unverified_expectation",
            )

    if req_type:
        if btn.button_type and btn.button_type.lower() != req_type:
            return (
                None,
                None,
                None,
                f"Button selector '{selector}' expects type='{req_type}', but grounded DOM element has type='{btn.button_type}'.",
                "unverified_expectation",
            )
        if btn.button_type_evidence != "explicit_dom":
            return (
                None,
                None,
                None,
                f"Button selector '{selector}' type='{req_type}' lacks explicit_dom provenance (button_type_evidence='{btn.button_type_evidence}').",
                "unverified_expectation",
            )

    if target_text and btn.text_evidence != "explicit_dom":
        return (
            None,
            None,
            None,
            f"Button text '{target_text}' lacks explicit_dom provenance (text_evidence='{btn.text_evidence}').",
            "unverified_expectation",
        )

    verified_tag = btn.tag.lower() if (btn.tag and btn.tag_evidence == "explicit_dom") else None
    verified_type = btn.button_type.lower() if (btn.button_type and btn.button_type_evidence == "explicit_dom") else None
    return verified_tag, verified_type, (btn.text or target_text), None, None


def extract_meaningful_tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _BOILERPLATE_TOKENS}


def normalized_url_key(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        path = parsed.path.rstrip("/") or "/"
        query = f"?{parsed.query}" if parsed.query else ""
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}{query}"
    return url.strip().rstrip("/") or "/"


def same_origin(url_a: str, url_b: str) -> bool:
    """Return True if both URLs share the exact normalized HTTP(S) scheme, host, and effective port."""
    pa = urlsplit(url_a.strip())
    pb = urlsplit(url_b.strip())
    if pa.scheme.lower() not in {"http", "https"} or pb.scheme.lower() not in {"http", "https"}:
        return False
    if pa.scheme.lower() != pb.scheme.lower():
        return False
    host_a = (pa.hostname or "").strip().lower().rstrip(".")
    host_b = (pb.hostname or "").strip().lower().rstrip(".")
    if not host_a or not host_b or host_a != host_b:
        return False
    default_port = 443 if pa.scheme.lower() == "https" else 80
    return (pa.port or default_port) == (pb.port or default_port)


def _collect_button_evidence_strings(btn: ButtonInfo, evidence_strings: list[str]) -> None:
    for val in (btn.text, btn.tag, btn.button_type, btn.form_name, btn.element_type, btn.location_or_context):
        if val:
            evidence_strings.append(val)


def _collect_field_evidence_strings(field: FieldInfo, evidence_strings: list[str]) -> None:
    for val in (field.tag, field.name, field.type, field.placeholder):
        if val:
            evidence_strings.append(val)
    if field.required is True:
        evidence_strings.append("required")


def _collect_form_evidence_strings(form: FormInfo, evidence_strings: list[str], *, include_page_url: bool) -> None:
    vals: list[str | None] = [
        form.form_name,
        form.form_id,
        form.submit_button_label,
        form.submit_button_tag,
        form.submit_button_type,
    ]
    if include_page_url:
        vals.append(form.page_url)
    for val in vals:
        if val:
            evidence_strings.append(val)
    for field in form.fields:
        _collect_field_evidence_strings(field, evidence_strings)


def build_evidence_index(exploration: WebsiteExploration) -> tuple[dict[str, str], set[str], set[str]]:
    """Build inspected-URL map, exact lowercased evidence strings, and meaningful tokens."""
    inspected_urls: dict[str, str] = {}
    root_key = normalized_url_key(exploration.url)
    inspected_urls[root_key] = exploration.url
    for page in exploration.pages:
        inspected_urls[normalized_url_key(page.url)] = page.url

    evidence_strings: list[str] = [exploration.url]
    if exploration.title:
        evidence_strings.append(exploration.title)
    if exploration.description:
        evidence_strings.append(exploration.description)

    for nav in exploration.navigation:
        for val in (nav.text, nav.url, nav.page_url):
            if val:
                evidence_strings.append(val)

    for link in exploration.links:
        for val in (link.text, link.url, link.page_url):
            if val:
                evidence_strings.append(val)

    for btn in exploration.buttons:
        _collect_button_evidence_strings(btn, evidence_strings)

    for form in exploration.forms:
        _collect_form_evidence_strings(form, evidence_strings, include_page_url=True)

    for page in exploration.pages:
        evidence_strings.append(page.url)
        if page.title:
            evidence_strings.append(page.title)
        if page.description:
            evidence_strings.append(page.description)
        evidence_strings.extend(page.headings)
        for h_item in page.heading_items:
            if h_item.text:
                evidence_strings.append(h_item.text)
        for link in page.links:
            for val in (link.text, link.url):
                if val:
                    evidence_strings.append(val)
        for btn in page.buttons:
            _collect_button_evidence_strings(btn, evidence_strings)
        for form in page.forms:
            _collect_form_evidence_strings(form, evidence_strings, include_page_url=False)
        for field in getattr(page, "inputs", []) or []:
            _collect_field_evidence_strings(field, evidence_strings)
        for cb in page.checkbox_items:
            for val in (cb.label, cb.selector, cb.tag):
                if val:
                    evidence_strings.append(val)
        evidence_strings.extend(page.interactive_elements)
        evidence_strings.extend(page.page_sections)

    evidence_strings.extend(exploration.interactive_elements)
    evidence_strings.extend(exploration.page_sections)
    evidence_strings.extend(exploration.accessibility_notes)
    evidence_strings.extend(exploration.discovered_routes)

    exact_lower: set[str] = set()
    evidence_tokens: set[str] = set()
    for text in evidence_strings:
        cleaned = " ".join(text.split()).lower()
        if cleaned:
            exact_lower.add(cleaned)
            evidence_tokens.update(extract_meaningful_tokens(cleaned))

    return inspected_urls, exact_lower, evidence_tokens


def is_grounded_item(
    candidate: str,
    *,
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> bool:
    cleaned = " ".join(candidate.split()).lower()
    if not cleaned:
        return False
    if cleaned in exact_lower:
        return True

    selector_matches = _SELECTOR_IDENTIFIER_RE.findall(cleaned)
    if selector_matches:
        identifier_tokens: set[str] = set()
        has_root_path = False
        for groups in selector_matches:
            for captured in groups:
                if captured:
                    if captured.strip() == "/":
                        has_root_path = True
                    identifier_tokens.update(extract_meaningful_tokens(captured))
        if not identifier_tokens:
            return has_root_path and ("/" in exact_lower or any(u.endswith("/") for u in exact_lower))
        return identifier_tokens.issubset(evidence_tokens)

    tokens = extract_meaningful_tokens(cleaned)
    if not tokens:
        return False
    return bool(tokens & evidence_tokens)


def inspected_url_map(exploration: WebsiteExploration) -> dict[str, str]:
    urls: dict[str, str] = {normalized_url_key(exploration.url): exploration.url}
    for page in exploration.pages:
        urls[normalized_url_key(page.url)] = page.url
    return urls


def find_page_info(exploration: WebsiteExploration, page_url: str | None) -> PageInfo | None:
    if not page_url:
        return None
    target_key = normalized_url_key(page_url)
    for page in exploration.pages:
        if normalized_url_key(page.url) == target_key:
            return page
    return None


def _source_page_links(
    exploration: WebsiteExploration,
    *,
    source_page_url: str,
    page_info: PageInfo | None,
) -> list[LinkInfo]:
    """Collect grounded LinkInfo records originating from source_page_url."""
    source_key = normalized_url_key(source_page_url)
    root_key = normalized_url_key(exploration.url)
    collected: list[LinkInfo] = []
    seen: set[tuple[str, str]] = set()

    def _add(link: LinkInfo, *, default_source_key: str) -> None:
        link_source = normalized_url_key(link.page_url) if link.page_url else default_source_key
        if link_source != source_key:
            return
        dedupe_key = ((link.text or "").strip().lower(), (link.url or "").strip())
        if dedupe_key not in seen:
            seen.add(dedupe_key)
            collected.append(link)

    if page_info:
        for lnk in page_info.links:
            _add(lnk, default_source_key=source_key)
    for lnk in exploration.links:
        _add(lnk, default_source_key=root_key)
    for nav in exploration.navigation:
        _add(nav, default_source_key=source_key)
    return collected


def extract_ordered_checkbox_evidence(
    exploration: WebsiteExploration,
    page_info: PageInfo | None,
) -> OrderedCheckboxEvidence:
    """Establish checkbox ordering ONLY when exploration explicitly records sequential ordinals and states."""
    if page_info and page_info.checkbox_items:
        items = list(page_info.checkbox_items)
        parsed_struct = [
            CheckboxExpectation(
                ordinal=cb.order,
                label=cb.label or cb.selector or f"Checkbox {cb.order or idx + 1}",
                expected_checked=cb.checked,
            )
            for idx, cb in enumerate(items)
        ]
        expected_seq = list(range(1, len(items) + 1))
        ordinals = [cb.order for cb in items]
        if ordinals != expected_seq or len(set(ordinals)) != len(ordinals):
            return OrderedCheckboxEvidence(
                order_established=False,
                items=parsed_struct,
                block_reason="Checkbox order is missing, duplicate, or non-sequential; cannot target nth checkbox deterministically.",
                error_category="ambiguous_element",
            )
        if any(
            cb.order_evidence != "explicit_dom"
            or cb.checked is None
            or cb.checked_evidence != "explicit_dom"
            or (cb.tag or "").lower() != "input"
            or cb.tag_evidence != "explicit_dom"
            for cb in items
        ):
            return OrderedCheckboxEvidence(
                order_established=False,
                items=parsed_struct,
                block_reason="Checkbox order, tag, or default state lacks explicit_dom evidence; downgraded to manual review.",
                error_category="unverified_expectation",
            )
        return OrderedCheckboxEvidence(order_established=True, items=parsed_struct)

    entries: list[str] = []
    if page_info and page_info.interactive_elements:
        entries = list(page_info.interactive_elements)
    elif page_info is None:
        entries = list(exploration.interactive_elements)
    else:
        page_path = (urlsplit(page_info.url).path or "/").rstrip("/") or "/"
        prefix = f"[{page_path}]"
        entries = [
            el for el in exploration.interactive_elements
            if el.strip().lower().startswith(prefix.lower())
        ]

    parsed: list[CheckboxExpectation] = []
    for raw in entries:
        lower = raw.lower()
        if "checkbox" not in lower:
            continue
        ord_match = _CHECKBOX_ORDINAL_RE.search(lower)
        ordinal = int(ord_match.group(1)) if ord_match else None
        expected_checked: bool | None = None
        if "unchecked" in lower or "not checked" in lower:
            expected_checked = False
        elif "checked" in lower:
            expected_checked = True
        parsed.append(CheckboxExpectation(ordinal=ordinal, label=raw, expected_checked=expected_checked))

    if not parsed:
        return OrderedCheckboxEvidence(order_established=False, items=[])

    ordinals = [item.ordinal for item in parsed]
    expected_seq = list(range(1, len(parsed) + 1))
    order_established = (
        ordinals == expected_seq
        and all(item.expected_checked is not None for item in parsed)
    )
    return OrderedCheckboxEvidence(order_established=order_established, items=parsed)


def is_forbidden_unsafe_step(instruction: str) -> str | None:
    """Return a clear block reason if a step tries to submit credentials or mutate state."""
    sanitized = _DISCLAIMER_NO_SUBMIT_RE.sub(" ", instruction).strip()
    if not sanitized:
        return None

    lower = sanitized.lower()
    is_read_only_check = bool(
        re.match(
            r"^\s*(?:verify|inspect|observe|confirm|assert|locate|find|check\s+(?:if|whether|that|the\s+default|visibility|presence))\b",
            lower,
        )
    )

    if _CREDENTIAL_ENTRY_RE.search(sanitized):
        # Allow pure read-only attribute checks like "Verify username input is present with type password".
        is_readonly_attr_phrase = is_read_only_check and bool(
            re.search(r"\bwith\s+type\s+(?:text|password)\b", lower)
            and not re.search(r"\b(?:enter|fill|insert|provide|supply|set)\b", lower)
        )
        if not is_readonly_attr_phrase:
            return "Blocked credential/input entry in Phase 4 read-only deterministic execution."
    if _FORM_SUBMIT_RE.search(sanitized):
        if not (
            is_read_only_check
            and re.search(r"\b(?:visible|visibility|present|displayed|label|button)\b", lower)
            and "click" not in lower
        ):
            return "Blocked form submission or login button click in Phase 4."
    if _CHECKBOX_MUTATE_RE.search(sanitized):
        return "Blocked state-changing control interaction in Phase 4."
    if _DESTRUCTIVE_RE.search(sanitized) and not is_read_only_check:
        return "Blocked potentially destructive or state-changing action in Phase 4."
    return None


def extract_grounded_selectors(
    locator_hints: list[str],
    *,
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> list[str]:
    valid: list[str] = []
    for hint in locator_hints:
        cleaned = hint.strip()
        if not cleaned or not _SELECTOR_PREFIX_RE.match(cleaned):
            continue
        if is_grounded_item(cleaned, exact_lower=exact_lower, evidence_tokens=evidence_tokens):
            valid.append(cleaned)
    return valid


def _resolve_inspected_url_from_step(
    instruction: str,
    *,
    base_url: str,
    inspected_urls: dict[str, str],
    source_links: list[LinkInfo],
    exploration_root_url: str,
) -> tuple[str | None, str | None, StepErrorCategory | None]:
    """Resolve an inspected same-origin URL from explicit URL, path, or grounded source link text."""
    for match in _URL_RE.findall(instruction):
        cleaned = match.rstrip(".,;:!?)")
        if not same_origin(cleaned, exploration_root_url):
            return None, f"Blocked cross-origin URL '{cleaned}'.", "safety_blocked"
        key = normalized_url_key(cleaned)
        if key in inspected_urls:
            return inspected_urls[key], None, None
        return None, f"Target URL '{cleaned}' was not among inspected pages.", "ambiguous_element"

    for match in _PATH_RE.findall(instruction):
        resolved = urljoin(base_url, match.strip())
        key = normalized_url_key(resolved)
        if key in inspected_urls:
            return inspected_urls[key], None, None
        return None, f"Route '{match.strip()}' was not among inspected pages.", "ambiguous_element"

    lower = instruction.lower()
    # Check longest link labels first to match specific labels accurately.
    for link in sorted(source_links, key=lambda l: len(l.text or ""), reverse=True):
        if not (link.text and link.url):
            continue
        if link.text.strip().lower() in lower:
            resolved = urljoin(base_url, link.url)
            if link.link_type == "external" or not same_origin(resolved, exploration_root_url):
                return None, f"Blocked external or cross-origin link '{resolved}'.", "safety_blocked"
            key = normalized_url_key(resolved)
            if key in inspected_urls:
                return inspected_urls[key], None, None
            return None, f"Link destination '{resolved}' was not an inspected public URL.", "ambiguous_element"

    return None, None, None


def _resolve_grounded_link_navigation(
    instruction: str,
    *,
    selector: str,
    base_url: str,
    inspected_urls: dict[str, str],
    source_links: list[LinkInfo],
    exploration_root_url: str,
) -> tuple[str | None, str | None, StepErrorCategory | None]:
    """Validate that BOTH the source link and its same-origin inspected destination are grounded cleanly."""
    candidate_url, err_msg, err_cat = _resolve_inspected_url_from_step(
        instruction,
        base_url=base_url,
        inspected_urls=inspected_urls,
        source_links=source_links,
        exploration_root_url=exploration_root_url,
    )
    if err_msg:
        return None, err_msg, err_cat

    href_match = _HREF_ATTR_RE.search(selector)
    if href_match:
        href_val = href_match.group(1).strip()
        resolved_href = urljoin(base_url, href_val)
        if not same_origin(resolved_href, exploration_root_url):
            return None, f"Blocked cross-origin link selector destination '{resolved_href}'.", "safety_blocked"
        href_key = normalized_url_key(resolved_href)
        if href_key not in inspected_urls:
            return None, f"Link navigation destination '{resolved_href}' was not an inspected public URL.", "ambiguous_element"
        candidate_url = inspected_urls[href_key]

    if not candidate_url:
        return None, "Link navigation destination was not an inspected public URL.", "ambiguous_element"

    has_text_match = _HAS_TEXT_RE.search(selector or "")
    selector_label = " ".join(has_text_match.group(1).split()).strip().lower() if has_text_match else None
    lower_instr = instruction.lower()

    # Determine explicit visible label referenced by selector or instruction when present.
    matched_text_links = [
        lnk for lnk in source_links
        if lnk.text and (
            (selector_label and lnk.text.strip().lower() == selector_label)
            or (not selector_label and lnk.text.strip().lower() in lower_instr)
        )
    ]
    if selector_label and not matched_text_links:
        return (
            None,
            f"Link selector text '{selector_label}' was not found among links on '{base_url}'.",
            "missing_evidence",
        )
    if matched_text_links:
        distinct_dests = {
            normalized_url_key(urljoin(base_url, lnk.url))
            for lnk in matched_text_links
            if lnk.url
        }
        if len(distinct_dests) > 1:
            return (
                None,
                f"Conflicting href destinations found on '{base_url}' for link text '{matched_text_links[0].text}'.",
                "ambiguous_element",
            )

    dest_key = normalized_url_key(candidate_url)
    same_dest_links = [
        lnk for lnk in source_links
        if lnk.link_type != "external"
        and lnk.url
        and normalized_url_key(urljoin(base_url, lnk.url)) == dest_key
        and same_origin(urljoin(base_url, lnk.url), exploration_root_url)
    ]
    if not same_dest_links:
        return (
            None,
            f"Navigation destination '{candidate_url}' lacked a grounded internal link on source page '{base_url}'.",
            "missing_evidence",
        )

    # Check if selector or instruction specifies a text label: require text + href belong to the SAME LinkInfo record.
    if matched_text_links:
        same_record = [
            lnk for lnk in matched_text_links
            if lnk.url
            and lnk.link_type != "external"
            and normalized_url_key(urljoin(base_url, lnk.url)) == dest_key
            and same_origin(urljoin(base_url, lnk.url), exploration_root_url)
        ]
        if not same_record:
            return (
                None,
                f"Link text and href '{candidate_url}' do not belong to the same grounded LinkInfo on '{base_url}'.",
                "ambiguous_element",
            )
        target_links = same_record
    else:
        target_links = same_dest_links

    # Reject unknown/inferred href provenance when selector relies on [href=...] or anchor navigation.
    if all(lnk.href_evidence in {"unknown", "inferred"} for lnk in target_links):
        return (
            None,
            f"Link href to '{candidate_url}' on '{base_url}' has unverified provenance ('{target_links[0].href_evidence}').",
            "unverified_expectation",
        )

    return candidate_url, None, None


def _selector_matches_kind(selector: str, kind: str) -> bool:
    s = selector.lower()
    if kind == "heading":
        return any(s.startswith(prefix) for prefix in ("h1", "h2", "h3", "h4", "h5", "h6"))
    if kind == "checkbox":
        if any(s.startswith(prefix) for prefix in ("h1", "h2", "h3", "h4", "h5", "h6")) or s.startswith("a") or "[href" in s:
            return False
        return (
            ("input" in s and "checkbox" in s)
            or "role='checkbox'" in s
            or 'role="checkbox"' in s
            or (s.startswith(("#", ".")) and "checkbox" in s)
        )
    if kind == "input":
        return (
            ("input" in s or "textarea" in s or "select" in s or s.startswith("#") or "[name=" in s)
            and "checkbox" not in s
            and "button" not in s
        )
    if kind == "button":
        return "button" in s or "[type='submit']" in s or '[type="submit"]' in s
    if kind == "link":
        return s.startswith("a") or "[href" in s
    return False


def _match_grounded_selectors(
    instruction: str,
    grounded_selectors: list[str],
    *,
    kind: str,
    fallback_terms: list[str] | None = None,
) -> list[str]:
    lower = instruction.lower()
    candidates = [sel for sel in grounded_selectors if _selector_matches_kind(sel, kind)]
    if not candidates:
        return []

    if kind == "checkbox":
        step_ords = _CHECKBOX_ORDINAL_RE.findall(lower)
        if step_ords:
            ord_num = step_ords[0]
            ord_matched = [
                sel
                for sel in candidates
                if re.search(rf"(?:nth-of-type|nth-child)\(\s*{ord_num}\s*\)|#\w*{ord_num}\b", sel.lower())
            ]
            if ord_matched:
                return ord_matched

    term_matched: list[str] = []
    search_terms = [t.lower() for t in (fallback_terms or []) if t]
    for sel in candidates:
        sel_lower = sel.lower()
        ident_matches = re.findall(r"[a-z0-9_-]{2,}", sel_lower)
        non_tag_tokens = [
            tok for tok in ident_matches
            if tok not in {"input", "button", "type", "name", "checkbox", "submit", "text", "has", "href"}
        ]
        if any(tok in lower for tok in non_tag_tokens) or any(t in sel_lower and t in lower for t in search_terms):
            term_matched.append(sel)

    return term_matched or candidates


def _is_generic_checkbox_selector(selector: str) -> bool:
    lower = selector.lower()
    return "#" not in lower and "[name=" not in lower and ":nth" not in lower


def _structured_page_buttons_and_forms(
    exploration: WebsiteExploration,
    page_info: PageInfo | None,
) -> tuple[list[ButtonInfo], list[FormInfo]]:
    """Return structured ButtonInfo and FormInfo records scoped to the active page."""
    if page_info is not None:
        return list(page_info.buttons), list(page_info.forms)
    return list(exploration.buttons), list(exploration.forms)


def _page_context(
    exploration: WebsiteExploration,
    page_url: str,
) -> tuple[PageInfo | None, list[LinkInfo], list[FieldInfo], list[str], list[str], OrderedCheckboxEvidence]:
    page_info = find_page_info(exploration, page_url)
    source_links = _source_page_links(exploration, source_page_url=page_url, page_info=page_info)
    fields: list[FieldInfo] = [
        *(getattr(page_info, "inputs", []) or [] if page_info else []),
        *(fld for frm in (page_info.forms if page_info else exploration.forms) for fld in frm.fields),
    ]
    headings = list(page_info.headings) if page_info else []
    buttons: list[str] = []
    if page_info:
        for btn in page_info.buttons:
            if btn.text:
                buttons.append(btn.text)
        for frm in page_info.forms:
            if frm.submit_button_label and frm.submit_button_label not in buttons:
                buttons.append(frm.submit_button_label)
    ordered_checkboxes = extract_ordered_checkbox_evidence(exploration, page_info)
    return page_info, source_links, fields, headings, buttons, ordered_checkboxes


def compile_test_case_steps(
    test_case: TestCase | Any,
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
    resolved_page_url: str | None = None,
) -> list[CompiledAction]:
    """Deterministically compile test steps into typed read-only Playwright actions."""
    current_page_url = resolved_page_url or getattr(test_case, "page_url", None) or exploration.url
    expected_result_text = str(getattr(test_case, "expected_result", "") or "").strip()
    expected_result_lower = expected_result_text.lower()
    grounded_selectors = extract_grounded_selectors(
        list(getattr(test_case, "locator_hints", []) or []),
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
    )

    page_info, source_links, all_fields, all_headings, all_buttons, ordered_checkboxes = _page_context(
        exploration, current_page_url
    )

    compiled: list[CompiledAction] = []
    for idx, raw_step in enumerate(getattr(test_case, "steps", []) or [], start=1):
        instruction = str(raw_step).strip()
        safety_block = is_forbidden_unsafe_step(instruction)
        if safety_block:
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="blocked_safety",
                    block_reason=safety_block,
                    error_category="safety_blocked",
                )
            )
            continue

        lower = instruction.lower()

        if _HEADING_HIERARCHY_RE.search(lower):
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="blocked_ambiguous",
                    block_reason="Accessibility hierarchy/skip-link verification requires manual review or dedicated rules.",
                    error_category="unsupported_step",
                )
            )
            continue

        # 1. URL assertion
        if _URL_ASSERT_RE.search(lower) and not _NAV_VERBS_RE.search(lower):
            resolved_url, err_msg, err_cat = _resolve_inspected_url_from_step(
                instruction,
                base_url=current_page_url,
                inspected_urls=inspected_urls,
                source_links=source_links,
                exploration_root_url=exploration.url,
            )
            if err_msg:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason=err_msg,
                        error_category=err_cat or "ambiguous_element",
                    )
                )
                continue
            expected_url = resolved_url or current_page_url
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_url",
                    target=expected_url,
                    expected=f"Current URL matches {expected_url}",
                    expected_url=expected_url,
                )
            )
            current_page_url = expected_url
            page_info, source_links, all_fields, all_headings, all_buttons, ordered_checkboxes = _page_context(
                exploration, current_page_url
            )
            if not _HEADING_RE.search(lower):
                continue

        # 2. Navigation (explicit URL goto or grounded internal link click)
        if _NAV_VERBS_RE.search(lower) or _CLICK_LINK_RE.search(lower):
            if _CLICK_LINK_RE.search(lower):
                link_selectors = _match_grounded_selectors(instruction, grounded_selectors, kind="link")
                if not link_selectors:
                    compiled.append(
                        CompiledAction(
                            step_number=idx,
                            instruction=instruction,
                            action="blocked_ambiguous",
                            block_reason="No grounded link selector available for navigation click.",
                            error_category="ambiguous_element",
                        )
                    )
                    continue
                target_url, err_msg, err_cat = _resolve_grounded_link_navigation(
                    instruction,
                    selector=link_selectors[0],
                    base_url=current_page_url,
                    inspected_urls=inspected_urls,
                    source_links=source_links,
                    exploration_root_url=exploration.url,
                )
                if err_msg or not target_url:
                    compiled.append(
                        CompiledAction(
                            step_number=idx,
                            instruction=instruction,
                            action="blocked_ambiguous",
                            target=link_selectors[0],
                            block_reason=err_msg or "Link navigation destination was not an inspected public URL.",
                            error_category=err_cat or "ambiguous_element",
                        )
                    )
                    continue
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="navigate_link",
                        target=link_selectors[0],
                        expected=f"Visible link navigates cleanly to {target_url}",
                        expected_url=target_url,
                    )
                )
                current_page_url = target_url
                page_info, source_links, all_fields, all_headings, all_buttons, ordered_checkboxes = _page_context(
                    exploration, current_page_url
                )
                continue

            target_url, err_msg, err_cat = _resolve_inspected_url_from_step(
                instruction,
                base_url=current_page_url,
                inspected_urls=inspected_urls,
                source_links=source_links,
                exploration_root_url=exploration.url,
            )
            if err_msg:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason=err_msg,
                        error_category=err_cat or "ambiguous_element",
                    )
                )
                continue

            resolved_nav = target_url or (current_page_url if idx == 1 or "homepage" in lower else None)
            if not resolved_nav:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason="Navigation target URL was not grounded in inspected pages.",
                        error_category="ambiguous_element",
                    )
                )
                continue
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="navigate",
                    target=resolved_nav,
                    expected=f"Navigate to {resolved_nav} with HTTP status < 400",
                    expected_url=resolved_nav,
                )
            )
            current_page_url = resolved_nav
            page_info, source_links, all_fields, all_headings, all_buttons, ordered_checkboxes = _page_context(
                exploration, current_page_url
            )
            continue

        # 3. Heading visibility (check before checkbox keyword so "'Checkboxes' heading" is not misread)
        if _HEADING_RE.search(lower) and not any(w in lower for w in ("checked", "unchecked")):
            heading_selectors = _match_grounded_selectors(
                instruction,
                grounded_selectors,
                kind="heading",
                fallback_terms=all_headings,
            )
            if not heading_selectors:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason="No grounded heading locator hint available.",
                        error_category="missing_evidence",
                    )
                )
                continue

            matched_headings: list[str] = []
            for sel in heading_selectors:
                matched_text: str | None = None
                has_text_m = _HAS_TEXT_RE.search(sel)
                sel_quoted = " ".join(has_text_m.group(1).split()).strip() if has_text_m else None
                for heading in all_headings:
                    if heading.lower() in lower and heading.lower() in sel.lower():
                        matched_text = heading
                        break
                if not matched_text:
                    for heading in all_headings:
                        if heading.lower() in sel.lower():
                            matched_text = heading
                            break
                if not matched_text and sel_quoted:
                    for heading in all_headings:
                        if sel_quoted.lower() in heading.lower():
                            matched_text = sel_quoted
                            break
                if not matched_text:
                    for heading in all_headings:
                        if heading.lower() in lower:
                            matched_text = heading
                            break
                if not matched_text:
                    for q in _QUOTED_TEXT_RE.findall(instruction):
                        if any(q.lower() in h.lower() for h in all_headings):
                            matched_text = q
                            break
                if not matched_text:
                    for q in _QUOTED_TEXT_RE.findall(expected_result_text):
                        if q.lower() in sel.lower() or len(heading_selectors) == 1:
                            if any(q.lower() in h.lower() for h in all_headings):
                                matched_text = q
                                break
                matched_headings.append(matched_text or "")

            check_all = ("headings" in lower or len(heading_selectors) > 1 and matched_headings[0] == "")
            if check_all and len(heading_selectors) > 1:
                targets = heading_selectors
                texts = matched_headings
            else:
                targets = heading_selectors[:1]
                texts = matched_headings[:1]

            page_heading_items = list(page_info.heading_items) if page_info else []
            verified_tags: list[str | None] = []
            resolved_texts: list[str] = []
            heading_block_reason: str | None = None
            heading_error_category: StepErrorCategory | None = None
            for sel, exp_txt in zip(targets, texts):
                v_tag, v_text, h_err, h_cat = validate_heading_selector_evidence(
                    sel,
                    expected_text=exp_txt or None,
                    heading_items=page_heading_items,
                    page_headings=all_headings,
                    current_page_url=current_page_url,
                )
                if h_err:
                    heading_block_reason = h_err
                    heading_error_category = h_cat
                    break
                verified_tags.append(v_tag)
                resolved_texts.append(v_text or exp_txt or "")

            if heading_block_reason:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target=targets[0],
                        extra_targets=targets[1:],
                        block_reason=heading_block_reason,
                        error_category=heading_error_category or "ambiguous_element",
                    )
                )
                continue

            non_empty_texts = [t for t in resolved_texts if t]
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_heading_visible",
                    target=targets[0],
                    extra_targets=targets[1:],
                    expected=(
                        f"Heading(s) {', '.join(repr(t) for t in non_empty_texts)} visible"
                        if non_empty_texts
                        else "Observed heading element is visible"
                    ),
                    expected_text=resolved_texts[0] or None,
                    expected_texts=resolved_texts,
                    expected_tags=verified_tags,
                )
            )
            continue

        # 4. Checkbox state assertion
        if _CHECKBOX_RE.search(lower):
            cb_selectors = _match_grounded_selectors(instruction, grounded_selectors, kind="checkbox")
            if not cb_selectors:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason="No grounded checkbox locator hint available.",
                        error_category="missing_evidence",
                    )
                )
                continue

            primary_selector = cb_selectors[0]
            step_ordinals = [int(m) for m in _CHECKBOX_ORDINAL_RE.findall(lower)]
            if ordered_checkboxes.block_reason and (
                _is_generic_checkbox_selector(primary_selector) or bool(step_ordinals)
            ):
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target=primary_selector,
                        extra_targets=cb_selectors[1:],
                        block_reason=ordered_checkboxes.block_reason,
                        error_category=ordered_checkboxes.error_category or "unverified_expectation",
                    )
                )
                continue

            if _is_generic_checkbox_selector(primary_selector):
                if ordered_checkboxes.order_established and len(ordered_checkboxes.items) == 1:
                    only_item = ordered_checkboxes.items[0]
                    compiled.append(
                        CompiledAction(
                            step_number=idx,
                            instruction=instruction,
                            action="assert_checkbox_state",
                            target=primary_selector,
                            expected=f"Checkbox is visible and {'checked' if only_item.expected_checked else 'unchecked'}",
                            expected_checked=only_item.expected_checked,
                            expected_total_count=1,
                        )
                    )
                    continue

                if (
                    ordered_checkboxes.order_established
                    and step_ordinals
                    and all(1 <= ord_num <= len(ordered_checkboxes.items) for ord_num in step_ordinals)
                ):
                    indices = [ord_num - 1 for ord_num in step_ordinals]
                    checked_vals = [ordered_checkboxes.items[i].expected_checked for i in indices]
                    desc_parts = [
                        f"Checkbox {step_ordinals[pos]} ({'checked' if checked_vals[pos] else 'unchecked'})"
                        for pos in range(len(step_ordinals))
                    ]
                    compiled.append(
                        CompiledAction(
                            step_number=idx,
                            instruction=instruction,
                            action="assert_checkbox_state",
                            target=primary_selector,
                            expected=", ".join(desc_parts) + " visible with expected state",
                            expected_checked=checked_vals[0] if len(checked_vals) == 1 else None,
                            expected_indices=indices,
                            expected_checked_list=checked_vals,
                            expected_total_count=len(ordered_checkboxes.items),
                        )
                    )
                    continue

                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="assert_checkbox_state",
                        target=primary_selector,
                        extra_targets=cb_selectors[1:],
                        expected="Unambiguous checkbox locator and ordered exploration evidence",
                    )
                )
                continue

            expected_checked: bool | None = None
            if "unchecked" in lower or "not checked" in lower:
                expected_checked = False
            elif "checked" in lower and "unchecked" not in lower:
                expected_checked = True
            elif ordered_checkboxes.order_established and len(step_ordinals) == 1:
                ord_num = step_ordinals[0]
                if 1 <= ord_num <= len(ordered_checkboxes.items):
                    expected_checked = ordered_checkboxes.items[ord_num - 1].expected_checked

            state_desc = (
                "checked" if expected_checked is True else "unchecked" if expected_checked is False else "visible"
            )
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_checkbox_state",
                    target=primary_selector,
                    extra_targets=cb_selectors[1:],
                    expected=f"Checkbox is visible and {state_desc}",
                    expected_checked=expected_checked,
                )
            )
            continue

        page_buttons, page_forms = _structured_page_buttons_and_forms(exploration, page_info)

        # 5. Input / select visibility and attributes
        if _INPUT_RE.search(lower) and not (
            _BUTTON_RE.search(lower)
            and not any(
                kw in lower
                for kw in ("input", "inputs", "field", "fields", "username", "password", "textbox", "placeholder", "dropdown", "select")
            )
        ):
            input_selectors = _match_grounded_selectors(
                instruction,
                grounded_selectors,
                kind="input",
                fallback_terms=[fld.name or "" for fld in all_fields],
            )
            if not input_selectors:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason="No grounded input locator hint available.",
                        error_category="missing_evidence",
                    )
                )
                continue

            matched_fields: list[FieldInfo] = []
            for sel in input_selectors:
                sel_lower = sel.lower()
                matched = next(
                    (fld for fld in all_fields if fld.name and fld.name.lower() in sel_lower),
                    None,
                )
                if matched is not None:
                    matched_fields.append(matched)
            if not matched_fields:
                matched_fields = [
                    fld
                    for fld in all_fields
                    if fld.name and fld.name.lower() in lower
                ]

            sel_block_reason, sel_err_cat = validate_input_selector_evidence(
                input_selectors,
                matched_fields=matched_fields,
                all_fields=all_fields,
                buttons=page_buttons,
                current_page_url=current_page_url,
            )
            if sel_block_reason:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target=input_selectors[0],
                        extra_targets=input_selectors[1:],
                        expected=f"Input element(s) {', '.join(input_selectors)} verified DOM selector evidence",
                        expected_fields=matched_fields,
                        block_reason=sel_block_reason,
                        error_category=sel_err_cat or "unverified_expectation",
                    )
                )
                continue

            step_not_req = bool(_NOT_REQUIRED_ATTR_RE.search(lower))
            step_req = bool(_REQUIRED_ATTR_RE.search(lower)) and not step_not_req
            step_ph = "placeholder" in lower
            step_type = bool(_TYPE_ATTR_RE.search(lower))

            # Apply attribute expectations from expected_result only when relevant to these matched fields
            # (or when expected_result does not target specific different field names).
            other_named_in_expected = any(
                fld.name
                and re.search(rf"\b{re.escape(fld.name.lower())}\b", expected_result_lower)
                and fld not in matched_fields
                for fld in all_fields
            )
            matched_named_in_expected = any(
                fld.name and re.search(rf"\b{re.escape(fld.name.lower())}\b", expected_result_lower)
                for fld in matched_fields
            )
            inherit_expected = (not matched_fields) or (not other_named_in_expected) or matched_named_in_expected

            check_not_req = step_not_req or (inherit_expected and bool(_NOT_REQUIRED_ATTR_RE.search(expected_result_lower)))
            check_req = (
                step_req or (inherit_expected and bool(_REQUIRED_ATTR_RE.search(expected_result_lower)))
            ) and not check_not_req
            check_ph = step_ph or (inherit_expected and ("placeholder" in expected_result_lower))
            check_type = step_type or (inherit_expected and bool(_TYPE_ATTR_RE.search(expected_result_lower)))

            attr_block_reason = validate_field_attribute_evidence(
                matched_fields,
                check_required=check_req,
                check_not_required=check_not_req,
                check_placeholder=check_ph,
                check_type=check_type,
            )
            if attr_block_reason:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target=input_selectors[0],
                        extra_targets=input_selectors[1:],
                        expected=f"Input element(s) {', '.join(input_selectors)} verified attribute evidence",
                        expected_fields=matched_fields,
                        check_required=check_req,
                        check_not_required=check_not_req,
                        check_placeholder=check_ph,
                        check_type=check_type,
                        block_reason=attr_block_reason,
                        error_category="unverified_expectation",
                    )
                )
                continue

            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_input_visible",
                    target=input_selectors[0],
                    extra_targets=input_selectors[1:],
                    expected=(
                        f"Input element(s) {', '.join(input_selectors)} visible with verified attributes"
                        if (check_req or check_not_req or check_ph or check_type)
                        else f"Input element(s) {', '.join(input_selectors)} visible"
                    ),
                    expected_fields=matched_fields,
                    check_required=check_req,
                    check_not_required=check_not_req,
                    check_placeholder=check_ph,
                    check_type=check_type,
                )
            )
            continue

        # 6. Button visibility
        if _BUTTON_RE.search(lower):
            button_selectors = _match_grounded_selectors(
                instruction,
                grounded_selectors,
                kind="button",
                fallback_terms=all_buttons,
            )
            if not button_selectors:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        block_reason="No grounded button locator hint available.",
                        error_category="missing_evidence",
                    )
                )
                continue
            expected_btn_text: str | None = None
            for label in all_buttons:
                if label.lower() in lower or label.lower() in expected_result_lower:
                    expected_btn_text = label
                    break
            v_btn_tag, v_btn_type, resolved_btn_text, btn_block_reason, btn_err_cat = validate_button_selector_evidence(
                button_selectors[0],
                expected_text=expected_btn_text,
                buttons=page_buttons,
                forms=page_forms,
                current_page_url=current_page_url,
            )
            if btn_block_reason:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target=button_selectors[0],
                        block_reason=btn_block_reason,
                        error_category=btn_err_cat or "unverified_expectation",
                    )
                )
                continue
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_button_visible",
                    target=button_selectors[0],
                    expected=(
                        f"Button '{resolved_btn_text}' ({button_selectors[0]}) is visible"
                        if resolved_btn_text
                        else f"Button '{button_selectors[0]}' is visible"
                    ),
                    expected_text=resolved_btn_text,
                    expected_button_tag=v_btn_tag,
                    expected_button_type=v_btn_type,
                )
            )
            continue

        compiled.append(
            CompiledAction(
                step_number=idx,
                instruction=instruction,
                action="blocked_ambiguous",
                block_reason="Step does not map to a supported deterministic Phase 4 read-only action.",
                error_category="unsupported_step",
            )
        )

    return compiled


def extract_required_assertions(
    test_case: TestCase | Any,
    exploration: WebsiteExploration,
    *,
    compiled_steps: list[CompiledAction],
    inspected_urls: dict[str, str],
    initial_page_url: str | None = None,
) -> list[RequiredAssertion]:
    """Derive verifiable expected assertions from expected_result and navigation destination."""
    expected_result = str(getattr(test_case, "expected_result", "") or "").strip()
    if not expected_result:
        return []
    exp_lower = expected_result.lower()

    # Determine effective destination page reached by compiled navigation steps.
    dest_url = initial_page_url or getattr(test_case, "page_url", None) or exploration.url
    for st in compiled_steps:
        if st.action in {"navigate", "navigate_link"} and st.expected_url:
            dest_url = st.expected_url
    dest_page = find_page_info(exploration, dest_url)
    base_page = find_page_info(exploration, initial_page_url or getattr(test_case, "page_url", None) or exploration.url)
    source_links = _source_page_links(exploration, source_page_url=exploration.url, page_info=base_page)

    required: list[RequiredAssertion] = []

    # 1. Unsupported expected outcomes in expected_result (never pass silently)
    if _EXPECTED_UNSUPPORTED_RE.search(exp_lower):
        required.append(
            RequiredAssertion(
                kind="unsupported",
                description="Expected result checks accessibility hierarchy/landmarks or authenticated/state-changing behavior outside Phase 4.",
            )
        )
        return required

    # 2. Expected destination URL assertion
    if _EXPECTED_URL_NAV_RE.search(exp_lower) or _URL_RE.search(expected_result) or _PATH_RE.search(expected_result):
        resolved_dest, _, _ = _resolve_inspected_url_from_step(
            expected_result,
            base_url=dest_url,
            inspected_urls=inspected_urls,
            source_links=source_links,
            exploration_root_url=exploration.url,
        )
        nav_link_dests = [st.expected_url for st in compiled_steps if st.action == "navigate_link" and st.expected_url]
        effective_expected_url = resolved_dest or (nav_link_dests[-1] if nav_link_dests else None)
        if effective_expected_url:
            required.append(
                RequiredAssertion(
                    kind="url",
                    description=f"Browser URL reaches {effective_expected_url}",
                    expected_url=effective_expected_url,
                )
            )

    # Mask URLs and route paths before scanning prose for UI element nouns
    # (so '/checkboxes' or '/login' in expected_result is treated as a URL, not a checkbox/form control).
    exp_prose_lower = _PATH_RE.sub(" ", _URL_RE.sub(" ", expected_result)).strip().lower()

    # 3. Expected heading visibility
    matched_heading_terms: list[str] = []
    if _HEADING_RE.search(exp_prose_lower):
        candidate_headings = list(
            dict.fromkeys(
                [*(dest_page.headings if dest_page else []), *(base_page.headings if base_page else [])]
            )
        )
        matched_headings = [h for h in candidate_headings if h.lower() in exp_prose_lower]
        if not matched_headings:
            for q in _QUOTED_TEXT_RE.findall(expected_result):
                if any(q.lower() in h.lower() for h in candidate_headings):
                    matched_headings.append(q)
        if matched_headings:
            matched_heading_terms = list(matched_headings)
            for h_text in matched_headings:
                required.append(
                    RequiredAssertion(
                        kind="heading",
                        description=f"Heading '{h_text}' is visible on target page",
                        target_terms=(h_text,),
                    )
                )
        else:
            required.append(
                RequiredAssertion(
                    kind="heading",
                    description="Expected page heading is visible",
                )
            )

    # Mask matched heading titles from checkbox/input scanning (e.g., "'Checkboxes' heading").
    exp_controls_lower = exp_prose_lower
    for h_term in matched_heading_terms:
        exp_controls_lower = exp_controls_lower.replace(h_term.lower(), " ")

    # 4. Expected form / input visibility & attributes
    if _EXPECTED_INPUT_OR_FORM_RE.search(exp_controls_lower):
        dest_fields = [
            fld.name
            for frm in (dest_page.forms if dest_page else exploration.forms)
            for fld in frm.fields
            if fld.name
        ]
        matched_fields = [name for name in dict.fromkeys(dest_fields) if re.search(rf"\b{re.escape(name.lower())}\b", exp_controls_lower)]
        if matched_fields:
            for fname in matched_fields:
                required.append(
                    RequiredAssertion(
                        kind="input",
                        description=f"Input field '{fname}' visibility and attribute assertion",
                        target_terms=(fname,),
                    )
                )
        else:
            required.append(
                RequiredAssertion(
                    kind="input",
                    description="Expected form/input field visibility assertion",
                )
            )

    # 5. Expected button visibility
    if _BUTTON_RE.search(exp_controls_lower):
        dest_buttons: list[str] = []
        if dest_page:
            dest_buttons.extend(b.text for b in dest_page.buttons if b.text)
            dest_buttons.extend(f.submit_button_label for f in dest_page.forms if f.submit_button_label)
        matched_btns = [b for b in dict.fromkeys(dest_buttons) if b.lower() in exp_controls_lower]
        if matched_btns:
            for btn_name in matched_btns:
                required.append(
                    RequiredAssertion(
                        kind="button",
                        description=f"Button '{btn_name}' visibility assertion",
                        target_terms=(btn_name,),
                    )
                )
        else:
            required.append(
                RequiredAssertion(
                    kind="button",
                    description="Expected button visibility assertion",
                )
            )

    # 6. Expected checkbox state assertion
    if _CHECKBOX_RE.search(exp_controls_lower):
        ordinals = [int(m) for m in _CHECKBOX_ORDINAL_RE.findall(exp_controls_lower)]
        if ordinals:
            for ord_num in dict.fromkeys(ordinals):
                required.append(
                    RequiredAssertion(
                        kind="checkbox",
                        description=f"Checkbox {ord_num} state assertion",
                        ordinal=ord_num,
                    )
                )
        else:
            required.append(
                RequiredAssertion(
                    kind="checkbox",
                    description="Expected checkbox state assertion",
                )
            )

    return required


def _step_covers_requirement(req: RequiredAssertion, step: CompiledAction) -> bool:
    if req.kind == "unsupported":
        return False
    if req.kind == "url":
        if step.action not in {"assert_url", "navigate_link"}:
            return False
        if not req.expected_url:
            return True
        return normalized_url_key(step.expected_url or "") == normalized_url_key(req.expected_url)
    if req.kind == "heading":
        if step.action != "assert_heading_visible":
            return False
        if not req.target_terms:
            return True
        haystack = " ".join(
            [
                step.instruction,
                step.target or "",
                *step.extra_targets,
                step.expected_text or "",
                *step.expected_texts,
                step.expected or "",
            ]
        ).lower()
        return any(term.lower() in haystack for term in req.target_terms)
    if req.kind == "input":
        if step.action != "assert_input_visible":
            return False
        if not req.target_terms:
            return True
        haystack = " ".join(
            [
                step.instruction,
                step.target or "",
                *step.extra_targets,
                *(f.name or "" for f in step.expected_fields),
            ]
        ).lower()
        return any(term.lower() in haystack for term in req.target_terms)
    if req.kind == "button":
        if step.action != "assert_button_visible":
            return False
        if not req.target_terms:
            return True
        haystack = " ".join(
            [step.instruction, step.target or "", step.expected_text or "", step.expected or ""]
        ).lower()
        return any(term.lower() in haystack for term in req.target_terms)
    if req.kind == "checkbox":
        if step.action != "assert_checkbox_state":
            return False
        if req.ordinal is None:
            return True
        target_index = req.ordinal - 1
        if step.expected_indices:
            return target_index in step.expected_indices
        return f"checkbox {req.ordinal}" in step.instruction.lower() or f"#{req.ordinal}" in (step.target or "")
    return False


def find_missing_or_unverified_assertions(
    required_assertions: list[RequiredAssertion],
    compiled_steps: list[CompiledAction],
    executed_results: list[TestStepResult] | None = None,
) -> list[str]:
    """Return unmet, skipped, or unsupported required assertions."""
    issues: list[str] = []

    if executed_results is None:
        # Compile-time / readiness check: every requirement must match a runnable compiled step.
        runnable_steps = [
            st for st in compiled_steps if st.action not in {"blocked_safety", "blocked_ambiguous"}
        ]
        for req in required_assertions:
            if not any(_step_covers_requirement(req, st) for st in runnable_steps):
                issues.append(req.description)
        return list(dict.fromkeys(issues))

    # Execution-time completeness check: every requirement must match a step that ACTUALLY ran
    # (status in {"passed", "failed"}) and was not skipped/blocked/error.
    steps_by_num: dict[int, list[CompiledAction]] = {}
    for st in compiled_steps:
        steps_by_num.setdefault(st.step_number, []).append(st)
    actually_executed_steps: list[CompiledAction] = []
    for res in executed_results:
        if res.status in {"passed", "failed"}:
            for compiled in steps_by_num.get(res.step_number, ()):
                if compiled.action == res.action:
                    actually_executed_steps.append(compiled)
                    break
            else:
                actually_executed_steps.extend(steps_by_num.get(res.step_number, ()))
        elif res.status == "skipped":
            issues.append(f"Skipped step {res.step_number}: {res.instruction}")
        elif res.status == "blocked":
            issues.append(res.error or f"Blocked step {res.step_number}: {res.instruction}")

    for req in required_assertions:
        if not any(_step_covers_requirement(req, st) for st in actually_executed_steps):
            issues.append(req.description)

    return list(dict.fromkeys(issues))


def is_vague_expected_result(expected_result: str | None) -> str | None:
    """Return a manual-review reason when expected_result is missing, empty, or too vague to verify."""
    cleaned = " ".join(str(expected_result or "").split()).strip()
    if not cleaned:
        return "Missing expected_result; cannot verify test deterministically."
    if len(cleaned) < 8:
        return f"Expected result '{cleaned}' is too short or incomplete for deterministic verification."
    if _VAGUE_PHRASE_RE.match(cleaned) and not _OBSERVABLE_CONCRETE_RE.search(cleaned):
        return (
            f"Expected result '{cleaned}' is too vague for deterministic execution; "
            "specify concrete observed elements, states, or URL outcomes."
        )
    if not _OBSERVABLE_CONCRETE_RE.search(cleaned) and len(extract_meaningful_tokens(cleaned)) <= 3:
        return (
            f"Expected result '{cleaned}' lacks a measurable DOM element, attribute, state, or URL assertion."
        )
    return None


def assess_deterministic_readiness(
    test_case: TestCase | Any,
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
    resolved_page_url: str | None,
) -> tuple[bool, list[str]]:
    """Enforce server-side whether a candidate test case is truly deterministic_executable."""
    reasons: list[str] = []
    if not resolved_page_url or normalized_url_key(resolved_page_url) not in inspected_urls:
        return False, ["Target page_url must resolve to an inspected page for deterministic execution."]

    expected_result_raw = str(getattr(test_case, "expected_result", "") or "")
    vague_expected_reason = is_vague_expected_result(expected_result_raw)
    if vague_expected_reason:
        return False, [vague_expected_reason]

    title_raw = " ".join(str(getattr(test_case, "title", "") or "").split()).strip()
    if title_raw and _VAGUE_PHRASE_RE.match(title_raw) and not _OBSERVABLE_CONCRETE_RE.search(title_raw):
        reasons.append(
            f"Test title '{title_raw}' is too generic; title must identify a specific page feature or check."
        )

    compiled = compile_test_case_steps(
        test_case,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
        resolved_page_url=resolved_page_url,
    )
    if not compiled:
        return False, ["Test case contains no executable steps."]

    page_info = find_page_info(exploration, resolved_page_url)
    ordered_checkboxes = extract_ordered_checkbox_evidence(exploration, page_info)
    dom_actions = {
        "navigate_link",
        "assert_heading_visible",
        "assert_input_visible",
        "assert_button_visible",
        "assert_checkbox_state",
    }
    grounded_selectors = extract_grounded_selectors(
        list(getattr(test_case, "locator_hints", []) or []),
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
    )

    if any(step.action in dom_actions for step in compiled) and not grounded_selectors:
        reasons.append("Missing grounded CSS/Playwright selectors required for deterministic execution.")

    for step in compiled:
        if step.action in {"blocked_safety", "blocked_ambiguous"}:
            reasons.append(
                step.block_reason
                or f"Step {step.step_number} is not deterministically executable."
            )
        elif (
            step.action == "assert_checkbox_state"
            and step.target
            and _is_generic_checkbox_selector(step.target)
            and not step.expected_indices
            and not (ordered_checkboxes.order_established and len(ordered_checkboxes.items) == 1)
        ):
            reasons.append(
                "Generic checkbox selector requires established checkbox ordering in exploration evidence."
            )

    required = extract_required_assertions(
        test_case,
        exploration,
        compiled_steps=compiled,
        inspected_urls=inspected_urls,
        initial_page_url=resolved_page_url,
    )
    missing_or_unsupported = find_missing_or_unverified_assertions(required, compiled)
    reasons.extend(missing_or_unsupported)

    deduped = list(dict.fromkeys(reasons))
    return (len(deduped) == 0), deduped


_READINESS_QUALITY_RANK: dict[str, int] = {
    "deterministic_executable": 3,
    "manual_setup_required": 2,
    "manual_review_required": 1,
    "proposed_only": 0,
}

_ASSERTION_ACTIONS = frozenset(
    {
        "navigate_link",
        "assert_url",
        "assert_heading_visible",
        "assert_input_visible",
        "assert_button_visible",
        "assert_checkbox_state",
    }
)


def _normalize_target_token(raw: str) -> str:
    return " ".join(raw.replace('"', "'").split()).strip().lower()


def build_test_case_semantic_key(
    test_case: TestCase,
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> tuple[Any, ...]:
    """Compute a deterministic semantic identity key for test deduplication."""
    page_key = normalized_url_key(test_case.page_url) if test_case.page_url else "<uninspected>"

    compiled = compile_test_case_steps(
        test_case,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
        resolved_page_url=test_case.page_url or exploration.url,
    )
    required = extract_required_assertions(
        test_case,
        exploration,
        compiled_steps=compiled,
        inspected_urls=inspected_urls,
        initial_page_url=test_case.page_url or exploration.url,
    )

    action_sigs: list[tuple[Any, ...]] = []
    has_assertion_action = False
    for st in compiled:
        if st.action in _ASSERTION_ACTIONS:
            has_assertion_action = True
        if st.action == "navigate":
            # Navigation setup to the test's starting page is redundant with page_key.
            if normalized_url_key(st.expected_url or st.target or "") == page_key:
                continue
            action_sigs.append(("navigate", normalized_url_key(st.expected_url or st.target or "")))
        elif st.action in {"blocked_safety", "blocked_ambiguous"}:
            action_sigs.append((st.action, st.error_category or "", _normalize_target_token(st.target or "")))
        else:
            targets_norm = tuple(
                sorted(
                    _normalize_target_token(t)
                    for t in ([st.target] if st.target else []) + list(st.extra_targets or [])
                    if t
                )
            )
            action_sigs.append(
                (
                    st.action,
                    targets_norm,
                    normalized_url_key(st.expected_url or "") if st.expected_url else "",
                    st.expected_checked,
                    tuple(st.expected_indices or ()),
                    bool(st.check_required),
                    bool(st.check_not_required),
                    bool(st.check_placeholder),
                    bool(st.check_type),
                )
            )

    req_sigs = tuple(
        sorted(
            (
                req.kind,
                normalized_url_key(req.expected_url or "") if req.expected_url else "",
                tuple(sorted(_normalize_target_token(t) for t in req.target_terms)),
                req.ordinal,
            )
            for req in required
        )
    )

    loc_sigs = tuple(sorted(_normalize_target_token(h) for h in test_case.locator_hints if h.strip()))
    ref_sigs = tuple(sorted(_normalize_target_token(r) for r in test_case.referenced_elements if r.strip()))

    # Include normalized expectation tokens only when assertions are non-deterministic/manual
    # so genuinely different manual checks don't collapse while identical boilerplate duplicates do.
    residual_sig: tuple[str, ...] = ()
    if not has_assertion_action or is_vague_expected_result(test_case.expected_result) is not None:
        if is_vague_expected_result(test_case.expected_result) is not None:
            residual_sig = ("__vague__",)
        else:
            residual_sig = tuple(sorted(extract_meaningful_tokens(test_case.expected_result)))

    has_specific_req = any(
        bool(req.target_terms) or bool(req.expected_url) or req.ordinal is not None
        for req in required
    )
    return (
        page_key,
        test_case.category,
        loc_sigs,
        ref_sigs if (not loc_sigs and not has_specific_req) else (),
        tuple(action_sigs),
        req_sigs,
        residual_sig,
    )


def _candidate_quality_score(tc: TestCase) -> tuple[int, int, int, int, int]:
    return (
        _READINESS_QUALITY_RANK.get(tc.execution_readiness, 0),
        len(tc.locator_hints),
        len(tc.referenced_elements),
        len(tc.preconditions),
        len(tc.steps),
    )


def ensure_unique_test_ids(test_cases: list[TestCase]) -> list[TestCase]:
    """Preserve stable test IDs where valid and guarantee uniqueness after filtering/dedup."""
    used: set[str] = set()
    next_seq = 1
    normalized_cases: list[TestCase] = []
    for tc in test_cases:
        raw_id = (tc.test_id or "").strip()
        if raw_id and len(raw_id) >= 2 and len(raw_id) <= 40 and raw_id not in used:
            assigned_id = raw_id
        else:
            while True:
                candidate = f"TC-{next_seq:03d}"
                next_seq += 1
                if candidate not in used:
                    assigned_id = candidate
                    break
        used.add(assigned_id)
        if tc.test_id != assigned_id:
            normalized_cases.append(tc.model_copy(update={"test_id": assigned_id}))
        else:
            normalized_cases.append(tc)
    return normalized_cases


def deduplicate_test_cases(
    test_cases: list[TestCase],
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> list[TestCase]:
    """Remove semantic duplicate test cases while keeping the highest-quality representative."""
    kept_order: list[tuple[Any, ...]] = []
    best_by_key: dict[tuple[Any, ...], TestCase] = {}

    for tc in test_cases:
        key = build_test_case_semantic_key(
            tc,
            exploration,
            inspected_urls=inspected_urls,
            exact_lower=exact_lower,
            evidence_tokens=evidence_tokens,
        )
        if key not in best_by_key:
            kept_order.append(key)
            best_by_key[key] = tc
        else:
            if _candidate_quality_score(tc) > _candidate_quality_score(best_by_key[key]):
                # Keep original test_id slot stability unless the better candidate already has a unique ID.
                best_by_key[key] = tc

    deduped = [best_by_key[k] for k in kept_order]
    return ensure_unique_test_ids(deduped)
