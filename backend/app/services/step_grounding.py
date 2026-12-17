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
    r"""(?:#([a-z0-9_-]+)|\[(?:name|id|type|href|placeholder|aria-label|data-testid)=['"]?([^'"\]]+)['"]?(?:\s*i)?\]|:has-text\(['"]([^'"]+)['"]\))""",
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

_URL_RE = re.compile(r"https?://[^\s'\"<>\[\]]+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?:^|\s)(/[A-Za-z0-9_./-]*)(?=$|[\s.,;:!?)'\"])")
_MARKDOWN_LINK_EXACT_RE = re.compile(
    r"^\[([^\[\]]*)\]\(\s*((?:https?://|/)[^\s()<>'\"]+)\s*\)$",
    re.IGNORECASE,
)
_MARKDOWN_LINK_INLINE_RE = re.compile(
    r"\[([^\[\]]*)\]\(\s*((?:https?://|/)[^\s()<>'\"]+)\s*\)",
    re.IGNORECASE,
)
_HREF_ATTR_RAW_RE = re.compile(
    r"""(\[href\s*=\s*)(['"])([^'"]+)(\2\])""",
    re.IGNORECASE,
)


def _trim_extracted_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip(".,;:!?")
    while cleaned.endswith(")") and cleaned.count(")") > cleaned.count("("):
        cleaned = cleaned[:-1].rstrip(".,;:!?")
    return cleaned


def unwrap_markdown_url_value(raw: str) -> str:
    """Unwrap `[label](url)` Markdown link wrappers for http(s)/root-relative URLs."""
    cleaned = raw.strip()
    if not cleaned:
        return cleaned
    match = _MARKDOWN_LINK_EXACT_RE.match(cleaned)
    if match:
        return _trim_extracted_url(match.group(2))
    return cleaned


def unwrap_markdown_urls_in_text(text: str) -> str:
    """Replace inline Markdown links cleanly without allowing `[good](evil)` URL spoofing."""
    def _replace_md(match: re.Match[str]) -> str:
        label = " ".join(match.group(1).split()).strip()
        target = _trim_extracted_url(match.group(2))
        if not label or label.lower() == target.lower() or _URL_RE.match(label) or label.startswith("/"):
            return target
        return f"{label} ({target})"

    return _MARKDOWN_LINK_INLINE_RE.sub(_replace_md, text)


def sanitize_locator_hint(selector: str) -> str:
    """Unwrap Markdown-formatted URLs inside `[href='...']` CSS selectors."""
    cleaned = selector.strip()
    if not cleaned:
        return cleaned

    def _replace_href(match: re.Match[str]) -> str:
        prefix, quote, val, suffix = match.groups()
        unwrapped = unwrap_markdown_url_value(val)
        return f"{prefix}{quote}{unwrapped}{suffix}"

    return _HREF_ATTR_RAW_RE.sub(_replace_href, cleaned)


def extract_urls_from_text(text: str) -> list[str]:
    """Extract URLs safely from prose, handling Markdown `[label](url)` without `](` corruption."""
    urls: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        trimmed = _trim_extracted_url(candidate)
        if trimmed and trimmed not in seen:
            seen.add(trimmed)
            urls.append(trimmed)

    for md_match in _MARKDOWN_LINK_INLINE_RE.finditer(text):
        md_target = _trim_extracted_url(md_match.group(2))
        if md_target.lower().startswith(("http://", "https://")):
            _add(md_target)

    # Replace `[label](target)` with `target` so spoofed display URLs cannot mask a cross-origin target.
    normalized = _MARKDOWN_LINK_INLINE_RE.sub(lambda m: f" {m.group(2)} ", text)
    for match in _URL_RE.findall(normalized):
        _add(match)
    return urls


def extract_paths_from_text(text: str) -> list[str]:
    """Extract root-relative `/path` tokens cleanly after unwrapping Markdown links."""
    normalized = _MARKDOWN_LINK_INLINE_RE.sub(lambda m: f" {m.group(2)} ", text)
    return [match.strip() for match in _PATH_RE.findall(normalized) if match.strip()]


def prefer_relative_href_selector(
    selector: str,
    *,
    base_url: str,
    inspected_urls: dict[str, str],
    exploration: WebsiteExploration,
) -> str:
    """Prefer grounded relative `a[href='/path']` selectors over absolute same-origin URLs."""
    cleaned = sanitize_locator_hint(selector)
    href_match = _HREF_ATTR_RAW_RE.search(cleaned)
    if not href_match:
        return cleaned

    prefix, quote, raw_val, suffix = href_match.groups()
    href_val = raw_val.strip()
    parsed = urlsplit(href_val)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return cleaned
    if not same_origin(href_val, base_url) or not same_origin(href_val, exploration.url):
        return cleaned

    dest_key = normalized_url_key(href_val)
    if dest_key not in inspected_urls:
        return cleaned

    page_info = find_page_info(exploration, base_url)
    source_links = _source_page_links(exploration, source_page_url=base_url, page_info=page_info)
    has_grounded_link = any(
        lnk.link_type != "external"
        and lnk.url
        and lnk.href_evidence not in {"unknown", "inferred"}
        and normalized_url_key(urljoin(base_url, lnk.url)) == dest_key
        for lnk in source_links
    )
    if not has_grounded_link:
        return cleaned

    rel_href = f"{parsed.path or '/'}{f'?{parsed.query}' if parsed.query else ''}{f'#{parsed.fragment}' if parsed.fragment else ''}"
    return _HREF_ATTR_RAW_RE.sub(f"{prefix}{quote}{rel_href}{suffix}", cleaned, count=1)


def build_same_origin_href_variants(
    selector: str,
    *,
    current_page_url: str,
    expected_url: str | None,
) -> list[str]:
    """Return bounded same-origin relative/absolute `href` selector equivalents for `navigate_link`."""
    if not expected_url:
        return []
    cleaned = sanitize_locator_hint(selector)
    href_match = _HREF_ATTR_RAW_RE.search(cleaned)
    if not href_match:
        return []

    prefix, quote, raw_val, suffix = href_match.groups()
    href_val = raw_val.strip()
    resolved = urljoin(current_page_url, href_val)
    if not same_origin(resolved, current_page_url):
        return []
    if normalized_url_key(resolved) != normalized_url_key(expected_url):
        return []

    parsed = urlsplit(resolved)
    rel_href = f"{parsed.path or '/'}{f'?{parsed.query}' if parsed.query else ''}{f'#{parsed.fragment}' if parsed.fragment else ''}"
    candidates = [rel_href, resolved]
    variants: list[str] = []
    for candidate_href in candidates:
        if candidate_href == href_val or "'" in candidate_href or '"' in candidate_href:
            continue
        rewritten = _HREF_ATTR_RAW_RE.sub(
            f"{prefix}{quote}{candidate_href}{suffix}",
            cleaned,
            count=1,
        )
        if rewritten != selector and rewritten not in variants:
            variants.append(rewritten)
    return variants
_QUOTED_TEXT_RE = re.compile(r"""['"]([^'"]{2,120})['"]""")
_SELECTOR_PREFIX_RE = re.compile(
    r"^(?:#|\.|\[|role=heading\b|[a-z]+\[|[a-z]+#|[a-z]+\.|[a-z]+:has-text\(|h[1-6]\b|input\b|button\b|a\b|select\b|textarea\b|form\b)",
    re.IGNORECASE,
)
_CHECKBOX_ORDINAL_RE = re.compile(r"\bcheckbox\s*#?\s*(\d+)\b", re.IGNORECASE)

_NAV_VERBS_RE = re.compile(r"\b(?:open|navigate|go\s+to|visit|load|follow)\b", re.IGNORECASE)
_CLICK_LINK_RE = re.compile(r"\b(?:click|follow|activate)\b.{0,120}\blink\b", re.IGNORECASE)
_URL_ASSERT_RE = re.compile(r"\b(?:url|address|path|redirect|redirects)\b", re.IGNORECASE)
_PAGE_TITLE_RE = re.compile(r"\b(?:page|document)\s+title\b", re.IGNORECASE)
_HEADING_HIERARCHY_RE = re.compile(r"\b(?:hierarchy|followed\s+by|heading\s+order|skip[\s-]?to[\s-]?content|landmark|wcag|tab\s+order)\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"\b(?:heading|headings|subheading|subheadings|h1|h2|h3|header|banner)\b", re.IGNORECASE)
_CHECKBOX_RE = re.compile(r"\b(?:checkbox|checkboxes|checked|unchecked)\b", re.IGNORECASE)
_INPUT_RE = re.compile(
    r"\b(?:input|inputs|field|fields|textbox|username|password|placeholder|required|attribute|attributes|type=|dropdown|select|masked|obscured)\b",
    re.IGNORECASE,
)
_BUTTON_RE = re.compile(r"\b(?:button|buttons)\b", re.IGNORECASE)
_REQUIRED_ATTR_RE = re.compile(r"\brequired\b", re.IGNORECASE)
_NOT_REQUIRED_ATTR_RE = re.compile(
    r"\bnot\s+required\b|\boptional\b(?:\s+(?:field|input|attribute))?\b",
    re.IGNORECASE,
)
_TYPE_ATTR_RE = re.compile(r"\b(?:type\s*(?:=|attribute\b|is\s+['\"]?[a-z]+)|masked|obscured)\b", re.IGNORECASE)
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
_ROLE_HEADING_SELECTOR_RE = re.compile(
    r"""^\s*role=heading\s*\[\s*name\s*=\s*(['"])(.+?)\1\s*(i)?\s*\]\s*$""",
    re.IGNORECASE,
)


def parse_role_heading_selector(selector: str) -> tuple[bool, str | None, bool, str | None]:
    """Validate and parse strict Playwright role=heading[name='...'] selectors.

    Returns (is_role_heading, exact_name, case_insensitive, syntax_error).
    """
    cleaned = (selector or "").strip()
    lower = cleaned.lower()
    if not lower.startswith("role=heading"):
        return False, None, False, None
    if ":has-text(" in lower or ":text(" in lower or ">>" in lower:
        return (
            True,
            None,
            False,
            f"Unsupported Playwright selector '{cleaned}'; role=heading must use role=heading[name='...'] syntax.",
        )
    match = _ROLE_HEADING_SELECTOR_RE.match(cleaned)
    if not match:
        return (
            True,
            None,
            False,
            f"Bare or invalid role=heading selector '{cleaned}' requires explicit [name='...'].",
        )
    name = " ".join(match.group(2).split()).strip()
    if not name:
        return True, None, False, f"Heading selector '{cleaned}' has an empty [name=''] attribute."
    return True, name, bool(match.group(3)), None


def extract_heading_selector_tag(selector: str) -> str | None:
    """Return the heading tag level (h1..h6) implied by a heading selector, if any."""
    match = _HEADING_TAG_PREFIX_RE.match(selector or "")
    return match.group(1).lower() if match else None


def prefer_accessible_heading_selector(
    selector: str,
    *,
    heading_items: list[HeadingInfo],
) -> str:
    """Use an exact accessible role locator when explicit evidence uniquely identifies a heading."""
    requested_tag = extract_heading_selector_tag(selector)
    has_text_match = _HAS_TEXT_RE.search(selector or "")
    if not requested_tag or not has_text_match:
        return selector

    requested_text = " ".join(has_text_match.group(1).split()).strip()
    matches = [
        heading
        for heading in heading_items
        if heading.tag == requested_tag
        and heading.tag_evidence == "explicit_dom"
        and heading.text.strip() == requested_text
        and heading.accessible_name_evidence == "explicit_dom"
        and heading.accessible_name
        and heading.accessible_name.strip() == requested_text
    ]
    if len(matches) != 1 or any(char in requested_text for char in ("'", '"')):
        return selector

    return f"role=heading[name='{requested_text}']"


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
    is_role, role_name, role_ci, role_err = parse_role_heading_selector(selector)
    if is_role:
        if role_err or not role_name:
            err_cat: StepErrorCategory = (
                "missing_evidence" if role_err and "requires explicit" in role_err else "unverified_expectation"
            )
            return None, None, role_err or "Invalid role=heading selector.", err_cat

        role_key = role_name.lower()

        def _item_matches_role(h: HeadingInfo) -> bool:
            candidate_name = " ".join((h.accessible_name or h.text or "").split()).strip()
            if not candidate_name:
                return False
            if role_ci:
                return candidate_name.lower() == role_key
            return candidate_name.lower() == role_key

        all_matching = [h for h in heading_items if _item_matches_role(h)]
        if len(all_matching) > 1:
            return (
                None,
                None,
                f"Heading selector '{selector}' matches multiple headings named '{role_name}' on '{current_page_url}'; ambiguous target blocked.",
                "ambiguous_element",
            )
        if not all_matching:
            in_page = any(h.strip().lower() == role_key for h in page_headings)
            if in_page:
                return (
                    None,
                    None,
                    f"Heading '{role_name}' on '{current_page_url}' lacks explicit_dom accessible_name provenance; cannot verify '{selector}' deterministically.",
                    "unverified_expectation",
                )
            return (
                None,
                None,
                f"Heading '{role_name}' was not found in structured exploration evidence for '{current_page_url}'.",
                "missing_evidence",
            )

        target_h = all_matching[0]
        if target_h.accessible_name_evidence != "explicit_dom" or not target_h.accessible_name:
            return (
                None,
                None,
                f"Heading '{role_name}' on '{current_page_url}' has unverified accessible_name provenance ('{target_h.accessible_name_evidence}'); cannot verify '{selector}' deterministically.",
                "unverified_expectation",
            )
        if not role_ci and target_h.accessible_name.strip() != role_name:
            return (
                None,
                None,
                f"Case-sensitive selector '{selector}' does not exactly match observed accessible name '{target_h.accessible_name}' on '{current_page_url}'.",
                "unverified_expectation",
            )
        verified_tag = (
            target_h.tag
            if target_h.tag and target_h.tag_evidence == "explicit_dom"
            else None
        )
        return verified_tag, target_h.accessible_name, None, None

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
    # Preserve every independently verified accessible-name DOM node so genuine multi-element
    # DOM duplicates remain ambiguous; deduplicate identical legacy/static tag records.
    deduped_items: list[HeadingInfo] = []
    seen_heading_sigs: set[tuple[str, str | None, str]] = set()
    for h in heading_items:
        if h.accessible_name_evidence == "explicit_dom":
            deduped_items.append(h)
            continue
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
            if h_item.accessible_name:
                evidence_strings.append(h_item.accessible_name)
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


def build_page_evidence_index(
    exploration: WebsiteExploration,
    page_url: str | None,
) -> tuple[set[str], set[str]]:
    """Build exact_lower and evidence_tokens strictly scoped to one inspected page_url."""
    target_url = page_url or exploration.url
    page_info = find_page_info(exploration, target_url)
    if page_info is None:
        return set(), set()

    evidence_strings: list[str] = [page_info.url]
    if page_info.title:
        evidence_strings.append(page_info.title)
    if page_info.description:
        evidence_strings.append(page_info.description)
    evidence_strings.extend(page_info.headings)
    for h_item in page_info.heading_items:
        if h_item.text:
            evidence_strings.append(h_item.text)
        if h_item.accessible_name:
            evidence_strings.append(h_item.accessible_name)
    for link in _source_page_links(exploration, source_page_url=page_info.url, page_info=page_info):
        for val in (link.text, link.url):
            if val:
                evidence_strings.append(val)
    for btn in page_info.buttons:
        _collect_button_evidence_strings(btn, evidence_strings)
    for form in page_info.forms:
        _collect_form_evidence_strings(form, evidence_strings, include_page_url=False)
    for field in getattr(page_info, "inputs", []) or []:
        _collect_field_evidence_strings(field, evidence_strings)
    for cb in page_info.checkbox_items:
        for val in (cb.label, cb.selector, cb.tag):
            if val:
                evidence_strings.append(val)
    evidence_strings.extend(page_info.interactive_elements)
    evidence_strings.extend(page_info.page_sections)

    exact_lower: set[str] = set()
    tokens: set[str] = set()
    for text in evidence_strings:
        cleaned = " ".join(text.split()).lower()
        if cleaned:
            exact_lower.add(cleaned)
            tokens.update(extract_meaningful_tokens(cleaned))
    return exact_lower, tokens


def is_grounded_item(
    candidate: str,
    *,
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> bool:
    cleaned = " ".join(sanitize_locator_hint(candidate).split()).lower()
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
        cleaned = sanitize_locator_hint(hint)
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
    for cleaned in extract_urls_from_text(instruction):
        if not same_origin(cleaned, exploration_root_url):
            return None, f"Blocked cross-origin URL '{cleaned}'.", "safety_blocked"
        key = normalized_url_key(cleaned)
        if key in inspected_urls:
            return inspected_urls[key], None, None
        return None, f"Target URL '{cleaned}' was not among inspected pages.", "ambiguous_element"

    for match in extract_paths_from_text(instruction):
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

    selector = sanitize_locator_hint(selector)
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
    s = selector.lower().strip()
    if kind == "heading":
        return (
            any(s.startswith(prefix) for prefix in ("h1", "h2", "h3", "h4", "h5", "h6"))
            or s.startswith("role=heading")
        )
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
    raw_start_url = resolved_page_url or getattr(test_case, "page_url", None) or exploration.url
    current_page_url = unwrap_markdown_url_value(str(raw_start_url))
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

        if _PAGE_TITLE_RE.search(lower):
            observed_title = page_info.title.strip() if page_info and page_info.title else ""
            quoted_titles = [
                " ".join(title.split()).strip()
                for title in _QUOTED_TEXT_RE.findall(instruction)
            ]
            if not observed_title:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target="document.title",
                        block_reason="Page title is missing from inspected page evidence.",
                        error_category="missing_evidence",
                    )
                )
                continue
            if quoted_titles and observed_title not in quoted_titles:
                compiled.append(
                    CompiledAction(
                        step_number=idx,
                        instruction=instruction,
                        action="blocked_ambiguous",
                        target="document.title",
                        block_reason=(
                            "Requested page title does not exactly match the inspected page title."
                        ),
                        error_category="unverified_expectation",
                    )
                )
                continue
            compiled.append(
                CompiledAction(
                    step_number=idx,
                    instruction=instruction,
                    action="assert_page_title",
                    target="document.title",
                    expected=f"Page title is exactly '{observed_title}'",
                    expected_text=observed_title,
                )
            )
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
            heading_selectors = [
                prefer_accessible_heading_selector(
                    selector,
                    heading_items=list(page_info.heading_items) if page_info else [],
                )
                for selector in heading_selectors
            ]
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
                _, role_name, _, _ = parse_role_heading_selector(sel)
                sel_quoted = (
                    role_name
                    or (" ".join(has_text_m.group(1).split()).strip() if has_text_m else None)
                )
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

    for seq_idx, action_item in enumerate(compiled, start=1):
        action_item.step_number = seq_idx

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
    base_url = initial_page_url or getattr(test_case, "page_url", None) or exploration.url
    dest_url = base_url
    for st in compiled_steps:
        if st.action in {"navigate", "navigate_link"} and st.expected_url:
            dest_url = st.expected_url
    base_page = find_page_info(exploration, base_url)
    source_links = _source_page_links(exploration, source_page_url=base_url, page_info=base_page)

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
    expected_dest_url: str | None = None
    if (
        _EXPECTED_URL_NAV_RE.search(exp_lower)
        or extract_urls_from_text(expected_result)
        or extract_paths_from_text(expected_result)
    ):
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
            expected_dest_url = effective_expected_url
            required.append(
                RequiredAssertion(
                    kind="url",
                    description=f"Browser URL reaches {effective_expected_url}",
                    expected_url=effective_expected_url,
                )
            )

    dest_page = find_page_info(exploration, expected_dest_url or dest_url)
    expected_dest_page = find_page_info(exploration, expected_dest_url) if expected_dest_url else None

    # Mask URLs and route paths before scanning prose for UI element nouns
    # (so '/checkboxes' or '/login' in expected_result is treated as a URL, not a checkbox/form control).
    exp_prose_lower = _PATH_RE.sub(
        " ",
        _URL_RE.sub(" ", unwrap_markdown_urls_in_text(expected_result)),
    ).strip().lower()

    # 3. Expected heading visibility
    matched_heading_terms: list[str] = []
    if _HEADING_RE.search(exp_prose_lower):
        candidate_headings = list(
            dict.fromkeys(
                [
                    *(dest_page.headings if dest_page else []),
                    *(expected_dest_page.headings if expected_dest_page else []),
                    *(base_page.headings if base_page else []),
                ]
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
    exp_controls_lower = re.sub(
        r"\bheading(?:s)?\s+checkboxes\b|\bcheckboxes\s+heading(?:s)?\b",
        " heading ",
        exp_controls_lower,
    )

    # 4. Expected form / input visibility & attributes
    if _EXPECTED_INPUT_OR_FORM_RE.search(exp_controls_lower):
        dest_field_objs = [
            *(getattr(dest_page, "inputs", []) or [] if dest_page else []),
            *(fld for frm in (dest_page.forms if dest_page else exploration.forms) for fld in frm.fields),
        ]
        dest_fields = [fld.name for fld in dest_field_objs if fld.name]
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
        "assert_page_title",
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
        elif st.action == "assert_page_title":
            action_sigs.append(
                ("assert_page_title", _normalize_target_token(st.expected_text or ""))
            )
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


_EXPLICIT_HEADING_TAG_RE = re.compile(r"(?<![a-z0-9_-])h([1-6])(?![a-z0-9_-])", re.IGNORECASE)
_MASKED_FIELD_RE = re.compile(
    r"\b(?:masked|obscured|hidden\s+characters|type\s*=?\s*['\"]?password['\"]?)\b",
    re.IGNORECASE,
)
_DISABLED_TRUE_RE = re.compile(r"(?<!not\s)\bdisabled\b", re.IGNORECASE)
_ENABLED_TRUE_RE = re.compile(r"\b(?:not\s+disabled|enabled)\b", re.IGNORECASE)
_CHECKED_EXPECT_RE = re.compile(r"\bunchecked\b|\bnot\s+checked\b|\bchecked\b", re.IGNORECASE)
_CLAUSE_CB_STATE_RE = re.compile(r"\bunchecked\b|\bnot\s+checked\b|\bchecked\b", re.IGNORECASE)
_AMBIGUOUS_CB_RE = re.compile(
    r"\b(?:checked\s+or\s+unchecked|unchecked\s+or\s+checked|either\s+(?:checked|unchecked))\b",
    re.IGNORECASE,
)
_PLACEHOLDER_VALUE_RE = re.compile(
    r"""\bplaceholder\b\s*(?:=|is|attribute(?:\s+(?:is|of))?|text(?:\s+is)?|:|as)?\s*(?:of\s+)?(?P<q>['"])(.{1,160}?)(?P=q)""",
    re.IGNORECASE,
)
_PRECEDING_PLACEHOLDER_RE = re.compile(
    r"""(?P<q>['"])(.{1,160}?)(?P=q)\s+placeholder\b""",
    re.IGNORECASE,
)
_INPUT_TYPE_VALUE_RE = re.compile(
    r"""(?:\btype\s*(?:=|is|attribute(?:\s+(?:is|of))?|:)\s*['"]?([a-z0-9_-]+)['"]?|\[type\s*=\s*['"]?([a-z0-9_-]+)['"]?\])""",
    re.IGNORECASE,
)
_GENERIC_BUTTON_MODIFIERS = frozenset(
    {
        "the",
        "a",
        "an",
        "all",
        "any",
        "both",
        "each",
        "this",
        "that",
        "visible",
        "displayed",
        "available",
        "present",
        "primary",
        "secondary",
        "main",
        "footer",
        "header",
        "toolbar",
        "sidebar",
        "section",
        "modal",
        "dialog",
        "card",
        "menu",
        "top",
        "bottom",
        "left",
        "right",
        "form",
        "page",
        "disabled",
        "enabled",
        "click",
        "press",
        "tap",
        "hover",
        "select",
        "verify",
        "check",
        "inspect",
        "confirm",
        "ensure",
        "assert",
        "locate",
        "find",
        "show",
        "display",
        "see",
        "trigger",
        "triggers",
        "ui",
        "on",
        "in",
        "at",
        "for",
        "of",
        "to",
        "with",
        "is",
        "are",
        "be",
        "and",
        "or",
    }
)
_LEADING_BUTTON_MODIFIERS = _GENERIC_BUTTON_MODIFIERS
_TRAILING_BUTTON_MODIFIERS = frozenset(
    {
        "visible",
        "displayed",
        "available",
        "present",
        "enabled",
        "disabled",
    }
)
_GENERIC_PROSE_NON_BUTTON_WORDS = frozenset(
    {
        "expected",
        "actual",
        "intended",
        "default",
        "fallback",
        "target",
        "missing",
        "unknown",
        "verified",
        "unverified",
        "grounded",
        "ambiguous",
        "generic",
        "standard",
        "common",
        "custom",
        "same",
        "other",
        "another",
        "first",
        "second",
        "third",
        "existing",
        "remaining",
    }
)
_LOWERCASE_AMBIGUOUS_CONTROL_WORDS = frozenset({"submit", "reset"})
_NON_BUTTON_CONTROL_NOUNS = frozenset(
    {
        "checkbox",
        "checkboxes",
        "input",
        "inputs",
        "field",
        "fields",
        "textbox",
        "dropdown",
        "select",
        "link",
        "links",
        "form",
        "forms",
        "navigation",
        "nav",
        "heading",
        "headings",
        "title",
        "page",
        "url",
        "tab",
        "keyboard",
        "focus",
        "scroll",
        "cookie",
        "attribute",
        "attributes",
        "placeholder",
        "required",
        "disabled",
        "user",
        "browser",
        "step",
        "steps",
        "test",
        "control",
        "controls",
        "action",
        "actions",
        "button",
        "buttons",
    }
)


def _extract_disabled_states(text: str) -> tuple[str, ...]:
    cleaned = text.lower()
    states: set[str] = set()
    if _ENABLED_TRUE_RE.search(cleaned):
        states.add("enabled")
    no_not_disabled = _ENABLED_TRUE_RE.sub(" ", cleaned)
    if _DISABLED_TRUE_RE.search(no_not_disabled):
        states.add("disabled")
    return tuple(sorted(states))


def _extract_placeholder_values(text: str) -> tuple[str, ...]:
    vals: list[str] = []
    for match in _PLACEHOLDER_VALUE_RE.finditer(text):
        cleaned = " ".join(match.group(2).split()).strip().lower()
        if cleaned and cleaned not in vals:
            vals.append(cleaned)
    for match in _PRECEDING_PLACEHOLDER_RE.finditer(text):
        cleaned = " ".join(match.group(2).split()).strip().lower()
        if cleaned and cleaned not in vals:
            vals.append(cleaned)
    return tuple(vals)


def _extract_input_type_values(text: str, *, include_masked: bool = True) -> tuple[str, ...]:
    vals: list[str] = []
    for match in _INPUT_TYPE_VALUE_RE.finditer(text):
        raw = (match.group(1) or match.group(2) or "").strip().lower()
        if raw and raw not in {"checkbox", "submit", "button", "reset"} and raw not in vals:
            vals.append(raw)
    if include_masked and _MASKED_FIELD_RE.search(text) and "password" not in vals:
        vals.append("password")
    return tuple(sorted(vals))


def _extract_button_selector_labels(locator_hints: list[str]) -> tuple[str, ...]:
    """Extract explicit visible label(s) from button/submit locator hints (never [type='submit'])."""
    labels: list[str] = []
    for hint in locator_hints:
        h = (hint or "").strip()
        hl = h.lower()
        if "button" in hl or "type='submit'" in hl or 'type="submit"' in hl or "type='button'" in hl or 'type="button"' in hl:
            ht = _HAS_TEXT_RE.search(h)
            if ht:
                cleaned = " ".join(ht.group(1).split()).strip().lower()
                if cleaned and cleaned not in _TRAILING_BUTTON_MODIFIERS and cleaned not in _NON_BUTTON_CONTROL_NOUNS:
                    if cleaned not in labels:
                        labels.append(cleaned)
            al = re.search(r"""\[(?:aria-label|value)\s*=\s*(['"])(.+?)\1""", h, re.IGNORECASE)
            if al:
                cleaned = " ".join(al.group(2).split()).strip().lower()
                if cleaned and cleaned not in _TRAILING_BUTTON_MODIFIERS and cleaned not in _NON_BUTTON_CONTROL_NOUNS:
                    if cleaned not in labels:
                        labels.append(cleaned)
    return tuple(labels)


def _button_target_in_text(target: str, haystack: str) -> bool:
    """Match a button target with token boundaries that support symbolic labels like '+ Add' or '$ Pay'."""
    cleaned = " ".join(str(target or "").split()).strip().lower()
    if not cleaned:
        return False
    escaped = re.escape(cleaned)
    # Require non-alphanumeric boundaries on both sides (so '+ add' matches in 'verify + add button',
    # not inside 'foo+addbar', and 'sign in' does not match inside 'resign instead').
    pattern = rf"(?:^|(?<![a-z0-9_])){escaped}(?:$|(?![a-z0-9_]))"
    return bool(re.search(pattern, haystack.lower()))


def _extract_button_targets_from_test(
    title: str,
    steps: list[str],
    expected: str,
    locator_hints: list[str],
) -> tuple[str, ...]:
    """Extract explicit visible button/control/action targets from selectors and actionable prose.

    Preserves multi-word labels ('Save Changes', 'Sign In', 'Log On', 'Save and Continue'),
    symbolic labels ('+ Add', '$ Pay', '@ Mention'), and targets phrased as '<Target> control' or
    '<Target> action', while never treating `type='submit'`/`type='reset'` or generic prose
    ('Expected control', 'submit control behavior') as visible button labels.
    """
    targets: list[str] = []
    excluded_all = (
        _LEADING_BUTTON_MODIFIERS
        | _TRAILING_BUTTON_MODIFIERS
        | _GENERIC_PROSE_NON_BUTTON_WORDS
        | _NON_BUTTON_CONTROL_NOUNS
    )

    def _add(raw: str | None) -> None:
        if not raw:
            return
        cleaned = " ".join(str(raw).split()).strip().lower()
        if not cleaned or cleaned in excluded_all:
            return
        if cleaned not in targets:
            targets.append(cleaned)

    for lbl in _extract_button_selector_labels(locator_hints):
        _add(lbl)

    noun_group = r"(?:buttons?|btns?|controls?|actions?|ctas?)"
    quoted_before_re = re.compile(rf"""(?P<q>['"])([^'"]{{1,80}})(?P=q)\s+{noun_group}\b""", re.IGNORECASE)
    quoted_after_re = re.compile(
        rf"""\b{noun_group}\s+(?:labeled|named|with\s+(?:text|label))?\s*(?P<q>['"])([^'"]{{1,80}})(?P=q)""",
        re.IGNORECASE,
    )
    token_part = r"(?:[+$@#]\s*)?[A-Za-z0-9&'][A-Za-z0-9'&_-]*"
    phrase_before_re = re.compile(
        rf"""(?:^|(?<=[\s(\['"]))({token_part}(?:\s+{token_part}){{0,4}})\s+({noun_group})\b""",
        re.IGNORECASE,
    )

    for segment in [title, *steps, expected]:
        seg = str(segment or "")
        for m in quoted_before_re.finditer(seg):
            _add(m.group(2))
        for m in quoted_after_re.finditer(seg):
            _add(m.group(2))

        for m in phrase_before_re.finditer(seg):
            raw_phrase = m.group(1)
            noun_used = m.group(2).lower()
            is_plural_noun = noun_used in {"buttons", "btns", "controls", "actions", "ctas"}
            # Split multi-button coordinations only on plural nouns (e.g. 'Save Changes and Discard Changes buttons'),
            # keeping single multi-word labels like 'Save and Continue button' intact.
            parts = (
                re.split(r"\s+(?:and|&)\s+", raw_phrase, flags=re.IGNORECASE)
                if is_plural_noun
                else [raw_phrase]
            )
            for part in parts:
                words = [w.strip(".,:;!?") for w in part.split() if w.strip(".,:;!?")]
                while words and words[0].lower() in _LEADING_BUTTON_MODIFIERS:
                    words.pop(0)
                while words and words[-1].lower() in _TRAILING_BUTTON_MODIFIERS:
                    words.pop()
                if not words:
                    continue
                tail_lower = words[-1].lower()
                if tail_lower in _NON_BUTTON_CONTROL_NOUNS or tail_lower in _GENERIC_PROSE_NON_BUTTON_WORDS:
                    continue
                if all(w.lower() in excluded_all for w in words):
                    continue
                if noun_used not in {"button", "buttons", "btn", "btns"}:
                    if any(w.lower() in _NON_BUTTON_CONTROL_NOUNS for w in words):
                        continue
                    # Ignore generic lowercase control descriptors like 'Check submit control behavior'
                    # while preserving real capitalized targets like 'Export control' or 'primary Login action'.
                    if all(w[0].islower() for w in words if w) and words[-1].lower() in _LOWERCASE_AMBIGUOUS_CONTROL_WORDS:
                        continue
                _add(" ".join(words))

    return tuple(targets)


def _extract_checkbox_ordinal_states(prose_lower: str) -> tuple[tuple[tuple[int | None, bool | None], ...], bool]:
    """Pair each checkbox ordinal deterministically with its intended state; flag ambiguity safely."""
    if not _CHECKBOX_RE.search(prose_lower):
        return (), False

    if _AMBIGUOUS_CB_RE.search(prose_lower):
        return (), True

    clauses = [c.strip() for c in re.split(r"[.;\n,]+", prose_lower) if c.strip()]
    pairs_by_ord: dict[int | None, bool | None] = {}
    is_ambiguous = False

    def _record(ord_num: int | None, state_val: bool) -> None:
        nonlocal is_ambiguous
        if ord_num in pairs_by_ord and pairs_by_ord[ord_num] is not None and pairs_by_ord[ord_num] != state_val:
            is_ambiguous = True
            return
        pairs_by_ord[ord_num] = state_val

    for clause in clauses:
        if not _CHECKBOX_RE.search(clause):
            continue
        if _AMBIGUOUS_CB_RE.search(clause):
            return (), True

        ord_matches = list(_CHECKBOX_ORDINAL_RE.finditer(clause))
        state_matches = list(_CLAUSE_CB_STATE_RE.finditer(clause))

        if not ord_matches:
            distinct_states = {
                False if ("unchecked" in m.group(0) or "not checked" in m.group(0)) else True
                for m in state_matches
            }
            if len(distinct_states) > 1:
                return (), True
            if len(distinct_states) == 1:
                _record(None, next(iter(distinct_states)))
            elif None not in pairs_by_ord:
                pairs_by_ord[None] = None
            continue

        consumed_state_idxs: set[int] = set()
        pending_conjunction_ords: list[int] = []

        for idx, om in enumerate(ord_matches):
            ord_num = int(om.group(1))
            next_ord_start = ord_matches[idx + 1].start() if idx + 1 < len(ord_matches) else len(clause)

            between = clause[om.end() : next_ord_start]
            forward_states = [
                (si, sm)
                for si, sm in enumerate(state_matches)
                if si not in consumed_state_idxs and om.end() <= sm.start() < next_ord_start
            ]

            if forward_states:
                distinct_vals = {
                    False if ("unchecked" in sm.group(0) or "not checked" in sm.group(0)) else True
                    for _, sm in forward_states
                }
                if len(distinct_vals) > 1:
                    return (), True
                resolved_state = next(iter(distinct_vals))
                for si, _ in forward_states:
                    consumed_state_idxs.add(si)
                for p_ord in pending_conjunction_ords:
                    _record(p_ord, resolved_state)
                pending_conjunction_ords.clear()
                _record(ord_num, resolved_state)
                continue

            # Pure conjunction connecting to next ordinal (e.g. "checkbox 1 and checkbox 2 are checked")
            if idx + 1 < len(ord_matches) and re.fullmatch(r"\s*(?:and|&|both)\s*", between):
                pending_conjunction_ords.append(ord_num)
                continue

            # No forward state and not a conjunction chain: flush pending unknowns safely.
            for p_ord in pending_conjunction_ords:
                pairs_by_ord.setdefault(p_ord, None)
            pending_conjunction_ords.clear()

            # Check lookbehind ONLY before this ordinal and AFTER any previously consumed state/ordinal.
            prev_ord_end = ord_matches[idx - 1].end() if idx > 0 else 0
            last_consumed_end = max(
                (state_matches[si].end() for si in consumed_state_idxs if state_matches[si].end() <= om.start()),
                default=0,
            )
            bound_start = max(prev_ord_end, last_consumed_end)
            backward_states = [
                (si, sm)
                for si, sm in enumerate(state_matches)
                if si not in consumed_state_idxs and bound_start <= sm.start() and sm.end() <= om.start()
            ]
            if backward_states:
                distinct_vals = {
                    False if ("unchecked" in sm.group(0) or "not checked" in sm.group(0)) else True
                    for _, sm in backward_states
                }
                if len(distinct_vals) > 1:
                    return (), True
                si, _ = backward_states[-1]
                consumed_state_idxs.add(si)
                _record(ord_num, next(iter(distinct_vals)))
            else:
                pairs_by_ord.setdefault(ord_num, None)

        for p_ord in pending_conjunction_ords:
            pairs_by_ord.setdefault(p_ord, None)

    return tuple((ord_num, state_val) for ord_num, state_val in pairs_by_ord.items()), is_ambiguous


def _extract_field_bound_attributes(
    test_case: TestCase | Any,
    known_field_names: set[str],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Extract input `type` and `placeholder` expectations bound to their specific field names."""
    field_types: dict[str, set[str]] = {}
    field_placeholders: dict[str, set[str]] = {}

    # Gather field names known from exploration plus any [name='...'] selector in the test case.
    candidate_names = {n.strip().lower() for n in known_field_names if n and n.strip()}
    for hint in (getattr(test_case, "locator_hints", None) or []):
        for nm in _NAME_ATTR_RE.findall(str(hint or "")):
            if nm.strip():
                candidate_names.add(nm.strip().lower())

    for ref in (getattr(test_case, "referenced_elements", None) or []):
        toks = extract_meaningful_tokens(str(ref or ""))
        for tok in toks:
            if tok not in _BOILERPLATE_TOKENS and len(tok) >= 2:
                candidate_names.add(tok)

    def _fields_in_text(txt: str) -> set[str]:
        found: set[str] = set()
        low = txt.lower()
        for nm in _NAME_ATTR_RE.findall(txt):
            if nm.strip():
                found.add(nm.strip().lower())
        for fname in candidate_names:
            if re.search(rf"\b{re.escape(fname)}\b", low):
                found.add(fname)
        return found

    lines = [
        *[str(s or "") for s in (getattr(test_case, "steps", None) or [])],
        str(getattr(test_case, "expected_result", "") or ""),
    ]
    for line in lines:
        # Split into sub-clauses so multi-field assertions ("username type=text and password type=password")
        # bind each attribute strictly to its own field rather than cross-contaminating.
        subclauses = [c.strip() for c in re.split(r"[.;]+|\s+and\s+|\s*,\s*", line) if c.strip()]
        line_fields = _fields_in_text(line)
        for sub in subclauses:
            sub_fields = _fields_in_text(sub)
            target_fields = sub_fields if sub_fields else (line_fields if len(line_fields) == 1 else set())
            if len(target_fields) != 1:
                continue
            fname = next(iter(target_fields))
            for tp in _extract_input_type_values(sub):
                field_types.setdefault(fname, set()).add(tp)
            for ph in _extract_placeholder_values(sub):
                field_placeholders.setdefault(fname, set()).add(ph)

    return field_types, field_placeholders


@dataclass(frozen=True)
class SemanticConstraints:
    """Captured semantic intent of a TestCase to forbid weakening during regeneration."""

    page_url: str | None
    category: str
    explicit_heading_tags: tuple[str, ...]
    requires_masked_password: bool
    requires_required_true: bool
    requires_required_false: bool
    requires_placeholder: bool
    expected_placeholder_values: tuple[str, ...]
    expected_input_types: tuple[str, ...]
    disabled_states: tuple[str, ...]
    checkbox_states: tuple[tuple[int | None, bool | None], ...]
    ambiguous_checkbox: bool
    requires_link_navigation: bool
    requires_button_assertion: bool
    expected_button_targets: tuple[str, ...]
    referenced_elements: tuple[str, ...]
    objective_tokens: tuple[str, ...]


def extract_semantic_constraints(test_case: TestCase | Any) -> SemanticConstraints:
    """Extract objective, attribute, tag-level, and behavioral constraints from a TestCase."""
    title = str(getattr(test_case, "title", "") or "")
    desc = str(getattr(test_case, "description", "") or "")
    steps = [str(s or "") for s in (getattr(test_case, "steps", []) or [])]
    expected = str(getattr(test_case, "expected_result", "") or "")
    locator_hints = [str(h or "") for h in (getattr(test_case, "locator_hints", []) or [])]
    refs = [str(r or "").strip() for r in (getattr(test_case, "referenced_elements", []) or []) if r and str(r).strip()]

    # Derive behavioral/attribute constraints strictly from actionable fields (title, steps, expected),
    # never from explanatory `description` prose.
    actionable_prose = " ".join([title, *steps, expected])
    actionable_lower = actionable_prose.lower()

    tags = tuple(sorted({f"h{m}" for m in _EXPLICIT_HEADING_TAG_RE.findall(actionable_prose)}))
    masked = bool(_MASKED_FIELD_RE.search(actionable_prose))

    # Track 'not required'/'optional' independently from positive 'required' in multi-field tests.
    req_false = bool(_NOT_REQUIRED_ATTR_RE.search(actionable_lower))
    cleaned_for_req = _NOT_REQUIRED_ATTR_RE.sub(" ", actionable_lower)
    req_true = bool(_REQUIRED_ATTR_RE.search(cleaned_for_req))

    req_placeholder = "placeholder" in actionable_lower
    placeholder_vals = _extract_placeholder_values(actionable_prose)
    input_types = _extract_input_type_values(actionable_prose)
    disabled_states = _extract_disabled_states(actionable_prose)
    cb_pairs, ambiguous_cb = _extract_checkbox_ordinal_states(actionable_lower)

    # Detect link-click navigation intent even if initial step compilation blocked on missing locator.
    has_click_link_step = any(_CLICK_LINK_RE.search(s.lower()) for s in steps)
    has_nav_link_intent = has_click_link_step or (
        str(getattr(test_case, "category", "") or "") == "navigation"
        and any(re.search(r"\b(?:click|follow|activate|select)\b", s.lower()) for s in steps)
    )

    has_button_intent = bool(
        any(_BUTTON_RE.search(s.lower()) for s in steps)
        or _BUTTON_RE.search(expected.lower())
        or _BUTTON_RE.search(title.lower())
    )
    button_targets = _extract_button_targets_from_test(title, steps, expected, locator_hints)

    cleaned_refs: list[str] = []
    for ref in refs:
        toks = extract_meaningful_tokens(ref)
        if toks and not toks.issubset(_BOILERPLATE_TOKENS):
            cleaned_refs.append(ref)

    obj_stopwords = {
        "verify",
        "check",
        "test",
        "confirm",
        "ensure",
        "page",
        "loads",
        "visible",
        "exists",
        "displays",
        "correctly",
        "properly",
        "expected",
    }
    obj_tokens = tuple(
        sorted(
            tok
            for tok in extract_meaningful_tokens(f"{title} {desc}")
            if tok not in obj_stopwords
        )
    )
    return SemanticConstraints(
        page_url=getattr(test_case, "page_url", None),
        category=str(getattr(test_case, "category", "") or ""),
        explicit_heading_tags=tags,
        requires_masked_password=masked,
        requires_required_true=req_true,
        requires_required_false=req_false,
        requires_placeholder=req_placeholder,
        expected_placeholder_values=placeholder_vals,
        expected_input_types=input_types,
        disabled_states=disabled_states,
        checkbox_states=cb_pairs,
        ambiguous_checkbox=ambiguous_cb,
        requires_link_navigation=has_nav_link_intent,
        requires_button_assertion=has_button_intent,
        expected_button_targets=button_targets,
        referenced_elements=tuple(dict.fromkeys(cleaned_refs)),
        objective_tokens=obj_tokens,
    )


def _canonical_compiled_action_sequence(
    compiled_steps: list[CompiledAction],
    *,
    include_blocked: bool = False,
) -> tuple[tuple[Any, ...], ...]:
    """Collapse compiled steps into ordered, target-aware semantic action signatures."""
    canonical: list[tuple[Any, ...]] = []

    for step in compiled_steps:
        action = step.action

        # An opening "navigate/open" step merely establishes the starting page. It is
        # redundant with the test case's page_url and should not create an ordering constraint.
        if action == "navigate" and step.step_number == 1:
            continue

        # Blocked actions describe execution limitations, not positive original intent.
        # Include them for candidate sequences so an extra unsupported action cannot disappear.
        if action in {"blocked_safety", "blocked_ambiguous"}:
            if include_blocked:
                canonical.append(
                    (
                        action,
                        _normalize_target_token(step.target or ""),
                        _normalize_target_token(step.block_reason or ""),
                        _normalize_target_token(step.error_category or ""),
                    )
                )
            continue

        targets = [
            _normalize_target_token(target)
            for target in ([step.target] if step.target else []) + list(step.extra_targets or [])
            if target
        ]

        if action == "navigate_link":
            destination = normalized_url_key(step.expected_url or step.target or "")
            canonical.append(("navigate_link", destination))
        elif action == "navigate":
            destination = normalized_url_key(step.expected_url or step.target or "")
            canonical.append(("navigate", destination))
        elif action == "assert_url":
            destination = normalized_url_key(step.expected_url or step.target or "")
            canonical.append(("assert_url", destination))
        elif action == "assert_page_title":
            canonical.append(
                ("assert_page_title", _normalize_target_token(step.expected_text or ""))
            )
        elif action == "assert_heading_visible":
            heading_targets = targets
            heading_texts = list(step.expected_texts or ())
            heading_tags = list(step.expected_tags or ())

            if heading_targets:
                for index, target in enumerate(heading_targets):
                    text = (
                        _normalize_target_token(heading_texts[index])
                        if index < len(heading_texts) and heading_texts[index]
                        else target
                    )
                    tag = (
                        _normalize_target_token(heading_tags[index])
                        if index < len(heading_tags) and heading_tags[index]
                        else ""
                    )
                    canonical.append(("assert_heading_visible", text, tag))
            elif heading_texts:
                for index, text in enumerate(heading_texts):
                    tag = (
                        _normalize_target_token(heading_tags[index])
                        if index < len(heading_tags) and heading_tags[index]
                        else ""
                    )
                    canonical.append(("assert_heading_visible", _normalize_target_token(text), tag))
            else:
                canonical.append(("assert_heading_visible",))
        elif action == "assert_input_visible":
            fields = list(step.expected_fields or ())
            if fields:
                ordered_fields: list[FieldInfo] = list(fields)
                instruction_lower = step.instruction.lower()

                def _field_position(field: FieldInfo) -> tuple[int, str]:
                    name = _normalize_target_token(field.name or "")
                    position = instruction_lower.find(name) if name else -1
                    return (position if position >= 0 else 10_000, name)

                ordered_fields.sort(key=_field_position)
                for field in ordered_fields:
                    name = _normalize_target_token(field.name or "")
                    field_type = _normalize_target_token(field.type or "")
                    placeholder = _normalize_target_token(field.placeholder or "")
                    required_state = (
                        "required"
                        if field.required is True
                        else "optional"
                        if field.required is False
                        else "unknown"
                    )
                    canonical.append(
                        (
                            "assert_input_visible",
                            name,
                            field_type,
                            placeholder,
                            required_state,
                        )
                    )
            elif targets:
                for target in targets:
                    canonical.append(
                        (
                            "assert_input_visible",
                            target,
                            "required" if step.check_required else "optional" if step.check_not_required else "unknown",
                            bool(step.check_placeholder),
                            bool(step.check_type),
                        )
                    )
            else:
                canonical.append(("assert_input_visible",))
        elif action == "assert_button_visible":
            text = _normalize_target_token(step.expected_text or "")
            tag = _normalize_target_token(step.expected_button_tag or "")
            button_type = _normalize_target_token(step.expected_button_type or "")
            if targets:
                for target in targets:
                    canonical.append(
                        (
                            "assert_button_visible",
                            target,
                            text,
                            tag,
                            button_type,
                        )
                    )
            else:
                canonical.append(("assert_button_visible", text, tag, button_type))
        elif action == "assert_checkbox_state":
            if step.expected_indices and step.expected_checked_list:
                for index, checked in zip(step.expected_indices, step.expected_checked_list):
                    canonical.append(
                        (
                            "assert_checkbox_state",
                            str(index),
                            "" if checked is None else str(bool(checked)).lower(),
                        )
                    )
            else:
                canonical.append(
                    (
                        "assert_checkbox_state",
                        targets[0] if targets else "",
                        "" if step.expected_checked is None else str(bool(step.expected_checked)).lower(),
                        "" if step.expected_total_count is None else str(step.expected_total_count),
                    )
                )
        elif targets:
            for target in targets:
                canonical.append((action, target))
        else:
            canonical.append((action,))

    return tuple(canonical)


def _ordered_action_subsequence_indices(
    original: tuple[tuple[Any, ...], ...],
    candidate: tuple[tuple[Any, ...], ...],
) -> tuple[int, ...] | None:
    candidate_index = 0
    preserved_indices: list[int] = []
    for original_action in original:
        while (
            candidate_index < len(candidate)
            and candidate[candidate_index] != original_action
        ):
            candidate_index += 1
        if candidate_index >= len(candidate):
            return None
        preserved_indices.append(candidate_index)
        candidate_index += 1
    return tuple(preserved_indices)


def _missing_required_assertions(
    original_action_sequence: tuple[tuple[Any, ...], ...],
    required_assertions: list[RequiredAssertion],
    *,
    requires_link_navigation: bool = False,
) -> list[RequiredAssertion]:
    missing: list[RequiredAssertion] = []

    for required in required_assertions:
        if required.kind == "unsupported":
            continue

        represented = False
        if required.kind == "url" and required.expected_url:
            expected_destination = normalized_url_key(required.expected_url)
            represented = any(
                action_kind == "assert_url"
                and len(action) > 1
                and normalized_url_key(str(action[1] or "")) == expected_destination
                for action in original_action_sequence
                for action_kind in [action[0]]
            )
        elif required.kind == "heading":
            for action in original_action_sequence:
                if action[0] != "assert_heading_visible":
                    continue
                if not required.target_terms:
                    represented = True
                    break
                text = _normalize_target_token(str(action[1] or ""))
                if any(
                    text == _normalize_target_token(target)
                    for target in required.target_terms
                ):
                    represented = True
                    break
        elif required.kind == "input":
            for action in original_action_sequence:
                if action[0] != "assert_input_visible":
                    continue
                name = _normalize_target_token(str(action[1] or ""))
                if not required.target_terms:
                    represented = True
                    break
                if any(
                    name == _normalize_target_token(target)
                    for target in required.target_terms
                ):
                    represented = True
                    break
        elif required.kind == "button":
            for action in original_action_sequence:
                if action[0] != "assert_button_visible":
                    continue
                target = _normalize_target_token(str(action[1] or ""))
                text = _normalize_target_token(str(action[2] or "")) if len(action) > 2 else ""
                if not required.target_terms:
                    represented = True
                    break
                if any(
                    target == _normalize_target_token(target_term)
                    or text == _normalize_target_token(target_term)
                    for target_term in required.target_terms
                ):
                    represented = True
                    break
        elif required.kind == "checkbox":
            for action in original_action_sequence:
                if action[0] != "assert_checkbox_state":
                    continue
                if required.ordinal is None:
                    represented = True
                    break
                if len(action) > 1 and str(action[1] or "") == str(required.ordinal):
                    represented = True
                    break

        if not represented:
            missing.append(required)

    if requires_link_navigation:
        for required in required_assertions:
            if required.kind != "url" or not required.expected_url:
                continue
            expected_destination = normalized_url_key(required.expected_url)
            represented = any(
                action[0] == "navigate_link"
                and len(action) > 1
                and normalized_url_key(str(action[1] or "")) == expected_destination
                for action in original_action_sequence
            )
            if not represented:
                missing.append(
                    RequiredAssertion(
                        kind="navigation",
                        description=f"Required link navigation reaches {required.expected_url}",
                        expected_url=required.expected_url,
                    )
                )

    return missing


def _canonical_action_matches_required_assertions(
    extra_action: tuple[Any, ...],
    required_assertions: list[RequiredAssertion],
) -> RequiredAssertion | None:
    action_kind = extra_action[0]

    if action_kind in {"navigate_link", "assert_url"}:
        destination = normalized_url_key(str(extra_action[1] or "")) if len(extra_action) > 1 else ""
        if not destination:
            return None
        for required in required_assertions:
            expected_kind = "navigation" if action_kind == "navigate_link" else "url"
            if required.kind == expected_kind and required.expected_url:
                if normalized_url_key(required.expected_url) == destination:
                    return required
        return None

    if action_kind == "assert_heading_visible":
        text = _normalize_target_token(str(extra_action[1] or "")) if len(extra_action) > 1 else ""
        for required in required_assertions:
            if required.kind != "heading":
                continue
            if not required.target_terms:
                return required
            for target_term in required.target_terms:
                normalized_target = _normalize_target_token(target_term)
                if normalized_target and text == normalized_target:
                    return required
        return None

    if action_kind == "assert_input_visible":
        name = _normalize_target_token(str(extra_action[1] or "")) if len(extra_action) > 1 else ""
        for required in required_assertions:
            if required.kind != "input":
                continue
            if not required.target_terms:
                return required
            if any(
                _normalize_target_token(target) == name
                for target in required.target_terms
            ):
                return required
        return None

    if action_kind == "assert_button_visible":
        target = _normalize_target_token(str(extra_action[1] or "")) if len(extra_action) > 1 else ""
        text = _normalize_target_token(str(extra_action[2] or "")) if len(extra_action) > 2 else ""
        for required in required_assertions:
            if required.kind != "button":
                continue
            if not required.target_terms:
                return required
            for target_term in required.target_terms:
                normalized_target = _normalize_target_token(target_term)
                if normalized_target and (
                    normalized_target == target
                    or normalized_target == text
                ):
                    return required
        return None

    if action_kind == "assert_checkbox_state":
        if len(extra_action) < 2:
            return None
        ordinal = str(extra_action[1] or "")
        for required in required_assertions:
            if required.kind != "checkbox":
                continue
            if required.ordinal is None:
                return required
            if ordinal == str(required.ordinal):
                return required
        return None

    return None


def _blocked_step_matches_required_assertion(
    step: CompiledAction,
    required: RequiredAssertion,
) -> bool:
    instruction = step.instruction or ""
    normalized_instruction = _normalize_target_token(instruction)

    if required.kind == "navigation":
        return bool(_CLICK_LINK_RE.search(instruction))
    if required.kind == "url":
        if not required.expected_url:
            return bool(extract_urls_from_text(instruction) or extract_paths_from_text(instruction))
        return any(
            normalized_url_key(found_url) == normalized_url_key(required.expected_url)
            for found_url in extract_urls_from_text(instruction)
        )

    if required.kind == "heading" and not _HEADING_RE.search(instruction):
        return False
    if required.kind == "input" and not _INPUT_RE.search(instruction):
        return False
    if required.kind == "button" and not re.search(
        r"\b(?:button|buttons|action|control|cta)\b",
        instruction,
        re.IGNORECASE,
    ):
        return False
    if required.kind == "checkbox" and not _CHECKBOX_RE.search(instruction):
        return False
    if required.kind not in {"heading", "input", "button", "checkbox"}:
        return False
    if not required.target_terms:
        return True

    padded_instruction = f" {normalized_instruction} "
    return any(
        f" {_normalize_target_token(target)} " in padded_instruction
        for target in required.target_terms
        if _normalize_target_token(target)
    )


def _required_assertion_original_position(
    required: RequiredAssertion,
    original_compiled_steps: list[CompiledAction],
    original_action_sequence: tuple[tuple[Any, ...], ...],
) -> tuple[int, int]:
    action_position = 0
    for step_index, step in enumerate(original_compiled_steps):
        if step.action in {"blocked_ambiguous", "blocked_safety"}:
            if _blocked_step_matches_required_assertion(step, required):
                return action_position, step_index
            continue
        action_position += len(_canonical_compiled_action_sequence([step]))

    return len(original_action_sequence), len(original_compiled_steps)


def validate_regenerated_intent_preserved(
    original_tc: TestCase,
    candidate_tc: TestCase,
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> tuple[bool, str | None]:
    """Verify regenerated TestCase preserves the original objective, actions, assertions, and constraints."""
    orig_page = normalized_url_key(original_tc.page_url) if original_tc.page_url else None
    cand_page = normalized_url_key(candidate_tc.page_url) if candidate_tc.page_url else None
    if orig_page != cand_page:
        return False, "Regenerated test changed target page_url from original test."
    if candidate_tc.category != original_tc.category:
        return False, "Regenerated test changed category from original test."

    orig_c = extract_semantic_constraints(original_tc)
    cand_c = extract_semantic_constraints(candidate_tc)

    cand_exec_prose = " ".join(
        [
            *[str(s or "") for s in candidate_tc.steps],
            str(candidate_tc.expected_result or ""),
            *[str(h or "") for h in candidate_tc.locator_hints],
        ]
    )
    cand_exec_lower = cand_exec_prose.lower()
    cand_exec_and_refs_lower = " ".join(
        [cand_exec_prose, *[str(r or "") for r in candidate_tc.referenced_elements]]
    ).lower()

    if orig_c.ambiguous_checkbox or cand_c.ambiguous_checkbox:
        return False, "Checkbox state expectation is ambiguous or contradictory; manual review required."

    if orig_c.explicit_heading_tags:
        cand_exec_tags = {f"h{m}" for m in _EXPLICIT_HEADING_TAG_RE.findall(cand_exec_prose)}
        if not set(orig_c.explicit_heading_tags).issubset(cand_exec_tags):
            return (
                False,
                f"Regenerated test dropped explicit heading tag intent {list(orig_c.explicit_heading_tags)}.",
            )

    if orig_c.requires_masked_password and (
        not cand_c.requires_masked_password or not _MASKED_FIELD_RE.search(cand_exec_prose)
    ):
        return False, "Regenerated test weakened password masking/type='password' intent."

    cand_cleaned_req = _NOT_REQUIRED_ATTR_RE.sub(" ", cand_exec_lower)
    if orig_c.requires_required_true and (
        not cand_c.requires_required_true or not _REQUIRED_ATTR_RE.search(cand_cleaned_req)
    ):
        return False, "Regenerated test dropped 'required' attribute constraint."
    if orig_c.requires_required_false and (
        not cand_c.requires_required_false or not _NOT_REQUIRED_ATTR_RE.search(cand_exec_lower)
    ):
        return False, "Regenerated test dropped 'not required' / optional attribute constraint."

    if orig_c.requires_placeholder and (
        not cand_c.requires_placeholder or "placeholder" not in cand_exec_lower
    ):
        return False, "Regenerated test dropped placeholder expectation."
    if orig_c.expected_placeholder_values:
        cand_ph_vals = set(_extract_placeholder_values(cand_exec_prose))
        for ph_val in orig_c.expected_placeholder_values:
            if ph_val not in cand_ph_vals and ph_val not in cand_exec_lower:
                return False, f"Regenerated test changed or dropped expected placeholder '{ph_val}'."

    if orig_c.expected_input_types:
        cand_input_types = set(_extract_input_type_values(cand_exec_prose))
        if not set(orig_c.expected_input_types).issubset(cand_input_types):
            return (
                False,
                f"Regenerated test altered or dropped expected input type(s) {list(orig_c.expected_input_types)}.",
            )

    # Per-field attribute binding check prevents swapping types/placeholders between two fields.
    known_fields: set[str] = set()
    page_info_for_fields = find_page_info(exploration, original_tc.page_url)
    if page_info_for_fields is not None:
        for fld in (getattr(page_info_for_fields, "inputs", None) or []):
            if fld.name:
                known_fields.add(fld.name.lower())
        for frm in page_info_for_fields.forms:
            for fld in frm.fields:
                if fld.name:
                    known_fields.add(fld.name.lower())
    for frm in exploration.forms:
        for fld in frm.fields:
            if fld.name:
                known_fields.add(fld.name.lower())

    orig_field_types, orig_field_phs = _extract_field_bound_attributes(original_tc, known_fields)
    cand_field_types, cand_field_phs = _extract_field_bound_attributes(candidate_tc, known_fields)
    for fname, req_types in orig_field_types.items():
        if not req_types.issubset(cand_field_types.get(fname, set())):
            return (
                False,
                f"Regenerated test swapped or altered expected type(s) for field '{fname}'.",
            )
    for fname, req_phs in orig_field_phs.items():
        if not req_phs.issubset(cand_field_phs.get(fname, set())):
            return (
                False,
                f"Regenerated test swapped or altered expected placeholder(s) for field '{fname}'.",
            )

    if orig_c.disabled_states:
        cand_dis_states = set(_extract_disabled_states(cand_exec_prose))
        if not set(orig_c.disabled_states).issubset(cand_dis_states):
            return (
                False,
                f"Regenerated test altered or dropped disabled/enabled expectation {list(orig_c.disabled_states)}.",
            )

    if orig_c.checkbox_states:
        cand_cb_states, cand_cb_amb = _extract_checkbox_ordinal_states(cand_exec_lower)
        if cand_cb_amb:
            return False, "Regenerated checkbox state phrasing is ambiguous; manual review required."
        cand_by_ord = {ord_num: st for ord_num, st in cand_cb_states}
        for ord_num, expected_state in orig_c.checkbox_states:
            if expected_state is None:
                continue
            if ord_num is not None:
                if cand_by_ord.get(ord_num) != expected_state:
                    return (
                        False,
                        f"Regenerated test altered or dropped checkbox {ord_num} expected state.",
                    )
            else:
                if not any(st == expected_state for _, st in cand_cb_states):
                    return False, "Regenerated test altered or dropped checkbox default state expectation."

    # Preserve original button targets (from prose/selectors plus matching exploration button labels
    # across the source page, top-level fallback, and any navigated destination pages).
    observed_btn_labels: set[str] = set()
    btn_pages: list[PageInfo] = []
    if page_info_for_fields is not None:
        btn_pages.append(page_info_for_fields)
    compiled_steps_for_nav = compile_test_case_steps(
        original_tc,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
        resolved_page_url=original_tc.page_url,
    )
    for st in compiled_steps_for_nav:
        if st.action in {"navigate", "navigate_link"} and st.expected_url:
            dest_p = find_page_info(exploration, st.expected_url)
            if dest_p is not None:
                btn_pages.append(dest_p)
    for pg in btn_pages:
        for b in pg.buttons:
            if b.text:
                observed_btn_labels.add(b.text.strip().lower())
        for frm in pg.forms:
            if frm.submit_button_label:
                observed_btn_labels.add(frm.submit_button_label.strip().lower())
    for b in exploration.buttons:
        if b.text:
            observed_btn_labels.add(b.text.strip().lower())
    for frm in exploration.forms:
        if frm.submit_button_label:
            observed_btn_labels.add(frm.submit_button_label.strip().lower())

    orig_non_url_text_lower = re.sub(
        r"https?://\S+",
        " ",
        " ".join(
            [
                original_tc.title,
                *original_tc.steps,
                original_tc.expected_result,
                *original_tc.referenced_elements,
            ]
        ).lower(),
    )
    orig_refs_lower = " ".join(str(r or "") for r in original_tc.referenced_elements).lower()
    expected_btn_targets = set(orig_c.expected_button_targets)
    orig_has_button_context = orig_c.requires_button_assertion or any(
        kw in orig_non_url_text_lower or kw in " ".join(original_tc.locator_hints).lower()
        for kw in ("button", "btn", "control", "action", "cta", "type='submit'", 'type="submit"')
    )
    if orig_has_button_context:
        # When explicit button targets are already parsed from prose/selectors, only augment from
        # explicit referenced_elements (avoid matching unrelated words or URL paths like /login).
        # When none were parsed explicitly, match observed labels against URL-stripped prose.
        search_scope = orig_refs_lower if expected_btn_targets else orig_non_url_text_lower
        for lbl in observed_btn_labels:
            if lbl and _button_target_in_text(lbl, search_scope):
                expected_btn_targets.add(lbl)

    if expected_btn_targets:
        orig_exec_btn_targets = set(
            _extract_button_targets_from_test(
                "",
                original_tc.steps,
                original_tc.expected_result,
                original_tc.locator_hints,
            )
        )
        cand_all_btn_targets = set(cand_c.expected_button_targets)
        cand_exec_btn_targets = set(
            _extract_button_targets_from_test(
                "",
                candidate_tc.steps,
                candidate_tc.expected_result,
                candidate_tc.locator_hints,
            )
        )
        cand_sel_btn_labels = set(_extract_button_selector_labels(candidate_tc.locator_hints))

        for btn_tgt in expected_btn_targets:
            # 1. If the candidate supplies explicit labeled button selectors (e.g. button:has-text('Cancel')),
            #    none of the original button targets may be replaced with an unrelated selector label.
            if cand_sel_btn_labels and not any(
                btn_tgt == sl or _button_target_in_text(btn_tgt, sl) for sl in cand_sel_btn_labels
            ):
                return (
                    False,
                    f"Regenerated test selector substituted or dropped original button target '{btn_tgt}'.",
                )

            # 2. Candidate's own button-targeted assertions/controls must identify this original target
            #    (never accept an unrelated prose mention like 'Cancel button on Login form').
            if btn_tgt in orig_exec_btn_targets:
                matched_btn = any(
                    btn_tgt == ct or _button_target_in_text(btn_tgt, ct)
                    for ct in (cand_exec_btn_targets | cand_sel_btn_labels)
                )
            elif btn_tgt in orig_c.expected_button_targets:
                matched_btn = any(
                    btn_tgt == ct or _button_target_in_text(btn_tgt, ct)
                    for ct in (cand_all_btn_targets | cand_sel_btn_labels)
                )
            else:
                # Target inferred only from observed exploration label + button context.
                matched_btn = (
                    any(btn_tgt == ct or _button_target_in_text(btn_tgt, ct) for ct in (cand_all_btn_targets | cand_sel_btn_labels))
                    or (
                        not cand_sel_btn_labels
                        and (not cand_all_btn_targets)
                        and _button_target_in_text(btn_tgt, cand_exec_and_refs_lower)
                    )
                )
            if not matched_btn:
                return (
                    False,
                    f"Regenerated test substituted or dropped original button target '{btn_tgt}'.",
                )

    # Check compiled action sequence & attribute assertion flags.
    orig_compiled = compiled_steps_for_nav
    cand_compiled = compile_test_case_steps(
        candidate_tc,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
        resolved_page_url=candidate_tc.page_url,
    )

    cand_actions = [s.action for s in cand_compiled if s.action not in {"navigate"}]
    if orig_c.requires_link_navigation and "navigate_link" not in cand_actions:
        return (
            False,
            "Regenerated test replaced link-click navigation with direct URL navigation or dropped link click.",
        )

    if orig_c.requires_button_assertion:
        cand_has_btn_step = any(
            s.action == "assert_button_visible"
            or (s.action == "blocked_ambiguous" and _BUTTON_RE.search((s.instruction or "").lower()))
            for s in cand_compiled
        )
        if not cand_has_btn_step:
            return False, "Regenerated test dropped original button action/visibility check."

    original_action_sequence = _canonical_compiled_action_sequence(orig_compiled)
    candidate_action_sequence = _canonical_compiled_action_sequence(
        cand_compiled,
        include_blocked=True,
    )
    original_has_blocked_action = any(
        step.action in {"blocked_ambiguous", "blocked_safety"}
        for step in orig_compiled
    )
    candidate_has_meaningful_action = any(
        action[0] not in {"blocked_ambiguous", "blocked_safety"}
        for action in candidate_action_sequence
    )
    if candidate_action_sequence != original_action_sequence and (
        original_action_sequence or candidate_has_meaningful_action
    ):
        preserved_candidate_indices = _ordered_action_subsequence_indices(
            original_action_sequence,
            candidate_action_sequence,
        )
        if not original_has_blocked_action or preserved_candidate_indices is None:
            return (
                False,
                "Regenerated test changed the original action sequence, duplicate action count, or action target semantics outside the original intent.",
            )

        original_required_assertions = extract_required_assertions(
            original_tc,
            exploration,
            compiled_steps=orig_compiled,
            inspected_urls=inspected_urls,
            initial_page_url=original_tc.page_url,
        )
        if (orig_c.requires_button_assertion or orig_c.expected_button_targets) and not any(
            required.kind == "button"
            for required in original_required_assertions
        ):
            original_required_assertions.append(
                RequiredAssertion(
                    kind="button",
                    description="Original button/action visibility intent",
                    target_terms=orig_c.expected_button_targets,
                )
            )
        missing_required_assertions = _missing_required_assertions(
            original_action_sequence,
            original_required_assertions,
            requires_link_navigation=orig_c.requires_link_navigation,
        )
        missing_requirement_positions = {
            id(required): _required_assertion_original_position(
                required,
                orig_compiled,
                original_action_sequence,
            )
            for required in missing_required_assertions
        }
        preserved_candidate_index_set = set(preserved_candidate_indices)

        extra_action_counts: dict[tuple[Any, ...], int] = {}
        previous_missing_source_position = -1
        for candidate_index, extra_action in enumerate(candidate_action_sequence):
            if candidate_index in preserved_candidate_index_set:
                continue
            extra_action_counts[extra_action] = extra_action_counts.get(extra_action, 0) + 1
            if extra_action_counts[extra_action] > 1:
                return (
                    False,
                    "Regenerated test duplicated an action outside the original intent.",
                )
            matched_requirement = _canonical_action_matches_required_assertions(
                extra_action,
                missing_required_assertions,
            )
            if matched_requirement is None:
                return (
                    False,
                    "Regenerated test added an action or assertion outside the original intent.",
                )
            required_slot, required_source_position = missing_requirement_positions[
                id(matched_requirement)
            ]
            candidate_slot = sum(
                preserved_index < candidate_index
                for preserved_index in preserved_candidate_indices
            )
            if (
                candidate_slot != required_slot
                or required_source_position < previous_missing_source_position
            ):
                return (
                    False,
                    "Regenerated test moved a repaired action outside its original sequence position.",
                )
            missing_required_assertions.remove(matched_requirement)
            previous_missing_source_position = required_source_position

    if any(s.check_type for s in orig_compiled) and not any(s.check_type for s in cand_compiled):
        return False, "Regenerated test dropped input type attribute verification."
    if any(s.check_required for s in orig_compiled) and not any(s.check_required for s in cand_compiled):
        return False, "Regenerated test dropped input required verification."
    if any(s.check_not_required for s in orig_compiled) and not any(s.check_not_required for s in cand_compiled):
        return False, "Regenerated test dropped input not-required verification."

    # Preserve all non-boilerplate original referenced target controls.
    if orig_c.referenced_elements:
        cand_ref_haystack = " ".join(
            [
                *[str(r or "") for r in candidate_tc.referenced_elements],
                cand_exec_prose,
            ]
        )
        cand_ref_lower = cand_ref_haystack.lower()
        cand_ref_tokens = extract_meaningful_tokens(cand_ref_haystack)
        for ref in orig_c.referenced_elements:
            ref_low = ref.lower()
            ref_toks = extract_meaningful_tokens(ref)
            if ref_low not in cand_ref_lower and not ref_toks.issubset(cand_ref_tokens):
                return False, f"Regenerated test dropped original referenced element '{ref}'."

    # Compare structured required assertions.
    orig_req = extract_required_assertions(
        original_tc,
        exploration,
        compiled_steps=orig_compiled,
        inspected_urls=inspected_urls,
        initial_page_url=original_tc.page_url,
    )
    cand_req = extract_required_assertions(
        candidate_tc,
        exploration,
        compiled_steps=cand_compiled,
        inspected_urls=inspected_urls,
        initial_page_url=candidate_tc.page_url,
    )
    for req in orig_req:
        if req.kind == "unsupported":
            continue
        matched = any(
            cr.kind == req.kind
            and (not req.target_terms or set(t.lower() for t in req.target_terms).issubset({t.lower() for t in cr.target_terms}))
            and (req.ordinal is None or cr.ordinal == req.ordinal)
            and (req.expected_url is None or normalized_url_key(cr.expected_url or "") == normalized_url_key(req.expected_url))
            for cr in cand_req
        )
        if not matched:
            return False, f"Regenerated test omitted original expected assertion: {req.description}"

    # Verify core objective keywords from original title/description remain reflected.
    if orig_c.objective_tokens:
        cand_hay = extract_meaningful_tokens(
            f"{candidate_tc.title} {candidate_tc.description} {' '.join(candidate_tc.steps)} {candidate_tc.expected_result}"
        )
        overlap = set(orig_c.objective_tokens) & cand_hay
        min_required = 1 if len(orig_c.objective_tokens) <= 2 else max(2, len(orig_c.objective_tokens) // 2)
        if len(overlap) < min_required:
            return False, "Regenerated test drifted from original test title/objective."

    return True, None


def repair_test_case_from_explicit_dom(
    test_case: TestCase,
    exploration: WebsiteExploration,
    *,
    inspected_urls: dict[str, str],
    exact_lower: set[str],
    evidence_tokens: set[str],
) -> tuple[TestCase, bool, str | None]:
    """Deterministically repair stale selectors using explicit_dom without weakening test intent.

    Returns (resulting_test_case, repaired_to_executable, note_reason).
    """
    if not test_case.page_url or normalized_url_key(test_case.page_url) not in inspected_urls:
        return test_case, False, "Target page_url is not among inspected pages."

    constraints = extract_semantic_constraints(test_case)
    # Never auto-rewrite tests whose original prose explicitly required a specific h1..h6 tag.
    candidate_locators: list[str] = []
    changed = False

    def _quote_arg(val: str) -> str:
        safe = val.replace("'", "\\'")
        return f"'{safe}'"

    for raw_hint in test_case.locator_hints:
        cleaned = sanitize_locator_hint(raw_hint)
        if not cleaned:
            continue
        if cleaned != raw_hint.strip():
            changed = True

        # Check heading selectors
        req_tag = extract_heading_selector_tag(cleaned)
        is_role_h, role_name, _, _ = parse_role_heading_selector(cleaned)
        if req_tag or is_role_h:
            has_text_m = _HAS_TEXT_RE.search(cleaned)
            target_txt = role_name or (" ".join(has_text_m.group(1).split()).strip() if has_text_m else None)
            # Determine target page (consider navigation destination if this test clicks a link)
            compiled_tmp = compile_test_case_steps(
                test_case,
                exploration,
                inspected_urls=inspected_urls,
                exact_lower=exact_lower,
                evidence_tokens=evidence_tokens,
                resolved_page_url=test_case.page_url,
            )
            dest_url = test_case.page_url
            for st in compiled_tmp:
                if st.action in {"navigate", "navigate_link"} and st.expected_url:
                    dest_url = st.expected_url
            dest_page = find_page_info(exploration, dest_url)
            page_h_items = list(dest_page.heading_items) if dest_page else []

            if target_txt and not constraints.explicit_heading_tags:
                t_low = target_txt.lower()
                matches = [
                    h
                    for h in page_h_items
                    if (h.accessible_name or h.text).strip().lower() == t_low or h.text.strip().lower() == t_low
                ]
                if len(matches) == 1:
                    h_match = matches[0]
                    if h_match.tag_evidence == "explicit_dom" and h_match.tag:
                        repaired_sel = f"{h_match.tag}:has-text({_quote_arg(h_match.text)})"
                        if repaired_sel != cleaned:
                            changed = True
                        candidate_locators.append(repaired_sel)
                        continue
                    if h_match.accessible_name_evidence == "explicit_dom" and h_match.accessible_name:
                        repaired_sel = f"role=heading[name={_quote_arg(h_match.accessible_name)}]"
                        if repaired_sel != cleaned:
                            changed = True
                        candidate_locators.append(repaired_sel)
                        continue
            candidate_locators.append(cleaned)
            continue

        # Check submit input selector when DOM actually uses explicit_dom <button type='submit'>
        if cleaned.lower().startswith("input[type='submit']") or cleaned.lower().startswith('input[type="submit"]'):
            dest_page = find_page_info(exploration, test_case.page_url)
            explicit_submit_btns = [
                b
                for b in (dest_page.buttons if dest_page else [])
                if b.tag == "button"
                and b.tag_evidence == "explicit_dom"
                and b.button_type == "submit"
                and b.button_type_evidence == "explicit_dom"
            ]
            if len(explicit_submit_btns) == 1 and "input" not in test_case.expected_result.lower():
                repaired_btn = "button[type='submit']"
                changed = True
                candidate_locators.append(repaired_btn)
                continue

        preferred_hint = prefer_relative_href_selector(
            cleaned,
            base_url=test_case.page_url,
            inspected_urls=inspected_urls,
            exploration=exploration,
        )
        if preferred_hint != cleaned:
            changed = True
        candidate_locators.append(preferred_hint)

    if not candidate_locators and not constraints.explicit_heading_tags:
        joined_heading_prose = " ".join(
            [test_case.title, *test_case.steps, test_case.expected_result, *test_case.referenced_elements]
        ).lower()
        if "heading" in joined_heading_prose or "title" in joined_heading_prose:
            target_page = find_page_info(exploration, test_case.page_url)
            if target_page and target_page.heading_items:
                matched_headings = [
                    h
                    for h in target_page.heading_items
                    if (h.accessible_name and h.accessible_name.lower() in joined_heading_prose)
                    or (h.text and h.text.lower() in joined_heading_prose)
                ]
                # Deduplicate identical text/name pairs before checking ambiguity
                if len(matched_headings) == 1:
                    h_only = matched_headings[0]
                    if h_only.tag_evidence == "explicit_dom" and h_only.tag:
                        candidate_locators.append(f"{h_only.tag}:has-text({_quote_arg(h_only.text)})")
                        changed = True
                    elif h_only.accessible_name_evidence == "explicit_dom" and h_only.accessible_name:
                        candidate_locators.append(f"role=heading[name={_quote_arg(h_only.accessible_name)}]")
                        changed = True

    repaired_candidate = test_case.model_copy(
        update={
            "locator_hints": list(dict.fromkeys(candidate_locators)),
            "execution_readiness": "deterministic_executable",
            "manual_review_required": False,
            "manual_review_reason": None,
            "verification_status": "proposed",
        }
    )

    intent_ok, intent_err = validate_regenerated_intent_preserved(
        test_case,
        repaired_candidate,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
    )
    if not intent_ok:
        preserved = test_case.model_copy(
            update={
                "execution_readiness": "manual_review_required",
                "manual_review_required": True,
                "manual_review_reason": intent_err or "Original test intent could not be preserved automatically.",
            }
        )
        return preserved, False, intent_err

    page_exact, page_tokens = build_page_evidence_index(exploration, repaired_candidate.page_url)
    # Use page-scoped grounding for non-navigation elements plus inspected_urls.
    grounded_locators = extract_grounded_selectors(
        repaired_candidate.locator_hints,
        exact_lower=page_exact | set(inspected_urls.keys()) | exact_lower,
        evidence_tokens=page_tokens | evidence_tokens,
    )
    if len(grounded_locators) != len(repaired_candidate.locator_hints):
        reason = "One or more locators lacked explicit exploration evidence on target page."
        return (
            test_case.model_copy(
                update={
                    "execution_readiness": "manual_review_required",
                    "manual_review_required": True,
                    "manual_review_reason": reason,
                }
            ),
            False,
            reason,
        )

    is_ready, readiness_reasons = assess_deterministic_readiness(
        repaired_candidate,
        exploration,
        inspected_urls=inspected_urls,
        exact_lower=exact_lower,
        evidence_tokens=evidence_tokens,
        resolved_page_url=repaired_candidate.page_url,
    )
    if is_ready:
        return repaired_candidate, True, ("Repaired selector using explicit_dom evidence." if changed else "Verified deterministic readiness.")

    reason = " ".join(readiness_reasons)[:500] or "Insufficient explicit_dom evidence for deterministic execution."
    return (
        test_case.model_copy(
            update={
                "execution_readiness": "manual_review_required",
                "manual_review_required": True,
                "manual_review_reason": reason,
            }
        ),
        False,
        reason,
    )
