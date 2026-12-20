"""Pydantic schemas for the AirPods Pro 2 authenticator.

Two families of models live here:

1. ``VisionExtraction`` - the *contract* the Vision LLM must fill. This is the
   only structure the LLM is allowed to produce. It contains observations, never
   judgements: the model reports what it can see, and Python decides what that
   means. Its JSON Schema is sent to the API via structured outputs, so every
   field is required (nullable where a value may legitimately be unreadable) and
   ``extra="forbid"`` renders ``additionalProperties: false``.

2. ``VerificationReport`` / ``EvidenceItem`` - the Evidence Ledger emitted by the
   deterministic rules engine. ``model_dump(mode="json")`` produces exactly the
   Risk Output Schema documented in REQUIREMENTS.md.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# --------------------------------------------------------------------------- #
# Variant identifiers
# --------------------------------------------------------------------------- #

VARIANT_USB_C = "Pro 2 USB-C"
VARIANT_LIGHTNING = "Pro 2 Lightning"
VARIANT_PRO_3 = "Pro 3"
VARIANT_UNKNOWN = "Unknown"

#: Literal (not Enum) so the generated JSON Schema inlines the enum values
#: instead of emitting a ``$ref``/``$defs`` pair -- the flattest, most portable
#: shape for the strict structured-outputs schema validator.
ClaimedVariant = Literal["Pro 2 USB-C", "Pro 2 Lightning", "Pro 3", "Unknown"]

#: Surfaces a photograph can show. Panel identification is recorded as an
#: observation only - it does not drive any rule until its accuracy has been
#: measured against a labelled corpus. A confidently wrong panel ID feeding a
#: rule would manufacture exactly the false positives the corpus removed.
PanelName = Literal[
    "box_front",
    "box_back",
    "box_bottom_label",
    "box_side",
    "box_top",
    "case_exterior",
    "case_lid_underside",
    "earbud",
    "accessories",
    "other",
]

#: Strings the vision model tends to emit when a field is simply not legible.
_NULLISH = {"", "null", "none", "n/a", "na", "unknown", "not visible", "unreadable"}

_MODEL_NUMBER_RE = re.compile(r"\bA\d{4}\b")
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def _clean_optional_text(value: Any) -> Any:
    """Normalise the many ways an LLM says 'I could not read this'."""
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in _NULLISH:
            return None
        return stripped
    return value


# --------------------------------------------------------------------------- #
# Stage 1: Vision extraction contract
# --------------------------------------------------------------------------- #


class VisionExtraction(BaseModel):
    """Structured observations extracted from photographs by the Vision LLM.

    Field order matches PROMPTS.md so the prompt and the schema stay readable
    side by side.
    """

    model_config = ConfigDict(extra="forbid")

    claimed_model_variant: ClaimedVariant = Field(
        description=(
            "Which AirPods Pro 2 variant the packaging or hardware claims to be. "
            "Use 'Unknown' if the images do not make this determinable."
        )
    )
    extracted_model_number: str | None = Field(
        description="Apple A-number printed on the box or hardware, e.g. 'A3047'. Null if not legible."
    )
    part_number: str | None = Field(
        description=(
            "Apple part number printed at the start of the label block, e.g. 'MTJV3AM/A'. The "
            "two letters before '/A' encode the sales region. Null if not legible."
        )
    )
    origin_line: str | None = Field(
        description=(
            "The manufacturing-origin sentence exactly as printed, e.g. 'Assembled in Vietnam' "
            "or 'Made in China'. Copy the wording verbatim - the phrasing itself matters. Null "
            "if not legible."
        )
    )
    # Evidence only, like part_number and origin_line: no rule reads it, and a
    # test fails if one starts to. An empty list means none was READ, which is
    # not the same as none printed - whoever tabulates it has to check that a
    # surface carrying marks was in visible_panels first (CLAUDE.md rule 4).
    regulatory_marks: list[str] = Field(
        description=(
            "Each certification or regulatory mark printed on the packaging that carries "
            "LETTERING, given as the letters printed in it, plus any caption printed inside the "
            "mark. Only marks whose lettering is legible in these images - never a mark a box "
            "from this region would be expected to carry. Symbols with no lettering are skipped. "
            "Empty list if none is legible."
        )
    )
    extracted_serial_number: str | None = Field(
        description=(
            "Serial printed on the BOX LABEL - the sticker on the underside of the box, on the "
            "line marked '(S) Serial No.'. Null if the box label is not photographed or not "
            "legible. Never put a serial read from the case or an earbud here; those have their "
            "own fields."
        )
    )
    serial_case_lid: str | None = Field(
        description=(
            "Serial printed on the UNDERSIDE OF THE CASE LID, if that surface is photographed. "
            "Null if not visible. Do not copy the box serial here - report only what is printed "
            "on the lid itself."
        )
    )
    serial_left_earbud: str | None = Field(
        description=(
            "Serial printed on the LEFT earbud stem, if photographed. Null if not visible. "
            "Each earbud carries its own serial, different from the case and from the other bud."
        )
    )
    serial_right_earbud: str | None = Field(
        description="Serial printed on the RIGHT earbud stem, if photographed. Null if not visible."
    )
    serial_label_literal: str | None = Field(
        description=(
            "The serial line from the box label copied EXACTLY as printed, including brackets, "
            "punctuation and spacing - for example '(S) Serial No. WXLP2LT40J'. Reproduce the "
            "spacing faithfully; do not tidy it up. Null if the serial line is not legible."
        )
    )
    copyright_year: int | None = Field(
        description="Four-digit copyright year printed on the packaging. Null if not legible."
    )
    has_plastic_shrinkwrap: bool = Field(
        description="True if full plastic shrink wrap is visible around the box."
    )
    has_paper_pull_tabs: bool = Field(
        description="True if paper pull-tabs with green arrows are visible on the box seams."
    )
    shrinkwrap_has_pull_tab: bool | None = Field(
        description=(
            "Only meaningful when has_plastic_shrinkwrap is true: whether the plastic wrap has "
            "a pull tab / tear strip at the side. Null when the box is not wrapped, or when the "
            "sides are not visible."
        )
    )
    shrinkwrap_looks_shoddy: bool | None = Field(
        description=(
            "Only meaningful when has_plastic_shrinkwrap is true: whether the wrap is loose, "
            "wrinkled, yellowed, or has bulky seams rather than being tight with minimal seams. "
            "Null when the box is not wrapped."
        )
    )
    # Flat fields rather than a nested model on purpose: a nested Pydantic model
    # generates $ref/$defs, and strict structured-output validators do not all
    # support those. A schema rejection would only surface at request time.
    label_image_index: int | None = Field(
        description=(
            "Which supplied image shows the printed label block on the box underside - the panel "
            "carrying the part number, model numbers and serial. Counting from 1. Null if none does."
        )
    )
    label_left: float | None = Field(
        description="Left edge of that label block, as a fraction of image width (0-1). Null if absent."
    )
    label_top: float | None = Field(
        description="Top edge of that label block, as a fraction of image height (0-1). Null if absent."
    )
    label_right: float | None = Field(
        description="Right edge of that label block, as a fraction of image width (0-1). Null if absent."
    )
    label_bottom: float | None = Field(
        description="Bottom edge of that label block, as a fraction of image height (0-1). Null if absent."
    )
    label_line_texts: list[str] = Field(
        description=(
            "The printed lines inside that label block, transcribed EXACTLY as they appear, in "
            "top-to-bottom order - one string per line, spacing and punctuation preserved. Used "
            "to compare letterform geometry against Apple's typeface, so accuracy of the "
            "characters matters more than completeness. Leave out the lettering inside "
            "regulatory marks - logo artwork, not Apple's typeface; it goes in regulatory_marks. "
            "Empty list if no label is visible."
        )
    )
    visible_panels: list[PanelName] = Field(
        description=(
            "Which surfaces of the product the images actually show. Empty list if none can be "
            "identified. Report only what is clearly identifiable."
        )
    )
    # No rule reads this (owner decision, 2026-12-20: Gemini cannot tell Apple's
    # typeface from Arial). It is still asked for because it gives the model
    # somewhere to put "the lettering looks off". Without it, that impression
    # might land in visible_spelling_errors, which can convict. That reasoning
    # has not been measured. Dropping the field is a prompt change, and it
    # waits until a corpus can show whether anything else moves.
    font_kerning_irregularities: bool = Field(
        description="True if letter spacing, weight, or alignment deviates from Apple's print standards."
    )
    visible_spelling_errors: list[str] = Field(
        description="Misspelled words found in printed text. Empty list if none."
    )

    @field_validator("extracted_model_number", mode="before")
    @classmethod
    def _normalise_model_number(cls, value: Any) -> Any:
        """Pull the bare A-number out of noise like 'Model A3047' or 'a3047.'."""
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        match = _MODEL_NUMBER_RE.search(value.upper())
        # No match -> hand the raw text through so the engine can fail it loudly
        # rather than silently discarding a suspicious string.
        return match.group(0) if match else value.upper()

    @field_validator("part_number", mode="before")
    @classmethod
    def _normalise_part_number(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"\s", "", value).upper()

    @field_validator("origin_line", mode="before")
    @classmethod
    def _normalise_origin_line(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"\s+", " ", value).strip()

    @field_validator("regulatory_marks", mode="before")
    @classmethod
    def _normalise_regulatory_marks(cls, value: Any) -> Any:
        """Drop the ways a model says 'none', collapse spacing, keep one of each.

        Case is preserved: the marks are tabulated as printed, and folding
        'CE' into 'ce' would only hide a reading worth seeing.
        """
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return value
        marks: list[str] = []
        for item in value:
            cleaned = _clean_optional_text(item)
            if not isinstance(cleaned, str):
                continue
            cleaned = re.sub(r"\s+", " ", cleaned)
            if cleaned not in marks:
                marks.append(cleaned)
        return marks

    @field_validator("serial_case_lid", mode="before")
    @classmethod
    def _normalise_serial_case_lid(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"[\s\-]", "", value).upper()

    @field_validator("serial_left_earbud", mode="before")
    @classmethod
    def _normalise_serial_left_earbud(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"[\s\-]", "", value).upper()

    @field_validator("serial_right_earbud", mode="before")
    @classmethod
    def _normalise_serial_right_earbud(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"[\s\-]", "", value).upper()

    @field_validator("extracted_serial_number", mode="before")
    @classmethod
    def _normalise_serial(cls, value: Any) -> Any:
        value = _clean_optional_text(value)
        if not isinstance(value, str):
            return value
        return re.sub(r"[\s\-]", "", value).upper()

    @field_validator("copyright_year", mode="before")
    @classmethod
    def _normalise_year(cls, value: Any) -> Any:
        """Accept 2022, '2022', '© 2022', 'Copyright 2022 Apple Inc.'."""
        value = _clean_optional_text(value)
        if value is None or isinstance(value, int):
            return value
        if isinstance(value, str):
            match = _YEAR_RE.search(value)
            return int(match.group(0)) if match else None
        return value

    @field_validator("visible_spelling_errors", mode="before")
    @classmethod
    def _normalise_spelling_errors(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, str):
            cleaned = _clean_optional_text(value)
            return [cleaned] if cleaned else []
        return value


# --------------------------------------------------------------------------- #
# Stage 2: Evidence Ledger output
# --------------------------------------------------------------------------- #


class LabelRegion(BaseModel):
    """Resolved label bounds. Built from the flat extraction fields, not sent."""

    image_index: int
    left: float
    top: float
    right: float
    bottom: float

    @classmethod
    def from_extraction(cls, extraction: "VisionExtraction") -> "LabelRegion | None":
        values = (
            extraction.label_image_index, extraction.label_left, extraction.label_top,
            extraction.label_right, extraction.label_bottom,
        )
        if any(v is None for v in values):
            return None
        index, left, top, right, bottom = values
        if right <= left or bottom <= top:
            return None
        return cls(image_index=index, left=left, top=top, right=right, bottom=bottom)

    def pixel_box(self, width: int, height: int, pad: float = 0.02) -> tuple[int, int, int, int]:
        """Pixel crop, padded slightly so edge glyphs are not clipped.

        A crop that clips its final character measured that glyph as a 60%
        deviation on a genuine label, so the padding is not cosmetic.
        """
        return (
            max(0, int((self.left - pad) * width)),
            max(0, int((self.top - pad) * height)),
            min(width, int((self.right + pad) * width)),
            min(height, int((self.bottom + pad) * height)),
        )


class LocalAnalysis(BaseModel):
    """Measurements computed locally in Python - never by the LLM.

    The rules engine stays a pure function of data, so pixel work happens during
    extraction and arrives here as numbers. This is the same division as the
    rest of the pipeline: something else observes, Python decides.

    Every field is optional because each measurement can legitimately be
    impossible - no label located, print below the resolution floor, no letters
    on the line.
    """

    model_config = ConfigDict(extra="forbid")

    sharpness_score: float | None = None
    #: Median absolute deviation of per-glyph aspect ratios about their median.
    #: Low means the deviations agree, which is what genuine print does whatever
    #: the imaging conditions.
    font_scatter_percent: float | None = None
    font_glyphs_measured: int | None = None
    font_letters_measured: int | None = None
    median_glyph_height_px: float | None = None
    font_line_text: str | None = None
    #: Set when a label was found but its print is too small to measure.
    font_below_resolution_floor: bool = False
    #: Median per-glyph distance from San Francisco over the full shape
    #: descriptor, not just the bounding box. None when nothing could be
    #: described. Meaningless below the resolution gate - see
    #: font_forensics.MEASURABLE_GLYPH_HEIGHT_PX.
    font_shape_distance: float | None = None
    #: Whether the photograph resolves letterform at all. Below the gate a
    #: substitute typeface can score BETTER than San Francisco, so a distance
    #: measured there is worse than no measurement.
    font_letterforms_resolved: bool = False


class EvidenceStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class Verdict(str, Enum):
    GENUINE = "GENUINE"
    HIGH_RISK_SUSPECTED = "HIGH_RISK_SUSPECTED"
    INCONCLUSIVE = "INCONCLUSIVE"


class EvidenceItem(BaseModel):
    """One itemised, human-readable line of the Evidence Ledger.

    Deliberately limited to the four fields in the REQUIREMENTS.md output
    schema; rule weighting metadata stays internal to the rules engine.
    """

    tier: Annotated[int, Field(ge=1, le=2)]
    parameter: str
    status: EvidenceStatus
    detail: str
    #: Provenance of the rule's factual claim. Shown to the buyer so any line in
    #: the ledger can be independently checked.
    source: str


# --------------------------------------------------------------------------- #
# Stage 3: what the buyer reports, when the photographs could not settle it
# --------------------------------------------------------------------------- #


class BuyerAnswers(BaseModel):
    """Answers a buyer gives with the item in front of them.

    Asked only when a photograph-based examination is INCONCLUSIVE, and only
    about printed or physical features that the owner has sourced. An answer
    can make a check FAIL and never makes one PASS: whoever answers may be the
    seller, or may guess, and nobody can verify a "yes, it matches". So a
    report can condemn a box and can never clear one.

    Every field is optional. A field left as None was not answered and the
    question is asked again; a "cant_tell" answer was answered and is not.
    """

    model_config = ConfigDict(extra="forbid")

    #: The gate. Without the box and AirPods physically in front of them, a
    #: buyer reviewing a listing has nothing to answer from, and every other
    #: field is ignored.
    has_item: bool = False
    serial_match: Literal["same", "different", "cant_tell"] | None = None
    seal: (
        Literal["plastic_with_tab", "plastic_no_tab", "paper_tabs", "opened", "cant_tell"]
        | None
    ) = None
    serial_label_space: Literal["space", "no_space", "cant_tell"] | None = None
    #: A year chosen from a list, never typed: a typo such as 2062 would
    #: otherwise convict a box on a future copyright.
    copyright_year: int | Literal["cant_find"] | None = None
    bottom_sticker: Literal["straight", "crooked", "no_sticker", "cant_tell"] | None = None
    lettering: Literal["same", "different", "cant_tell"] | None = None

    @field_validator("copyright_year", mode="before")
    @classmethod
    def _year_from_form(cls, value: Any) -> Any:
        """Forms post every value as a string."""
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        if value == "":
            return None
        return value


class QuestionOption(BaseModel):
    value: str
    label: str


class Question(BaseModel):
    """One question the sheet may put to the buyer, emitted by the engine.

    The engine decides which questions apply and words them; the web layer
    only draws them, so it never needs a second copy of the rules.
    """

    #: The BuyerAnswers field the answer is posted as.
    id: str
    #: The ledger row this answer feeds.
    parameter: str
    prompt: str
    hint: str | None = None
    options: list[QuestionOption]
    #: A reference photograph shown beside the question, as a web path.
    image: str | None = None
    image_alt: str | None = None


class VerificationReport(BaseModel):
    summary_verdict: Verdict
    confidence_score: Annotated[float, Field(ge=0.0, le=1.0)]
    evidence_ledger: list[EvidenceItem]
    #: Specific photographs that would resolve the open checks, derived from
    #: which panels were actually shown. An UNKNOWN a buyer can act on is worth
    #: far more than one they cannot.
    next_steps: list[str] = Field(default_factory=list)
    #: Questions for the buyer. Only ever non-empty on an INCONCLUSIVE verdict.
    questions: list[Question] = Field(default_factory=list)
    #: Ledger rows whose status or note came from the buyer's answers rather
    #: than from a photograph. Kept separate so a HIGH RISK reached on a report
    #: is never counted as one the photographs reached.
    reported: list[str] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-safe dict matching the documented Risk Output Schema."""
        return self.model_dump(mode="json")
