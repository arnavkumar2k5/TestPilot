"""Best-effort read-only Playwright DOM inspector for independent explicit_dom evidence.

Security model:
- Inspects ONLY pre-approved public, same-origin URLs from `exploration.url` and
  `exploration.pages[*].url` (never `discovered_routes`, never clicks/interacts).
- Uses strict network restrictions: Chromium host-resolver pinning + context-level
  request interception (`context.route`), allowing only GET/HEAD on exact approved
  document URLs and same-origin static assets (`script`, `stylesheet`, `image`, `font`),
  while blocking `fetch`, `xhr`, `websocket`, `eventsource`, `beacon`, `ping`,
  subframes, and cross-origin requests regardless of HTTP method.
- Fails closed on disallowed/unpinned `response.server_addr()`, redirects, popups,
  and downloads.
- Never guarantees zero server-side side effects on arbitrary websites (GET endpoints
  can have side effects); failures preserve the underlying TinyFish exploration cleanly.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import sys
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from app.config import Settings, get_settings
from app.runtime import event_loop_supports_subprocesses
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
from app.schemas.test import (
    _is_disallowed_ip,
    _parse_ip_literal,
    _resolve_hostname_addresses,
    validate_public_http_url,
    verify_public_dns_resolution,
)
from app.services.step_grounding import normalized_url_key, same_origin

logger = logging.getLogger(__name__)

MAX_DOM_HEADINGS_PER_PAGE = 50
MAX_DOM_LINKS_PER_PAGE = 100
MAX_DOM_BUTTONS_PER_PAGE = 50
MAX_DOM_FORMS_PER_PAGE = 20
MAX_DOM_FIELDS_PER_FORM = 30
MAX_DOM_INPUTS_PER_PAGE = 50
MAX_DOM_CHECKBOXES_PER_PAGE = 50
MAX_DOM_BLOCKED_RESOURCES = 20
MAX_DOM_REDIRECT_HOPS = 3

_ALWAYS_BLOCKED_RESOURCE_TYPES = frozenset(
    {
        "fetch",
        "xhr",
        "websocket",
        "eventsource",
        "beacon",
        "ping",
        "cspreport",
        "media",
        "manifest",
        "texttrack",
        "other",
    }
)
_ALLOWED_STATIC_RESOURCE_TYPES = frozenset({"script", "stylesheet", "image", "font"})
_ALLOWED_HTTP_METHODS = frozenset({"GET", "HEAD"})

# Strictly read-only DOM extraction function: never accesses .value, cookies, localStorage, or sessionStorage.
_DOM_EXTRACT_JS = """(limits) => {
    const cleanText = (raw, maxLen = 220) => {
        if (!raw) return null;
        const normalized = String(raw).replace(/\\s+/g, " ").trim();
        if (!normalized) return null;
        return normalized.length > maxLen ? normalized.slice(0, maxLen) : normalized;
    };

    const isVisible = (el) => {
        if (!el || typeof window.getComputedStyle !== "function") return true;
        const style = window.getComputedStyle(el);
        if (!style) return true;
        if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
            return false;
        }
        const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
        if (rect && rect.width === 0 && rect.height === 0) {
            return false;
        }
        return true;
    };

    const readExplicitAttr = (el, attrName, lower = false, maxLen = 160) => {
        if (!el || !el.hasAttribute || !el.hasAttribute(attrName)) return null;
        const val = cleanText(el.getAttribute(attrName), maxLen);
        if (val === null) return null;
        return lower ? val.toLowerCase() : val;
    };

    const extractField = (el) => {
        if (!el || !el.tagName) return null;
        const tag = el.tagName.toLowerCase();
        const explicitType = readExplicitAttr(el, "type", true, 60);
        if (tag === "input" && ["hidden", "checkbox", "submit", "button", "reset"].includes(explicitType || "")) {
            return null;
        }
        return {
            tag,
            name: readExplicitAttr(el, "name", false, 120),
            type: explicitType,
            placeholder: readExplicitAttr(el, "placeholder", false, 160),
            required: Boolean(el.hasAttribute("required")),
            disabled: Boolean(el.disabled || el.hasAttribute("disabled")),
            visible: Boolean(isVisible(el)),
        };
    };

    const pageTitle = cleanText(document.title, 220);

    const shadowRootHasHeading = (root) => {
        const allNodes = Array.from(root.querySelectorAll("*"));
        for (const node of allNodes) {
            if (node && node.shadowRoot) {
                if (node.shadowRoot.querySelector("h1, h2, h3, h4, h5, h6, [role='heading']")) {
                    return true;
                }
                if (shadowRootHasHeading(node.shadowRoot)) {
                    return true;
                }
            }
        }
        return false;
    };
    const hasShadowHeadings = shadowRootHasHeading(document);

    // 1. Real HTML headings (h1..h6) and ARIA headings ([role="heading"]) — never <title> or banner divs.
    const headings = [];
    const headingEls = Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, h6, [role='heading']"));
    for (let domIdx = 0; domIdx < headingEls.length && headings.length < limits.headings; domIdx++) {
        const el = headingEls[domIdx];
        const vis = isVisible(el);
        if (!vis) continue;

        const elemTag = el.tagName.toLowerCase();
        const isNativeHeading = /^h[1-6]$/.test(elemTag);
        const roleAttr = readExplicitAttr(el, "role", true, 60);
        const isAriaHeading = roleAttr === "heading";
        const nativeLevel = isNativeHeading ? parseInt(elemTag.slice(1), 10) : null;
        const rawAriaLevel = readExplicitAttr(el, "aria-level", true, 16);
        let parsedAriaLevel = nativeLevel;
        if (rawAriaLevel && /^[1-6]$/.test(rawAriaLevel)) {
            parsedAriaLevel = parseInt(rawAriaLevel, 10);
        }

        const ariaLabel = readExplicitAttr(el, "aria-label", false, 240);
        const labelledbyRaw = readExplicitAttr(el, "aria-labelledby", false, 240);
        let labelledbyAllResolved = true;
        let labelledbyText = null;
        if (labelledbyRaw !== null) {
            const ids = labelledbyRaw.split(/\\s+/).filter(Boolean);
            if (ids.length === 0) {
                labelledbyAllResolved = false;
            } else {
                const parts = [];
                for (const refId of ids) {
                    const targetEl = document.getElementById(refId);
                    if (!targetEl) {
                        labelledbyAllResolved = false;
                        break;
                    }
                    const refText = cleanText(targetEl.textContent, 200);
                    if (!refText) {
                        labelledbyAllResolved = false;
                        break;
                    }
                    parts.push(refText);
                }
                if (labelledbyAllResolved && parts.length > 0) {
                    labelledbyText = cleanText(parts.join(" "), 240);
                }
            }
        }

        const rawText = cleanText(el.innerText || el.textContent, 240);
        const fallbackLabel = ariaLabel || (labelledbyAllResolved ? labelledbyText : null) || rawText;
        if (!fallbackLabel && labelledbyRaw === null) continue;

        headings.push({
            dom_index: domIdx,
            text: fallbackLabel || rawText || "",
            tag: isNativeHeading ? elemTag : null,
            element_tag: elemTag,
            is_aria_heading: isAriaHeading,
            aria_level: parsedAriaLevel,
            aria_label: ariaLabel,
            has_aria_labelledby: labelledbyRaw !== null,
            aria_labelledby_all_resolved: labelledbyAllResolved,
            labelledby_text: labelledbyText,
            visible: true,
        });
    }

    // 2. Ordered checkboxes in exact DOM order.
    const checkboxes = [];
    const cbEls = Array.from(document.querySelectorAll("input[type='checkbox']"));
    for (let idx = 0; idx < cbEls.length && checkboxes.length < limits.checkboxes; idx++) {
        const el = cbEls[idx];
        let labelText = null;
        const idAttr = readExplicitAttr(el, "id", false, 100);
        const nameAttr = readExplicitAttr(el, "name", false, 100);
        if (idAttr) {
            const lbl = document.querySelector(`label[for="${CSS.escape(idAttr)}"]`);
            if (lbl) labelText = cleanText(lbl.innerText || lbl.textContent, 160);
        }
        if (!labelText) {
            const parentLabel = el.closest("label");
            if (parentLabel) labelText = cleanText(parentLabel.innerText || parentLabel.textContent, 160);
        }
        if (!labelText) {
            const nextSib = el.nextSibling;
            if (nextSib && nextSib.nodeType === Node.TEXT_NODE) {
                labelText = cleanText(nextSib.textContent, 120);
            }
        }
        if (!labelText) {
            labelText = cleanText(el.getAttribute("aria-label"), 160);
        }
        let selector = null;
        if (idAttr) selector = `#${CSS.escape(idAttr)}`;
        else if (nameAttr) selector = `input[name='${nameAttr.replace(/'/g, "\\\\'")}']`;
        checkboxes.push({
            tag: el.tagName.toLowerCase(),
            order: idx + 1,
            label: labelText,
            selector,
            checked: Boolean(el.checked),
        });
    }

    // 3. Forms and nested fields (structural metadata and HTML attributes only).
    const ownedFields = new Set();
    const forms = [];
    for (const formEl of Array.from(document.querySelectorAll("form"))) {
        if (forms.length >= limits.forms) break;
        const formId = readExplicitAttr(formEl, "id", false, 120);
        const formName = readExplicitAttr(formEl, "name", false, 120) || readExplicitAttr(formEl, "aria-label", false, 120) || formId;
        const formFields = [];
        const candidates = Array.from(formEl.elements || formEl.querySelectorAll("input, textarea, select"));
        for (const ctrl of candidates) {
            if (!ctrl || !ctrl.tagName) continue;
            const tagName = ctrl.tagName.toLowerCase();
            if (!["input", "textarea", "select"].includes(tagName)) continue;
            ownedFields.add(ctrl);
            if (formFields.length >= limits.fieldsPerForm) continue;
            const extracted = extractField(ctrl);
            if (extracted) formFields.push(extracted);
        }

        let submitTag = null;
        let submitType = null;
        let submitLabel = null;
        const submitCtrl = formEl.querySelector("button[type='submit'], input[type='submit'], button:not([type])");
        if (submitCtrl) {
            submitTag = submitCtrl.tagName.toLowerCase();
            submitType = readExplicitAttr(submitCtrl, "type", true, 40);
            if (submitTag === "input") {
                submitLabel = readExplicitAttr(submitCtrl, "value", false, 120) || readExplicitAttr(submitCtrl, "aria-label", false, 120);
            } else {
                submitLabel = cleanText(submitCtrl.innerText || submitCtrl.textContent || submitCtrl.getAttribute("aria-label"), 120);
            }
        }

        if (formName || formId || submitLabel || formFields.length > 0) {
            forms.push({
                form_name: formName,
                form_id: formId,
                fields: formFields,
                submit_button_label: submitLabel,
                submit_button_tag: submitTag,
                submit_button_type: submitType,
            });
        }
    }

    // 4. Standalone inputs outside <form> tags.
    const standaloneInputs = [];
    for (const el of Array.from(document.querySelectorAll("input, textarea, select"))) {
        if (standaloneInputs.length >= limits.inputs) break;
        if (ownedFields.has(el)) continue;
        const extracted = extractField(el);
        if (extracted) standaloneInputs.push(extracted);
    }

    // 5. Genuine buttons (excluding <a href> links).
    const buttons = [];
    for (const el of Array.from(document.querySelectorAll("button, input[type='button'], input[type='submit'], input[type='reset'], [role='button']"))) {
        if (buttons.length >= limits.buttons) break;
        const tag = el.tagName.toLowerCase();
        if (tag === "a" && el.hasAttribute("href")) continue;
        if (!isVisible(el)) continue;
        const explicitType = readExplicitAttr(el, "type", true, 40);
        let text = null;
        if (tag === "input") {
            text = readExplicitAttr(el, "value", false, 140) || readExplicitAttr(el, "aria-label", false, 140);
        } else {
            text = cleanText(el.innerText || el.textContent || el.getAttribute("aria-label"), 140);
        }
        const ownerForm = el.form || el.closest("form");
        const ownerFormName = ownerForm
            ? (readExplicitAttr(ownerForm, "name", false, 120) || readExplicitAttr(ownerForm, "id", false, 120))
            : null;
        if (!text && !explicitType) continue;
        buttons.push({
            text,
            tag,
            button_type: explicitType,
            element_type: tag === "input" && explicitType ? explicitType : "button",
            form_name: ownerFormName,
        });
    }

    // 6. Visible anchor links (href + text from same <a> element).
    const links = [];
    for (const el of Array.from(document.querySelectorAll("a[href]"))) {
        if (links.length >= limits.links) break;
        const rawHref = readExplicitAttr(el, "href", false, 1024);
        if (!rawHref) continue;
        const lowerHref = rawHref.toLowerCase();
        if (lowerHref.startsWith("javascript:") || lowerHref.startsWith("mailto:") || lowerHref.startsWith("tel:")) {
            continue;
        }
        const text = cleanText(el.innerText || el.textContent || el.getAttribute("aria-label"), 160);
        links.push({
            text,
            href: rawHref,
        });
    }

    return {
        title: pageTitle,
        headings,
        total_heading_elements: headingEls.length,
        has_shadow_headings: hasShadowHeadings,
        checkboxes,
        forms,
        inputs: standaloneInputs,
        buttons,
        links,
    };
}"""


def _origin_tuple(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url.strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def _clean_ip_str(raw_ip: str | None) -> str | None:
    if not raw_ip:
        return None
    cleaned = raw_ip.strip().strip("[]").split("%")[0].strip()
    return cleaned or None


def _truncate_diagnostic(text: str, max_len: int = 300) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    return cleaned[:max_len]


def _host_resolver_args(approved_host: str, pinned_ips: list[str]) -> list[str]:
    if not approved_host or not pinned_ips:
        return ["--host-resolver-rules=MAP * ~NOTFOUND"]
    if _parse_ip_literal(approved_host) is not None:
        return ["--host-resolver-rules=MAP * ~NOTFOUND"]
    primary_ip = pinned_ips[0]
    formatted_ip = f"[{primary_ip}]" if ":" in primary_ip else primary_ip
    return [f"--host-resolver-rules=MAP {approved_host} {formatted_ip}, MAP * ~NOTFOUND"]


async def _resolve_approved_host_ips(root_url: str) -> list[str]:
    """Validate root URL and return verified global public IP strings for DNS pinning."""
    validated_url = validate_public_http_url(root_url)
    parsed = urlsplit(validated_url)
    hostname = (parsed.hostname or "").strip().rstrip(".").lower()
    if not hostname:
        raise ValueError("Approved URL must include a valid hostname.")

    ip_lit = _parse_ip_literal(hostname)
    if ip_lit is not None:
        if _is_disallowed_ip(ip_lit):
            raise ValueError("Approved IP literal is in a disallowed private/reserved range.")
        return [str(ip_lit)]

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    resolved = await _resolve_hostname_addresses(hostname, port)
    verified: list[str] = []
    for raw_ip in resolved:
        cleaned = _clean_ip_str(raw_ip)
        if not cleaned:
            continue
        parsed_ip = _parse_ip_literal(cleaned)
        if parsed_ip is None or _is_disallowed_ip(parsed_ip):
            raise ValueError(
                f"Hostname '{hostname}' resolved to a disallowed internal/non-global IP '{cleaned}'."
            )
        ip_norm = str(parsed_ip)
        if ip_norm not in verified:
            verified.append(ip_norm)

    if not verified:
        raise ValueError(f"Could not resolve any verified global public IP for '{hostname}'.")
    return verified


def _select_approved_pages(
    exploration: WebsiteExploration,
    *,
    max_pages: int,
) -> tuple[list[str], set[str], dict[str, str]]:
    """Select normalized, deduplicated, validated same-origin pages from exploration.url & exploration.pages only."""
    approved_urls: list[str] = []
    seen_keys: set[str] = set()
    skipped_or_blocked: dict[str, str] = {}

    candidates = [exploration.url, *(page.url for page in exploration.pages)]
    for raw_url in candidates:
        cleaned = str(raw_url or "").strip()
        if not cleaned:
            continue
        try:
            validated = validate_public_http_url(cleaned)
        except ValueError as exc:
            key = normalized_url_key(cleaned)
            skipped_or_blocked[key] = f"blocked: {exc}"
            continue
        if not same_origin(validated, exploration.url):
            key = normalized_url_key(validated)
            skipped_or_blocked[key] = "blocked: Page URL is outside the approved origin."
            continue
        key = normalized_url_key(validated)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if len(approved_urls) < max_pages:
            approved_urls.append(validated)
        else:
            skipped_or_blocked[key] = f"skipped: Exceeded max_explored_pages={max_pages}."

    approved_keys = {normalized_url_key(u) for u in approved_urls}
    return approved_urls, approved_keys, skipped_or_blocked


_ARIA_HEADING_LEVEL_RE = re.compile(r"^\[level=([1-6])\]$")


def parse_heading_aria_snapshot(raw_snapshot: object) -> tuple[str | None, int | None]:
    """Deterministically parse a single-element Playwright Locator.aria_snapshot() string for role=heading.

    Handles single-quoted YAML scalars ('...' with '' escapes), double-quoted Playwright names
    ("..." with \\", \\\\, \\n, \\r, \\t), colons, Unicode, optional [level=1..6], and indented children.
    Fails closed returning (None, None) on any unexpected or unsupported format.
    """
    if not isinstance(raw_snapshot, str):
        return None, None
    lines = [line for line in raw_snapshot.splitlines() if line.strip()]
    if not lines:
        return None, None

    first_line = lines[0].rstrip()
    if not first_line.startswith("- "):
        return None, None
    # Reject multi-root snapshots: every child line must be indented under the first heading item.
    for extra in lines[1:]:
        if not extra.startswith("  "):
            return None, None

    rest = first_line[2:].strip()
    if not rest:
        return None, None

    node_spec: str | None = None
    if rest.startswith("'"):
        buf: list[str] = []
        i = 1
        closed = False
        while i < len(rest):
            ch = rest[i]
            if ch == "'":
                if i + 1 < len(rest) and rest[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                closed = True
                i += 1
                break
            buf.append(ch)
            i += 1
        if not closed:
            return None, None
        trailing = rest[i:].strip()
        if trailing and not trailing.startswith(":"):
            return None, None
        node_spec = "".join(buf).strip()
    else:
        in_quotes = False
        escaped = False
        split_at: int | None = None
        for idx, ch in enumerate(rest):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_quotes:
                escaped = True
                continue
            if ch == '"':
                in_quotes = not in_quotes
                continue
            if ch == ":" and not in_quotes:
                if idx + 1 == len(rest) or rest[idx + 1].isspace():
                    split_at = idx
                    break
        if in_quotes or escaped:
            return None, None
        node_spec = (rest[:split_at] if split_at is not None else rest).strip()

    if not node_spec or not node_spec.startswith('heading "'):
        return None, None

    pos = len('heading "')
    name_chars: list[str] = []
    name_closed = False
    while pos < len(node_spec):
        ch = node_spec[pos]
        if ch == "\\":
            if pos + 1 >= len(node_spec):
                return None, None
            nxt = node_spec[pos + 1]
            escape_map = {'"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t"}
            name_chars.append(escape_map.get(nxt, nxt))
            pos += 2
            continue
        if ch == '"':
            name_closed = True
            pos += 1
            break
        name_chars.append(ch)
        pos += 1

    if not name_closed:
        return None, None

    accessible_name = " ".join("".join(name_chars).split()).strip()
    if not accessible_name:
        return None, None

    after_name = node_spec[pos:].strip()
    level: int | None = None
    if after_name:
        lvl_match = _ARIA_HEADING_LEVEL_RE.match(after_name)
        if not lvl_match:
            return None, None
        level = int(lvl_match.group(1))

    return accessible_name, level


async def _populate_heading_accessible_names(
    active_page: Any,
    raw_dom: dict[str, Any],
    *,
    page_timeout_ms: int = 2000,
) -> None:
    """Verify each heading's accessible name individually via Locator.aria_snapshot().

    Never assumes innerText == accessible_name, and fails closed when aria-labelledby
    references any missing/unresolved element ID or when Shadow DOM / heading counts
    prevent guaranteed index alignment between DOM extraction and Playwright locators.
    """
    raw_headings = raw_dom.get("headings")
    if not isinstance(raw_headings, list):
        return

    for raw_h in raw_headings[:MAX_DOM_HEADINGS_PER_PAGE]:
        if isinstance(raw_h, dict):
            raw_h["accessible_name"] = None
            raw_h["accessible_name_evidence"] = "unknown"
            raw_h["accessible_name_source"] = "unknown"

    if raw_dom.get("has_shadow_headings"):
        logger.warning(
            "Fail-closed ARIA heading verification: detected open Shadow DOM headings that can misalign locator indices."
        )
        return

    locator_fn = getattr(active_page, "locator", None)
    if not callable(locator_fn):
        return

    heading_loc = locator_fn("h1, h2, h3, h4, h5, h6, [role='heading']")
    expected_total = raw_dom.get("total_heading_elements")
    count_fn = getattr(heading_loc, "count", None)
    if callable(count_fn) and isinstance(expected_total, int) and not isinstance(expected_total, bool):
        try:
            cnt_res = count_fn()
            actual_total = await cnt_res if inspect.isawaitable(cnt_res) else cnt_res
            if isinstance(actual_total, int) and actual_total != expected_total:
                logger.warning(
                    "Fail-closed ARIA heading verification: locator count (%d) != DOM count (%d).",
                    actual_total,
                    expected_total,
                )
                return
        except Exception:
            return

    snap_timeout = min(page_timeout_ms, 2000)
    for raw_h in raw_headings[:MAX_DOM_HEADINGS_PER_PAGE]:
        if not isinstance(raw_h, dict):
            continue
        if raw_h.get("has_aria_labelledby") and not raw_h.get("aria_labelledby_all_resolved"):
            continue
        dom_idx = raw_h.get("dom_index")
        if not isinstance(dom_idx, int) or isinstance(dom_idx, bool) or dom_idx < 0:
            continue
        try:
            elem_loc = heading_loc.nth(dom_idx)
            snap_fn = getattr(elem_loc, "aria_snapshot", None)
            if not callable(snap_fn):
                continue
            snap_res = snap_fn(timeout=snap_timeout)
            snap_text = await snap_res if inspect.isawaitable(snap_res) else snap_res
            parsed_name, parsed_level = parse_heading_aria_snapshot(snap_text)
            if parsed_name:
                raw_h["accessible_name"] = parsed_name
                raw_h["accessible_name_evidence"] = "explicit_dom"
                if raw_h.get("has_aria_labelledby"):
                    raw_h["accessible_name_source"] = "aria_labelledby"
                elif raw_h.get("aria_label"):
                    raw_h["accessible_name_source"] = "aria_label"
                else:
                    raw_h["accessible_name_source"] = "aria_snapshot"
                if raw_h.get("aria_level") is None and parsed_level is not None:
                    raw_h["aria_level"] = parsed_level
        except Exception:
            continue


def _convert_dom_payload_to_page(
    *,
    page_url: str,
    raw_dom: dict[str, Any],
    root_url: str,
    blocked_count: int,
    blocked_resources: list[str],
    verified_ip: str | None,
    existing_page: PageInfo | None,
) -> PageInfo:
    """Build a PageInfo populated exclusively with explicit_dom browser observations."""
    heading_items: list[HeadingInfo] = []
    for raw_h in (raw_dom.get("headings") or [])[:MAX_DOM_HEADINGS_PER_PAGE]:
        if not isinstance(raw_h, dict):
            continue
        raw_text = " ".join(str(raw_h.get("text") or "").split()).strip()
        acc_name = " ".join(str(raw_h.get("accessible_name") or "").split()).strip() or None
        acc_ev = str(raw_h.get("accessible_name_evidence") or "unknown").strip().lower()
        acc_src = str(raw_h.get("accessible_name_source") or "unknown").strip().lower()
        elem_tag = str(raw_h.get("element_tag") or raw_h.get("tag") or "").strip().lower() or None
        native_tag = str(raw_h.get("tag") or "").strip().lower()
        tag_val = native_tag if native_tag in {"h1", "h2", "h3", "h4", "h5", "h6"} else None
        is_aria = bool(raw_h.get("is_aria_heading", False))
        raw_lvl = raw_h.get("aria_level")
        aria_lvl = raw_lvl if isinstance(raw_lvl, int) and not isinstance(raw_lvl, bool) and 1 <= raw_lvl <= 6 else None
        display_text = raw_text or acc_name or ""
        if not display_text:
            continue
        if tag_val is None and not is_aria:
            continue
        heading_items.append(
            HeadingInfo(
                text=display_text,
                tag=tag_val,  # type: ignore[arg-type]
                element_tag=elem_tag,
                is_aria_heading=is_aria,
                aria_level=aria_lvl,
                accessible_name=acc_name if acc_ev == "explicit_dom" else None,
                accessible_name_evidence="explicit_dom" if (acc_name and acc_ev == "explicit_dom") else "unknown",
                accessible_name_source=(
                    acc_src
                    if (acc_name and acc_ev == "explicit_dom" and acc_src in {"aria_labelledby", "aria_label", "dom_text", "aria_snapshot"})
                    else "unknown"
                ),  # type: ignore[arg-type]
                page_url=page_url,
                tag_evidence="explicit_dom" if tag_val is not None else "unknown",
            )
        )

    checkbox_items: list[CheckboxInfo] = []
    for raw_cb in (raw_dom.get("checkboxes") or [])[:MAX_DOM_CHECKBOXES_PER_PAGE]:
        if not isinstance(raw_cb, dict):
            continue
        order_val = raw_cb.get("order")
        if not isinstance(order_val, int) or isinstance(order_val, bool) or order_val < 1:
            continue
        checked_val = raw_cb.get("checked")
        if not isinstance(checked_val, bool):
            continue
        checkbox_items.append(
            CheckboxInfo(
                tag="input",
                tag_evidence="explicit_dom",
                order=order_val,
                order_evidence="explicit_dom",
                label=raw_cb.get("label"),
                selector=raw_cb.get("selector"),
                checked=checked_val,
                checked_evidence="explicit_dom",
                page_url=page_url,
            )
        )

    def _to_field_info(raw_fld: Any) -> FieldInfo | None:
        if not isinstance(raw_fld, dict):
            return None
        tag = str(raw_fld.get("tag") or "").strip().lower() or None
        name = raw_fld.get("name")
        ftype = raw_fld.get("type")
        placeholder = raw_fld.get("placeholder")
        req_val = raw_fld.get("required") if isinstance(raw_fld.get("required"), bool) else None
        dis_val = raw_fld.get("disabled") if isinstance(raw_fld.get("disabled"), bool) else None
        vis_val = raw_fld.get("visible") if isinstance(raw_fld.get("visible"), bool) else None
        return FieldInfo(
            tag=tag,
            tag_evidence="explicit_dom" if tag is not None else "unknown",
            name=name,
            name_evidence="explicit_dom" if name is not None else "unknown",
            type=ftype,
            type_evidence="explicit_dom" if ftype is not None else "unknown",
            placeholder=placeholder,
            placeholder_evidence="explicit_dom" if placeholder is not None else "unknown",
            required=req_val,
            required_evidence="explicit_dom" if req_val is not None else "unknown",
            disabled=dis_val,
            disabled_evidence="explicit_dom" if dis_val is not None else "unknown",
            visible=vis_val,
            visible_evidence="explicit_dom" if vis_val is not None else "unknown",
        )

    forms: list[FormInfo] = []
    for raw_frm in (raw_dom.get("forms") or [])[:MAX_DOM_FORMS_PER_PAGE]:
        if not isinstance(raw_frm, dict):
            continue
        form_fields: list[FieldInfo] = []
        for raw_fld in (raw_frm.get("fields") or [])[:MAX_DOM_FIELDS_PER_FORM]:
            fld = _to_field_info(raw_fld)
            if fld is not None:
                form_fields.append(fld)
        submit_tag = raw_frm.get("submit_button_tag")
        submit_type = raw_frm.get("submit_button_type")
        submit_label = raw_frm.get("submit_button_label")
        has_submit = any(v is not None for v in (submit_tag, submit_type, submit_label))
        forms.append(
            FormInfo(
                form_name=raw_frm.get("form_name"),
                form_id=raw_frm.get("form_id"),
                page_url=page_url,
                fields=form_fields,
                submit_button_label=submit_label,
                submit_button_tag=submit_tag,
                submit_button_type=submit_type,
                submit_evidence="explicit_dom" if has_submit else "unknown",
                submission_performed=False,
            )
        )

    standalone_inputs: list[FieldInfo] = []
    for raw_inp in (raw_dom.get("inputs") or [])[:MAX_DOM_INPUTS_PER_PAGE]:
        fld = _to_field_info(raw_inp)
        if fld is not None:
            standalone_inputs.append(fld)

    buttons: list[ButtonInfo] = []
    seen_buttons: set[tuple[str, str, str, str]] = set()
    for raw_btn in (raw_dom.get("buttons") or [])[:MAX_DOM_BUTTONS_PER_PAGE]:
        if not isinstance(raw_btn, dict):
            continue
        b_text = raw_btn.get("text")
        b_tag = raw_btn.get("tag")
        b_type = raw_btn.get("button_type")
        b_form = raw_btn.get("form_name")
        if b_text is None and b_tag is None and b_type is None:
            continue
        sig = (
            (b_text or "").lower(),
            (b_tag or "").lower(),
            (b_type or "").lower(),
            (b_form or "").lower(),
        )
        if sig in seen_buttons:
            continue
        seen_buttons.add(sig)
        buttons.append(
            ButtonInfo(
                text=b_text,
                text_evidence="explicit_dom" if b_text is not None else "unknown",
                tag=b_tag,
                tag_evidence="explicit_dom" if b_tag is not None else "unknown",
                button_type=b_type,
                button_type_evidence="explicit_dom" if b_type is not None else "unknown",
                element_type=raw_btn.get("element_type"),
                form_name=b_form,
                location_or_context=urlsplit(page_url).path or "/",
            )
        )

    links: list[LinkInfo] = []
    seen_links: set[tuple[str, str]] = set()
    for raw_lnk in (raw_dom.get("links") or [])[:MAX_DOM_LINKS_PER_PAGE]:
        if not isinstance(raw_lnk, dict):
            continue
        href = str(raw_lnk.get("href") or "").strip()
        if not href:
            continue
        if href.startswith("#"):
            resolved_href = urljoin(page_url, href)
            link_type = "internal"
        else:
            resolved_href = urljoin(page_url, href)
            parsed_href = urlsplit(resolved_href)
            if parsed_href.scheme.lower() not in {"http", "https"}:
                link_type = "other"
            elif same_origin(resolved_href, root_url):
                link_type = "internal"
            else:
                link_type = "external"
        text = raw_lnk.get("text")
        sig = ((text or "").lower(), resolved_href)
        if sig in seen_links:
            continue
        seen_links.add(sig)
        links.append(
            LinkInfo(
                text=text,
                text_evidence="explicit_dom" if text is not None else "unknown",
                url=resolved_href,
                href_evidence="explicit_dom",
                link_type=link_type,  # type: ignore[arg-type]
                page_url=page_url,
            )
        )

    page_status = "partial" if blocked_count > 0 else "completed"
    return PageInfo(
        url=page_url,
        title=raw_dom.get("title") or (existing_page.title if existing_page else None),
        headings=[h.text for h in heading_items],
        heading_items=heading_items,
        description=existing_page.description if existing_page else None,
        visible_text_summary=existing_page.visible_text_summary if existing_page else None,
        links=links,
        buttons=buttons,
        forms=forms,
        inputs=standalone_inputs,
        interactive_elements=(list(existing_page.interactive_elements) if existing_page else []),
        checkbox_items=checkbox_items,
        page_sections=(list(existing_page.page_sections) if existing_page else []),
        dom_inspection_status=page_status,  # type: ignore[arg-type]
        dom_inspection_error=None,
        dom_blocked_requests_count=blocked_count,
        dom_blocked_resources=blocked_resources[:MAX_DOM_BLOCKED_RESOURCES],
        dom_server_ip=verified_ip,
    )


async def _verify_response_server_ip(
    response: Any,
    *,
    pinned_ips: set[str],
) -> tuple[str | None, str | None]:
    """Fail closed if response.server_addr() does not yield a verified pinned global public IP."""
    server_addr_fn = getattr(response, "server_addr", None)
    if not callable(server_addr_fn):
        return None, "Fail-closed: response.server_addr() unavailable to verify pinned browser IP."

    try:
        addr_info = await server_addr_fn()
    except Exception as exc:
        return None, f"Fail-closed: response.server_addr() failed ({type(exc).__name__})."

    raw_ip = None
    if isinstance(addr_info, dict):
        raw_ip = addr_info.get("ipAddress")
    elif addr_info is not None:
        raw_ip = getattr(addr_info, "ipAddress", None)

    cleaned_ip = _clean_ip_str(str(raw_ip) if raw_ip is not None else None)
    if not cleaned_ip:
        return None, "Fail-closed: browser connection reported no server IP address."

    parsed_ip = _parse_ip_literal(cleaned_ip)
    if parsed_ip is None or _is_disallowed_ip(parsed_ip):
        return None, f"Fail-closed: browser connected to disallowed IP '{cleaned_ip}'."

    normalized_ip = str(parsed_ip)
    if normalized_ip not in pinned_ips:
        return None, (
            f"Fail-closed: browser connected to unpinned IP '{normalized_ip}' "
            f"(expected {sorted(pinned_ips)})."
        )
    return normalized_ip, None


async def _evaluate_outgoing_request(
    req_url: str,
    *,
    rtype: str,
    method: str,
    is_subframe: bool,
    redirect_depth: int,
    exploration_root_url: str,
    target_key: str,
    pinned_ip_set: set[str],
) -> tuple[bool, str | None, str | None]:
    """Validate an outgoing browser request or redirect hop before dispatch.

    Returns (allowed, block_descriptor, doc_policy_violation).
    """
    normalized_rtype = (rtype or "other").lower()
    normalized_method = (method or "GET").upper()

    if is_subframe:
        return False, f"{normalized_rtype}:subframe_blocked", None

    if normalized_rtype in _ALWAYS_BLOCKED_RESOURCE_TYPES:
        return False, f"{normalized_rtype}:blocked_channel", None

    if normalized_rtype != "document" and normalized_rtype not in _ALLOWED_STATIC_RESOURCE_TYPES:
        return False, f"{normalized_rtype}:disallowed_resource_type", None

    if normalized_method not in _ALLOWED_HTTP_METHODS:
        return False, f"{normalized_rtype}:disallowed_method:{normalized_method}", None

    try:
        validated_req_url = validate_public_http_url(req_url)
    except ValueError:
        doc_err = (
            f"Blocked SSRF/unsafe document request '{req_url}'."
            if normalized_rtype == "document"
            else None
        )
        return False, f"{normalized_rtype}:ssrf_blocked", doc_err

    if not same_origin(validated_req_url, exploration_root_url):
        doc_err = (
            f"Blocked cross-origin document request '{req_url}'."
            if normalized_rtype == "document"
            else None
        )
        return False, f"{normalized_rtype}:cross_origin", doc_err

    if normalized_rtype == "document":
        if redirect_depth > MAX_DOM_REDIRECT_HOPS:
            return False, f"{normalized_rtype}:excessive_redirects", "Exceeded maximum HTTP redirect limit."
        if normalized_url_key(validated_req_url) != target_key:
            return (
                False,
                f"{normalized_rtype}:unapproved_navigation",
                f"Blocked unexpected navigation to '{validated_req_url}'.",
            )

    try:
        await verify_public_dns_resolution(validated_req_url)
        req_host = (urlsplit(validated_req_url).hostname or "").strip().rstrip(".").lower()
        if _parse_ip_literal(req_host) is None:
            port = urlsplit(validated_req_url).port or (
                443 if urlsplit(validated_req_url).scheme.lower() == "https" else 80
            )
            req_ips = await _resolve_hostname_addresses(req_host, port)
            cleaned_req_ips = {_clean_ip_str(ip) for ip in req_ips}
            if not cleaned_req_ips or not cleaned_req_ips.issubset(pinned_ip_set):
                doc_err = (
                    f"Blocked document request after DNS IP mismatch for '{req_host}'."
                    if normalized_rtype == "document"
                    else None
                )
                return False, f"{normalized_rtype}:dns_rebinding_blocked", doc_err
    except Exception:
        doc_err = f"DNS validation failed for '{req_url}'." if normalized_rtype == "document" else None
        return False, f"{normalized_rtype}:dns_check_failed", doc_err

    return True, None, None


async def _inspect_pages_in_browser(
    exploration: WebsiteExploration,
    *,
    approved_urls: list[str],
    pinned_ips: list[str],
    active_settings: Settings,
) -> dict[str, PageInfo]:
    """Launch isolated headless Chromium with strict network controls and inspect approved pages."""
    approved_host = (urlsplit(exploration.url).hostname or "").strip().rstrip(".").lower()
    resolver_args = _host_resolver_args(approved_host, pinned_ips)
    pinned_ip_set = set(pinned_ips)
    page_timeout_ms = min(active_settings.playwright_timeout_ms, active_settings.dom_inspection_page_timeout_ms)
    total_budget_seconds = active_settings.dom_inspection_total_timeout_seconds
    started_at = time.monotonic()

    existing_by_key = {normalized_url_key(p.url): p for p in exploration.pages}
    inspected_pages: dict[str, PageInfo] = {}

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=active_settings.playwright_headless,
            args=resolver_args,
        )
        try:
            for idx, target_url in enumerate(approved_urls):
                target_key = normalized_url_key(target_url)
                existing_page = existing_by_key.get(target_key)
                if (time.monotonic() - started_at) >= total_budget_seconds:
                    base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                    base.dom_inspection_status = "skipped"
                    base.dom_inspection_error = (
                        f"Skipped DOM inspection: total inspection budget ({total_budget_seconds:.1f}s) exhausted."
                    )
                    inspected_pages[target_key] = base
                    continue

                context = None
                active_page = None
                cdp_session = None
                blocked_count = 0
                blocked_resources: list[str] = []
                policy_violation: str | None = None
                observed_ip: str | None = None
                redirect_hops = 0

                def _record_blocked(desc: str) -> None:
                    nonlocal blocked_count
                    blocked_count += 1
                    if len(blocked_resources) < MAX_DOM_BLOCKED_RESOURCES and desc not in blocked_resources:
                        blocked_resources.append(desc)

                try:
                    context = await browser.new_context(
                        accept_downloads=False,
                        service_workers="block",
                        ignore_https_errors=False,
                        permissions=[],
                    )

                    async def _close_extra_page(extra_page: Any) -> None:
                        nonlocal policy_violation
                        if extra_page is active_page:
                            return
                        _record_blocked("popup:extra_page_blocked")
                        policy_violation = policy_violation or "Blocked unexpected popup or new tab."
                        close_fn = getattr(extra_page, "close", None)
                        if callable(close_fn):
                            try:
                                await close_fn()
                            except Exception:
                                pass

                    async def _ws_guard(ws_route: Any) -> None:
                        _record_blocked("websocket:blocked_channel")
                        close_fn = getattr(ws_route, "close", None)
                        if callable(close_fn):
                            try:
                                res = close_fn(
                                    code=1008,
                                    reason="WebSocket connections blocked in read-only DOM inspection.",
                                )
                                if inspect.isawaitable(res):
                                    await res
                            except Exception:
                                pass

                    async def _route_guard(route: Any) -> None:
                        nonlocal policy_violation
                        req = route.request
                        rtype = str(getattr(req, "resource_type", "other") or "other").lower()
                        method = str(getattr(req, "method", "GET") or "GET").upper()
                        req_url = str(getattr(req, "url", "") or "")

                        req_frame = getattr(req, "frame", None)
                        is_subframe = bool(
                            active_page is not None
                            and req_frame is not None
                            and getattr(active_page, "main_frame", None) is not None
                            and req_frame is not getattr(active_page, "main_frame", None)
                        )
                        depth = 0
                        cursor = getattr(req, "redirected_from", None)
                        while cursor is not None and depth <= MAX_DOM_REDIRECT_HOPS + 1:
                            depth += 1
                            cursor = getattr(cursor, "redirected_from", None)

                        allowed, block_desc, doc_err = await _evaluate_outgoing_request(
                            req_url,
                            rtype=rtype,
                            method=method,
                            is_subframe=is_subframe,
                            redirect_depth=depth,
                            exploration_root_url=exploration.url,
                            target_key=target_key,
                            pinned_ip_set=pinned_ip_set,
                        )
                        if not allowed:
                            if block_desc:
                                _record_blocked(block_desc)
                            if doc_err:
                                policy_violation = policy_violation or doc_err
                            await route.abort("blockedbyclient")
                            return

                        await route.continue_()

                    # Context-level HTTP and WebSocket guards MUST be registered before new_page() and goto().
                    await context.route("**/*", _route_guard)
                    route_ws_fn = getattr(context, "route_web_socket", None)
                    if callable(route_ws_fn):
                        ws_reg = route_ws_fn("**/*", _ws_guard)
                        if inspect.isawaitable(ws_reg):
                            await ws_reg

                    active_page = await context.new_page()
                    active_page.set_default_timeout(page_timeout_ms)
                    on_ctx = getattr(context, "on", None)
                    if callable(on_ctx):
                        on_ctx("page", lambda p: asyncio.create_task(_close_extra_page(p)))

                    # CDP Fetch interception ensures 3xx redirects are validated BEFORE the redirected request is sent.
                    new_cdp_fn = getattr(context, "new_cdp_session", None)
                    if callable(new_cdp_fn) and inspect.iscoroutinefunction(new_cdp_fn):
                        try:
                            cdp_session = await new_cdp_fn(active_page)
                            frame_tree = await cdp_session.send("Page.getFrameTree")
                            main_frame_id = (
                                ((frame_tree or {}).get("frameTree") or {}).get("frame") or {}
                            ).get("id")
                            await cdp_session.send(
                                "Fetch.enable",
                                {"patterns": [{"urlPattern": "*", "requestStage": "Request"}]},
                            )

                            async def _on_cdp_paused(ev: dict[str, Any]) -> None:
                                nonlocal policy_violation, redirect_hops
                                req_id = ev.get("requestId")
                                if not req_id or cdp_session is None:
                                    return
                                try:
                                    req_data = ev.get("request") or {}
                                    req_url = str(req_data.get("url") or "")
                                    rtype = str(ev.get("resourceType") or "other").lower()
                                    method = str(req_data.get("method") or "GET").upper()
                                    frame_id = ev.get("frameId")
                                    is_subframe = bool(main_frame_id and frame_id and frame_id != main_frame_id)
                                    if ev.get("redirectedRequestId"):
                                        redirect_hops += 1
                                    depth = redirect_hops if ev.get("redirectedRequestId") else 0

                                    allowed, block_desc, doc_err = await _evaluate_outgoing_request(
                                        req_url,
                                        rtype=rtype,
                                        method=method,
                                        is_subframe=is_subframe,
                                        redirect_depth=depth,
                                        exploration_root_url=exploration.url,
                                        target_key=target_key,
                                        pinned_ip_set=pinned_ip_set,
                                    )
                                    if not allowed:
                                        if block_desc:
                                            _record_blocked(block_desc)
                                        if doc_err:
                                            policy_violation = policy_violation or doc_err
                                        await cdp_session.send(
                                            "Fetch.failRequest",
                                            {"requestId": req_id, "errorReason": "BlockedByClient"},
                                        )
                                        return

                                    await cdp_session.send("Fetch.continueRequest", {"requestId": req_id})
                                except Exception as cdp_exc:
                                    policy_violation = policy_violation or (
                                        f"Fail-closed CDP request guard error: {type(cdp_exc).__name__}"
                                    )
                                    try:
                                        await cdp_session.send(
                                            "Fetch.failRequest",
                                            {"requestId": req_id, "errorReason": "BlockedByClient"},
                                        )
                                    except Exception:
                                        pass

                            cdp_session.on(
                                "Fetch.requestPaused",
                                lambda ev: asyncio.create_task(_on_cdp_paused(ev)),
                            )
                        except Exception:
                            cdp_session = None

                    async def _on_download(download: Any) -> None:
                        nonlocal policy_violation
                        _record_blocked("download:blocked")
                        policy_violation = policy_violation or "Blocked file download attempt."
                        cancel_fn = getattr(download, "cancel", None)
                        if callable(cancel_fn):
                            try:
                                await cancel_fn()
                            except Exception:
                                pass

                    async def _on_dialog(dialog: Any) -> None:
                        _record_blocked("dialog:dismissed")
                        dismiss_fn = getattr(dialog, "dismiss", None)
                        if callable(dismiss_fn):
                            try:
                                await dismiss_fn()
                            except Exception:
                                pass

                    async def _on_response(resp: Any) -> None:
                        nonlocal policy_violation, redirect_hops
                        resp_status = getattr(resp, "status", None)
                        resp_req = getattr(resp, "request", None)
                        resp_rtype = str(getattr(resp_req, "resource_type", "") or "").lower()
                        if isinstance(resp_status, int) and 300 <= resp_status < 400:
                            redirect_hops += 1
                            headers = getattr(resp, "headers", None) or {}
                            location = headers.get("location") or headers.get("Location")
                            if location:
                                resolved_loc = urljoin(str(getattr(resp, "url", target_url)), str(location))
                                try:
                                    validated_loc = validate_public_http_url(resolved_loc)
                                    if not same_origin(validated_loc, exploration.url):
                                        policy_violation = (
                                            policy_violation
                                            or f"Blocked cross-origin redirect ({resp_status}) to '{resolved_loc}'."
                                        )
                                    elif resp_rtype == "document" and normalized_url_key(validated_loc) != target_key:
                                        policy_violation = (
                                            policy_violation
                                            or f"Blocked unapproved document redirect ({resp_status}) to '{resolved_loc}'."
                                        )
                                except ValueError:
                                    policy_violation = (
                                        policy_violation
                                        or f"Blocked unsafe SSRF redirect ({resp_status}) to '{resolved_loc}'."
                                    )
                        if resp_rtype == "document":
                            _, ip_err = await _verify_response_server_ip(resp, pinned_ips=pinned_ip_set)
                            if ip_err:
                                policy_violation = policy_violation or ip_err

                    on_page = getattr(active_page, "on", None)
                    if callable(on_page):
                        on_page("download", lambda d: asyncio.create_task(_on_download(d)))
                        on_page("popup", lambda p: asyncio.create_task(_close_extra_page(p)))
                        on_page("dialog", lambda dlg: asyncio.create_task(_on_dialog(dlg)))
                        on_page("response", lambda r: asyncio.create_task(_on_response(r)))

                    response = await active_page.goto(
                        target_url,
                        wait_until="domcontentloaded",
                        timeout=page_timeout_ms,
                    )

                    if policy_violation:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "blocked"
                        base.dom_inspection_error = _truncate_diagnostic(policy_violation)
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        inspected_pages[target_key] = base
                        continue

                    if response is None:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "failed"
                        base.dom_inspection_error = "No HTTP response received during DOM inspection."
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        inspected_pages[target_key] = base
                        continue

                    verified_ip, ip_err = await _verify_response_server_ip(response, pinned_ips=pinned_ip_set)
                    if ip_err:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "blocked"
                        base.dom_inspection_error = _truncate_diagnostic(ip_err)
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        inspected_pages[target_key] = base
                        continue
                    observed_ip = verified_ip

                    http_status = getattr(response, "status", None)
                    if isinstance(http_status, int) and http_status >= 400:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "failed"
                        base.dom_inspection_error = f"DOM inspection received HTTP {http_status}."
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        base.dom_server_ip = observed_ip
                        inspected_pages[target_key] = base
                        continue

                    # Post-load final URL check as secondary defense-in-depth safeguard.
                    final_url = str(getattr(active_page, "url", "") or target_url)
                    try:
                        validated_final = validate_public_http_url(final_url)
                    except ValueError as exc:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "blocked"
                        base.dom_inspection_error = _truncate_diagnostic(f"Final URL failed public validation: {exc}")
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        inspected_pages[target_key] = base
                        continue

                    if not same_origin(validated_final, exploration.url) or normalized_url_key(validated_final) != target_key:
                        base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                        base.dom_inspection_status = "blocked"
                        base.dom_inspection_error = _truncate_diagnostic(
                            f"Final URL '{validated_final}' diverged from approved target '{target_url}'."
                        )
                        base.dom_blocked_requests_count = blocked_count
                        base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                        inspected_pages[target_key] = base
                        continue

                    raw_dom = await active_page.evaluate(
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
                    if not isinstance(raw_dom, dict):
                        raise RuntimeError("DOM extraction returned unexpected non-object payload.")

                    await _populate_heading_accessible_names(
                        active_page,
                        raw_dom,
                        page_timeout_ms=page_timeout_ms,
                    )

                    inspected_pages[target_key] = _convert_dom_payload_to_page(
                        page_url=target_url,
                        raw_dom=raw_dom,
                        root_url=exploration.url,
                        blocked_count=blocked_count,
                        blocked_resources=blocked_resources,
                        verified_ip=observed_ip,
                        existing_page=existing_page,
                    )
                except (PlaywrightError, TimeoutError, ValueError, RuntimeError, OSError) as exc:
                    logger.warning(
                        "DOM inspection failed for approved page index=%d (%s): %s",
                        idx,
                        urlsplit(target_url).path or "/",
                        type(exc).__name__,
                    )
                    base = existing_page.model_copy(deep=True) if existing_page else PageInfo(url=target_url)
                    base.dom_inspection_status = "blocked" if policy_violation else "failed"
                    base.dom_inspection_error = _truncate_diagnostic(
                        policy_violation or f"{type(exc).__name__}: {exc}"
                    )
                    base.dom_blocked_requests_count = blocked_count
                    base.dom_blocked_resources = blocked_resources[:MAX_DOM_BLOCKED_RESOURCES]
                    base.dom_server_ip = observed_ip
                    inspected_pages[target_key] = base
                finally:
                    if cdp_session is not None:
                        try:
                            await cdp_session.detach()
                        except Exception:
                            pass
                    if context is not None:
                        try:
                            await context.close()
                        except Exception:
                            pass
        finally:
            try:
                await browser.close()
            except Exception:
                pass

    return inspected_pages


def _merge_inspected_pages_into_exploration(
    exploration: WebsiteExploration,
    *,
    inspected_pages: dict[str, PageInfo],
    skipped_or_blocked: dict[str, str],
) -> WebsiteExploration:
    """Merge verified explicit_dom pages into exploration without upgrading unverified pages."""
    merged = exploration.model_copy(deep=True)
    updated_pages: list[PageInfo] = []
    seen_page_keys: set[str] = set()

    for page in merged.pages:
        key = normalized_url_key(page.url)
        seen_page_keys.add(key)
        if key in inspected_pages:
            updated_pages.append(inspected_pages[key])
        elif key in skipped_or_blocked:
            msg = skipped_or_blocked[key]
            page.dom_inspection_status = "blocked" if msg.startswith("blocked:") else "skipped"
            page.dom_inspection_error = _truncate_diagnostic(msg)
            updated_pages.append(page)
        else:
            updated_pages.append(page)

    root_key = normalized_url_key(merged.url)
    if root_key in inspected_pages and root_key not in seen_page_keys:
        updated_pages.insert(0, inspected_pages[root_key])

    merged.pages = updated_pages

    # Rebuild top-level links, buttons, and forms from pages so explicit_dom pages override
    # stale provider claims cleanly while uninspected pages retain provider_reported provenance.
    if updated_pages:
        agg_links: list[LinkInfo] = []
        seen_links: set[tuple[str, str, str]] = set()
        for page in updated_pages:
            for lnk in page.links:
                lsig = ((lnk.text or "").lower(), (lnk.url or "").lower(), (lnk.page_url or "").lower())
                if lsig not in seen_links:
                    seen_links.add(lsig)
                    agg_links.append(lnk)
        for lnk in merged.links:
            src_key = normalized_url_key(lnk.page_url or merged.url)
            if src_key in inspected_pages and inspected_pages[src_key].dom_inspection_status in {"completed", "partial"}:
                continue
            lsig = ((lnk.text or "").lower(), (lnk.url or "").lower(), (lnk.page_url or "").lower())
            if lsig not in seen_links:
                seen_links.add(lsig)
                agg_links.append(lnk)
        merged.links = agg_links

        agg_buttons: list[ButtonInfo] = []
        seen_buttons: set[tuple[str, str, str, str]] = set()
        for page in updated_pages:
            for btn in page.buttons:
                bsig = (
                    (btn.text or "").lower(),
                    (btn.tag or "").lower(),
                    (btn.button_type or "").lower(),
                    (btn.location_or_context or "").lower(),
                )
                if bsig not in seen_buttons:
                    seen_buttons.add(bsig)
                    agg_buttons.append(btn)
        merged.buttons = agg_buttons

        agg_forms: list[FormInfo] = []
        seen_forms: set[tuple[str, str]] = set()
        for page in updated_pages:
            for frm in page.forms:
                fsig = ((frm.form_name or frm.form_id or "").lower(), normalized_url_key(frm.page_url or page.url))
                if fsig not in seen_forms:
                    seen_forms.add(fsig)
                    agg_forms.append(frm)
        merged.forms = agg_forms

    return merged


async def inspect_exploration_dom(
    exploration: WebsiteExploration,
    *,
    settings: Settings | None = None,
) -> WebsiteExploration:
    """Enrich an exploration with best-effort read-only Playwright explicit_dom observations."""
    active_settings = settings or get_settings()
    if not active_settings.playwright_dom_inspection_enabled:
        return exploration

    approved_urls, _approved_keys, skipped_or_blocked = _select_approved_pages(
        exploration,
        max_pages=active_settings.max_explored_pages,
    )
    if not approved_urls:
        return _merge_inspected_pages_into_exploration(
            exploration,
            inspected_pages={},
            skipped_or_blocked=skipped_or_blocked,
        )

    try:
        pinned_ips = await _resolve_approved_host_ips(exploration.url)
    except Exception as exc:
        logger.warning(
            "DOM inspection aborted at DNS validation for exploration_id=%s (%s)",
            exploration.exploration_id or "none",
            type(exc).__name__,
        )
        blocked_map = {
            normalized_url_key(u): f"blocked: {exc}" for u in approved_urls
        }
        blocked_map.update(skipped_or_blocked)
        return _merge_inspected_pages_into_exploration(
            exploration,
            inspected_pages={},
            skipped_or_blocked=blocked_map,
        )

    try:
        if event_loop_supports_subprocesses():
            inspected_pages = await _inspect_pages_in_browser(
                exploration,
                approved_urls=approved_urls,
                pinned_ips=pinned_ips,
                active_settings=active_settings,
            )
        else:
            def _run_on_proactor() -> dict[str, PageInfo]:
                coro = _inspect_pages_in_browser(
                    exploration,
                    approved_urls=approved_urls,
                    pinned_ips=pinned_ips,
                    active_settings=active_settings,
                )
                if sys.platform == "win32" and hasattr(asyncio, "ProactorEventLoop"):
                    return asyncio.run(coro, loop_factory=asyncio.ProactorEventLoop)
                return asyncio.run(coro)

            inspected_pages = await asyncio.to_thread(_run_on_proactor)
    except Exception as exc:
        logger.warning(
            "Playwright DOM inspection failed safely without discarding TinyFish exploration: %s",
            type(exc).__name__,
        )
        failed_pages: dict[str, PageInfo] = {}
        existing_by_key = {normalized_url_key(p.url): p for p in exploration.pages}
        for u in approved_urls:
            key = normalized_url_key(u)
            base = existing_by_key[key].model_copy(deep=True) if key in existing_by_key else PageInfo(url=u)
            base.dom_inspection_status = "failed"
            base.dom_inspection_error = _truncate_diagnostic(f"{type(exc).__name__}: {exc}")
            failed_pages[key] = base
        return _merge_inspected_pages_into_exploration(
            exploration,
            inspected_pages=failed_pages,
            skipped_or_blocked=skipped_or_blocked,
        )

    return _merge_inspected_pages_into_exploration(
        exploration,
        inspected_pages=inspected_pages,
        skipped_or_blocked=skipped_or_blocked,
    )
