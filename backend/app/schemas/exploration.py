"""Pydantic schemas for TinyFish website exploration results."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.test import validate_public_http_url

EvidenceProvenance = Literal["explicit_dom", "provider_reported", "inferred", "unknown"]
AccessibleNameSource = Literal["aria_labelledby", "aria_label", "dom_text", "aria_snapshot", "unknown"]
DomInspectionStatus = Literal["not_run", "completed", "partial", "failed", "blocked", "skipped"]
HeadingLevel = Literal["h1", "h2", "h3", "h4", "h5", "h6"]
_VALID_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})


def _normalize_provenance(value: object) -> str:
    if value is None:
        return "unknown"
    cleaned = " ".join(str(value).split()).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "explicit": "explicit_dom",
        "explicit_dom": "explicit_dom",
        "dom": "explicit_dom",
        "observed_dom": "explicit_dom",
        "provider": "provider_reported",
        "provider_reported": "provider_reported",
        "reported": "provider_reported",
        "inferred": "inferred",
        "summarized": "inferred",
        "summary": "inferred",
        "unknown": "unknown",
        "unavailable": "unknown",
        "none": "unknown",
    }
    return aliases.get(cleaned, "unknown")


def _clean_optional_text(value: object) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


def _clean_string_list(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        single = _clean_optional_text(value)
        return [single] if single else []
    items: list[str] = []
    for entry in value:
        if isinstance(entry, dict):
            parts = [f"{k}: {v}" for k, v in entry.items() if v not in (None, "", [])]
            text = ", ".join(parts).strip()
        else:
            text = " ".join(str(entry).split())
        if text and text not in items:
            items.append(text)
    return items


def _clean_optional_bool(value: object) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lower = value.strip().lower()
        if lower == "true":
            return True
        if lower == "false":
            return False
    return None


def _reconcile_attr_pairs(model: BaseModel, pairs: tuple[tuple[str, str], ...]) -> None:
    """Enforce consistent provenance on optional attributes without promoting unverified claims."""
    for attr_name, evidence_name in pairs:
        attr_val = getattr(model, attr_name)
        evidence_val = getattr(model, evidence_name)
        if attr_val is None:
            setattr(model, evidence_name, "unknown")
        elif evidence_name not in model.model_fields_set:
            setattr(model, evidence_name, "provider_reported")
        elif evidence_val == "unknown":
            setattr(model, attr_name, None)


class FieldInfo(BaseModel):
    """Metadata describing a discovered form input without submitting or filling secrets."""

    tag: str | None = Field(default=None, description="Observed HTML element tag (e.g., input, textarea, select).")
    tag_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether tag was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    name: str | None = Field(default=None, description="HTML name attribute if observed.")
    name_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether name attribute was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    type: str | None = Field(default=None, description="Input type (e.g., text, email, search).")
    type_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether type was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    placeholder: str | None = Field(default=None, description="Placeholder text if observed.")
    placeholder_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether placeholder was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    required: bool | None = Field(
        default=None,
        description="Whether the HTML required attribute was observed (None when unknown).",
    )
    required_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether required status was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    disabled: bool | None = Field(
        default=None,
        description="Whether the HTML disabled attribute was observed (None when unknown).",
    )
    disabled_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether disabled status was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )
    visible: bool | None = Field(
        default=None,
        description="Whether visibility was observed in the DOM (None when unknown).",
    )
    visible_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether visibility was explicitly observed in the DOM, returned by provider, inferred, or unknown.",
    )

    @field_validator("tag", "name", "type", "placeholder", mode="before")
    @classmethod
    def _clean_fields(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("tag", "type", mode="before")
    @classmethod
    def _lowercase_tag_type(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        return cleaned.lower() if cleaned else None

    @field_validator("required", "disabled", "visible", mode="before")
    @classmethod
    def _clean_bools(cls, value: object) -> bool | None:
        return _clean_optional_bool(value)

    @field_validator(
        "tag_evidence",
        "name_evidence",
        "type_evidence",
        "placeholder_evidence",
        "required_evidence",
        "disabled_evidence",
        "visible_evidence",
        mode="before",
    )
    @classmethod
    def _clean_provenance(cls, value: object) -> str:
        return _normalize_provenance(value)

    @model_validator(mode="after")
    def _reconcile_provenance(self) -> FieldInfo:
        _reconcile_attr_pairs(
            self,
            (
                ("tag", "tag_evidence"),
                ("name", "name_evidence"),
                ("type", "type_evidence"),
                ("placeholder", "placeholder_evidence"),
                ("required", "required_evidence"),
                ("disabled", "disabled_evidence"),
                ("visible", "visible_evidence"),
            ),
        )
        return self


class FormInfo(BaseModel):
    """Metadata describing a discovered form in read-only exploration mode."""

    form_name: str | None = Field(default=None, description="Form name, heading, or purpose.")
    form_id: str | None = Field(default=None, description="HTML id of the form if observed.")
    page_url: str | None = Field(
        default=None, description="URL of the page where the form was observed."
    )
    fields: list[FieldInfo] = Field(default_factory=list, description="Discovered form fields.")
    submit_button_label: str | None = Field(
        default=None, description="Visible submit button text if present."
    )
    submit_button_tag: str | None = Field(
        default=None, description="HTML tag of the submit control (button vs input) if observed."
    )
    submit_button_type: str | None = Field(
        default=None, description="Button type attribute (submit/button/reset) if observed."
    )
    submit_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of form submit control metadata.",
    )
    submission_performed: bool = Field(
        default=False,
        description="Must remain False during read-only exploration.",
    )

    @field_validator(
        "form_name",
        "form_id",
        "page_url",
        "submit_button_label",
        "submit_button_tag",
        "submit_button_type",
        mode="before",
    )
    @classmethod
    def _clean_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("submit_evidence", mode="before")
    @classmethod
    def _clean_submit_evidence(cls, value: object) -> str:
        return _normalize_provenance(value)

    @field_validator("fields", mode="before")
    @classmethod
    def _default_fields(cls, value: object) -> object:
        return [] if value is None else value

    @field_validator("submission_performed", mode="before")
    @classmethod
    def _ensure_read_only(cls, value: object) -> bool:
        if bool(value):
            raise ValueError("Forms must never be submitted during read-only exploration.")
        return False


class ButtonInfo(BaseModel):
    """Metadata describing a discovered button or trigger element."""

    text: str | None = Field(default=None, description="Visible button text or aria-label.")
    text_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of visible button text.",
    )
    tag: str | None = Field(
        default=None, description="Observed HTML element tag (e.g., button, input, a)."
    )
    tag_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of the observed button HTML tag.",
    )
    button_type: str | None = Field(
        default=None, description="HTML type attribute (e.g., submit, button, reset)."
    )
    button_type_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of the observed button type attribute.",
    )
    element_type: str | None = Field(
        default=None, description="Legacy element tag/role string (e.g., button, submit, link-button)."
    )
    form_name: str | None = Field(
        default=None, description="Associated form name or identifier, if observed."
    )
    location_or_context: str | None = Field(
        default=None, description="Section or UI context where the button appears."
    )

    @field_validator("text", "element_type", "form_name", "location_or_context", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("tag", "button_type", mode="before")
    @classmethod
    def _clean_lower_attrs(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        return cleaned.lower() if cleaned else None

    @field_validator("text_evidence", "tag_evidence", "button_type_evidence", mode="before")
    @classmethod
    def _clean_button_provenance(cls, value: object) -> str:
        return _normalize_provenance(value)

    @model_validator(mode="after")
    def _reconcile_button_provenance(self) -> ButtonInfo:
        _reconcile_attr_pairs(
            self,
            (
                ("text", "text_evidence"),
                ("tag", "tag_evidence"),
                ("button_type", "button_type_evidence"),
            ),
        )
        return self


class LinkInfo(BaseModel):
    """Metadata describing a discovered link or navigation item."""

    text: str | None = Field(default=None, description="Anchor text or accessible label.")
    text_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of visible anchor text.",
    )
    url: str | None = Field(default=None, description="Link destination URL or route if observed.")
    href_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of observed href URL.",
    )
    link_type: Literal["internal", "external", "other"] = Field(
        default="other",
        description="Whether the link points internally, externally, or another scheme/fragment.",
    )
    page_url: str | None = Field(
        default=None, description="URL of the page where the link was observed."
    )

    @field_validator("text", "url", "page_url", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("text_evidence", "href_evidence", mode="before")
    @classmethod
    def _clean_link_provenance(cls, value: object) -> str:
        return _normalize_provenance(value)

    @field_validator("link_type", mode="before")
    @classmethod
    def _normalize_link_type(cls, value: object) -> str:
        cleaned = (_clean_optional_text(value) or "other").lower()
        if cleaned in {"internal", "external", "other"}:
            return cleaned
        return "other"

    @model_validator(mode="after")
    def _reconcile_link_provenance(self) -> LinkInfo:
        _reconcile_attr_pairs(
            self,
            (
                ("text", "text_evidence"),
                ("url", "href_evidence"),
            ),
        )
        return self


def _coerce_link_items(value: object) -> list[Any]:
    if not isinstance(value, list):
        return []
    coerced: list[Any] = []
    for item in value:
        if isinstance(item, str):
            cleaned = _clean_optional_text(item)
            if cleaned:
                coerced.append({"text": cleaned, "url": None, "link_type": "other"})
        elif isinstance(item, (dict, BaseModel)):
            coerced.append(item)
    return coerced


class HeadingInfo(BaseModel):
    """Metadata describing an observed heading element and its DOM tag/accessible-name provenance."""

    text: str = Field(..., min_length=1, description="Visible heading text or accessible label.")
    tag: HeadingLevel | None = Field(
        default=None,
        description="Observed HTML heading tag level (h1..h6) when native heading, else None.",
    )
    element_tag: str | None = Field(
        default=None,
        description="Observed HTML element tag (h1..h6, div, span, etc.) when known.",
    )
    is_aria_heading: bool = Field(
        default=False,
        description="True when element carries explicit role='heading'.",
    )
    aria_level: int | None = Field(
        default=None,
        ge=1,
        le=6,
        description="Heading level 1..6 from native tag or aria-level attribute when known.",
    )
    accessible_name: str | None = Field(
        default=None,
        description="Playwright-verified computed accessible name when reliably established.",
    )
    accessible_name_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Provenance of accessible_name (only explicit_dom when individually verified).",
    )
    accessible_name_source: AccessibleNameSource = Field(
        default="unknown",
        description="DOM source contributing to the heading accessible name.",
    )
    page_url: str | None = Field(
        default=None,
        description="URL of the page where this heading was observed.",
    )
    tag_evidence: EvidenceProvenance = Field(
        default="unknown",
        description="Whether tag was explicitly observed in the DOM, provider-reported, inferred, or unknown.",
    )

    @field_validator("text", "page_url", "accessible_name", mode="before")
    @classmethod
    def _clean_heading_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("element_tag", mode="before")
    @classmethod
    def _clean_element_tag(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        return cleaned.lower() if cleaned else None

    @field_validator("tag", mode="before")
    @classmethod
    def _clean_heading_tag(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        if not cleaned:
            return None
        lower = cleaned.lower()
        return lower if lower in _VALID_HEADING_TAGS else None

    @field_validator("aria_level", mode="before")
    @classmethod
    def _clean_aria_level(cls, value: object) -> int | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            lvl = int(value)
        except (TypeError, ValueError):
            return None
        return lvl if 1 <= lvl <= 6 else None

    @field_validator("tag_evidence", "accessible_name_evidence", mode="before")
    @classmethod
    def _clean_tag_provenance(cls, value: object) -> str:
        return _normalize_provenance(value)

    @field_validator("accessible_name_source", mode="before")
    @classmethod
    def _clean_acc_source(cls, value: object) -> str:
        cleaned = (_clean_optional_text(value) or "unknown").lower().replace("-", "_")
        if cleaned in {"aria_labelledby", "aria_label", "dom_text", "aria_snapshot", "unknown"}:
            return cleaned
        return "unknown"

    @model_validator(mode="after")
    def _reconcile_heading_provenance(self) -> HeadingInfo:
        if self.tag is None:
            self.tag_evidence = "unknown"
        elif "tag_evidence" not in self.model_fields_set:
            self.tag_evidence = "provider_reported"
        elif self.tag_evidence == "unknown":
            self.tag = None
        if self.accessible_name is None:
            self.accessible_name_evidence = "unknown"
        elif "accessible_name_evidence" not in self.model_fields_set:
            self.accessible_name_evidence = "provider_reported"
        elif self.accessible_name_evidence == "unknown":
            self.accessible_name = None
        return self


class CheckboxInfo(BaseModel):
    """Metadata describing a discovered checkbox element, its order, checked state, and provenance."""

    tag: str | None = Field(default=None, description="Observed HTML tag (e.g., input).")
    tag_evidence: EvidenceProvenance = Field(default="unknown")
    order: int | None = Field(default=None, ge=1, description="1-based DOM order if explicitly observed.")
    order_evidence: EvidenceProvenance = Field(default="unknown")
    label: str | None = Field(default=None, description="Adjacent visible label text if observed.")
    selector: str | None = Field(default=None, description="Observed selector or id if present.")
    checked: bool | None = Field(default=None, description="Default checked state if observed.")
    checked_evidence: EvidenceProvenance = Field(default="unknown")
    page_url: str | None = Field(default=None, description="URL of the page where the checkbox was observed.")

    @field_validator("label", "selector", "page_url", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("tag", mode="before")
    @classmethod
    def _clean_tag(cls, value: object) -> str | None:
        cleaned = _clean_optional_text(value)
        return cleaned.lower() if cleaned else None

    @field_validator("checked", mode="before")
    @classmethod
    def _clean_checked(cls, value: object) -> bool | None:
        return _clean_optional_bool(value)

    @field_validator("tag_evidence", "order_evidence", "checked_evidence", mode="before")
    @classmethod
    def _clean_cb_provenance(cls, value: object) -> str:
        return _normalize_provenance(value)

    @model_validator(mode="after")
    def _reconcile_checkbox_provenance(self) -> CheckboxInfo:
        _reconcile_attr_pairs(
            self,
            (
                ("tag", "tag_evidence"),
                ("order", "order_evidence"),
                ("checked", "checked_evidence"),
            ),
        )
        return self


class PageInfo(BaseModel):
    """Information observed on a single visited page during exploration."""

    url: str = Field(..., min_length=1, description="Visited page URL.")
    title: str | None = Field(default=None, description="Observed page <title>.")
    headings: list[str] = Field(default_factory=list, description="Main headings observed on page.")
    heading_items: list[HeadingInfo] = Field(
        default_factory=list,
        description="Structured headings with HTML tag level (h1..h6) and provenance when observed.",
    )
    description: str | None = Field(default=None, description="Meta or summary description.")
    visible_text_summary: str | None = Field(
        default=None, description="Brief factual summary of visible page content."
    )
    links: list[LinkInfo] = Field(
        default_factory=list, description="General links observed on this page."
    )
    buttons: list[ButtonInfo] = Field(
        default_factory=list, description="Buttons observed on this page."
    )
    forms: list[FormInfo] = Field(
        default_factory=list, description="Forms observed on this page (read-only)."
    )
    interactive_elements: list[str] = Field(
        default_factory=list, description="Interactive controls observed on this page."
    )
    checkbox_items: list[CheckboxInfo] = Field(
        default_factory=list,
        description="Structured checkboxes with tag, order, checked state, and provenance when observed.",
    )
    inputs: list[FieldInfo] = Field(
        default_factory=list,
        description="Standalone input/select/textarea controls observed on this page outside forms.",
    )
    page_sections: list[str] = Field(
        default_factory=list, description="Page sections observed on this page."
    )
    dom_inspection_status: DomInspectionStatus = Field(
        default="not_run",
        description="Outcome of best-effort read-only Playwright DOM inspection for this page.",
    )
    dom_inspection_error: str | None = Field(
        default=None,
        description="Sanitized diagnostic error or block reason if DOM inspection did not complete.",
    )
    dom_blocked_requests_count: int = Field(
        default=0,
        ge=0,
        description="Count of outgoing requests blocked by DOM inspector network policies.",
    )
    dom_blocked_resources: list[str] = Field(
        default_factory=list,
        description="Sanitized resource-type/reason descriptors for requests blocked during DOM inspection.",
    )
    dom_server_ip: str | None = Field(
        default=None,
        description="Verified remote IP returned by Playwright response.server_addr() during inspection.",
    )

    @field_validator("url", mode="before")
    @classmethod
    def _clean_url(cls, value: object) -> str:
        cleaned = _clean_optional_text(value)
        if not cleaned:
            raise ValueError("PageInfo.url must not be empty.")
        return cleaned

    @field_validator("title", "description", "visible_text_summary", "dom_inspection_error", "dom_server_ip", mode="before")
    @classmethod
    def _clean_text(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator("headings", "interactive_elements", "page_sections", "dom_blocked_resources", mode="before")
    @classmethod
    def _clean_string_fields(cls, value: object) -> list[str]:
        return _clean_string_list(value)

    @field_validator("links", mode="before")
    @classmethod
    def _coerce_page_links(cls, value: object) -> list[Any]:
        return _coerce_link_items(value)

    @field_validator("buttons", "forms", "heading_items", "checkbox_items", "inputs", mode="before")
    @classmethod
    def _default_page_objects(cls, value: object) -> list[Any]:
        return list(value) if isinstance(value, list) else []

    @field_validator("dom_inspection_status", mode="before")
    @classmethod
    def _clean_dom_status(cls, value: object) -> str:
        cleaned = (_clean_optional_text(value) or "not_run").lower().replace("-", "_").replace(" ", "_")
        if cleaned in {"not_run", "completed", "partial", "failed", "blocked", "skipped"}:
            return cleaned
        return "not_run"

    @field_validator("dom_blocked_requests_count", mode="before")
    @classmethod
    def _clean_blocked_count(cls, value: object) -> int:
        if value is None:
            return 0
        if isinstance(value, bool):
            return 0
        try:
            return max(int(value), 0)
        except (TypeError, ValueError):
            return 0

    @model_validator(mode="after")
    def _sync_heading_texts(self) -> PageInfo:
        existing_lower = {h.strip().lower() for h in self.headings if h.strip()}
        for item in self.heading_items:
            if not item.page_url:
                item.page_url = self.url
            if item.text.strip().lower() not in existing_lower:
                self.headings.append(item.text)
                existing_lower.add(item.text.strip().lower())
        for cb in self.checkbox_items:
            if not cb.page_url:
                cb.page_url = self.url
        return self


class WebsiteExploration(BaseModel):
    """Structured factual output produced by TinyFish read-only website exploration."""

    exploration_id: str | None = Field(
        default=None,
        description="Unique persisted identifier assigned when a completed exploration is saved.",
    )
    url: str = Field(..., description="Validated target starting URL.")
    title: str | None = Field(default=None, description="Homepage or primary page title.")
    description: str | None = Field(default=None, description="Homepage meta/site description.")
    pages: list[PageInfo] = Field(
        default_factory=list, description="Inspected pages (bounded by MAX_EXPLORED_PAGES)."
    )
    navigation: list[LinkInfo] = Field(
        default_factory=list, description="Primary navigation menu links observed."
    )
    links: list[LinkInfo] = Field(
        default_factory=list, description="Internal and external links discovered."
    )
    buttons: list[ButtonInfo] = Field(
        default_factory=list, description="Buttons and clickable triggers discovered."
    )
    forms: list[FormInfo] = Field(
        default_factory=list, description="Forms inspected in read-only mode (never submitted)."
    )
    interactive_elements: list[str] = Field(
        default_factory=list,
        description="Other visible interactive UI controls (menus, tabs, search bars, modals).",
    )
    page_sections: list[str] = Field(
        default_factory=list, description="Major sections observed across inspected pages."
    )
    discovered_routes: list[str] = Field(
        default_factory=list, description="Distinct routes/paths discovered during exploration."
    )
    exploration_summary: str | None = Field(
        default=None, description="Factual summary of what TinyFish observed."
    )
    inspection_performed: bool = Field(
        default=True,
        description="True only when TinyFish successfully returned usable exploration data.",
    )
    status: Literal["completed", "partial", "failed"] = Field(
        default="completed",
        description="Exploration completion status.",
    )
    authentication_required: bool = Field(
        default=False,
        description="True if TinyFish encountered a login/auth gate and stopped there.",
    )
    accessibility_notes: list[str] = Field(
        default_factory=list,
        description="Basic observed accessibility attributes (landmarks, alt text, form labels).",
    )
    unavailable_or_undiscovered: list[str] = Field(
        default_factory=list,
        description="Areas/features not discovered or inaccessible during read-only exploration.",
    )
    run_id: str | None = Field(default=None, description="TinyFish automation run ID if returned.")
    steps_taken: int | None = Field(
        default=None, ge=0, description="Number of TinyFish agent steps taken."
    )
    duration_seconds: float | None = Field(
        default=None, ge=0.0, description="Elapsed exploration duration in seconds."
    )

    @field_validator("url", mode="before")
    @classmethod
    def _validate_target_url(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("url must be a string.")
        return validate_public_http_url(value)

    @field_validator("title", "description", "exploration_summary", "run_id", mode="before")
    @classmethod
    def _clean_optional(cls, value: object) -> str | None:
        return _clean_optional_text(value)

    @field_validator(
        "interactive_elements",
        "page_sections",
        "discovered_routes",
        "accessibility_notes",
        "unavailable_or_undiscovered",
        mode="before",
    )
    @classmethod
    def _clean_lists(cls, value: object) -> list[str]:
        return _clean_string_list(value)

    @field_validator("navigation", "links", mode="before")
    @classmethod
    def _coerce_link_list(cls, value: object) -> list[Any]:
        return _coerce_link_items(value)

    @field_validator("pages", "buttons", "forms", mode="before")
    @classmethod
    def _default_object_lists(cls, value: object) -> list[Any]:
        return list(value) if isinstance(value, list) else []

    def has_usable_data(self) -> bool:
        """Return True if TinyFish produced at least one concrete piece of site information."""
        return any(
            [
                bool(self.title),
                bool(self.description),
                bool(self.exploration_summary),
                bool(self.pages),
                bool(self.navigation),
                bool(self.links),
                bool(self.buttons),
                bool(self.forms),
                bool(self.interactive_elements),
                bool(self.page_sections),
                bool(self.discovered_routes),
            ]
        )
