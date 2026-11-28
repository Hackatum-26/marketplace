"""Intake parser — B2 owns this. Text or photo in, ItemSpec out.

Uses structured outputs (`client.messages.parse`) so the model returns a
validated ParsedItem rather than JSON we have to repair. The LLM never sees
a free choice of category: the prompt carries the country's taxonomy, and
`validate_against_taxonomy` rejects anything off-vocabulary afterwards.

Flow: parse → validate → (one retry with the problems fed back) → caller
decides. A parse that still has problems is returned with its problem list
so the UI can ask the dealer to correct it, rather than being stored.
"""

import base64
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import anthropic
from pydantic import BaseModel, Field

from app.config import get_settings
from app.contract_store import category_keys, load_region, taxonomy_for_country
from app.intake.embeddings import suggest_categories
from app.normalise import canonical_enum, clean_attributes
from app.schemas import Condition, ItemSpec, Quantity, SpecSource, TaxonomyCategory, Unit

MODEL = "claude-opus-5-5"

# A parse below this confidence should be confirmed by a human before it is listed.
REVIEW_CONFIDENCE = 0.8

SYSTEM_PROMPT = """\
You extract structured building-material listings for a construction \
marketplace.

Rules:
- `category` MUST be one of the taxonomy keys given below, exactly. If \
nothing fits well, pick the closest key and set confidence below 0.5.
- Convert every quantity to the SI unit the taxonomy specifies for that \
category. Never return the unit the user wrote if it differs.
- Put only taxonomy-listed attributes in `attributes`, using their exact keys. \
For enum attributes use one of the listed values exactly.
- `confidence` reflects how sure you are of category and quantity together.
- Do not invent dimensions, grades, or standards that are not stated or \
clearly visible.

Available categories for this country:
{taxonomy_block}
"""


class ParsedItem(BaseModel):
    """What the model returns. Narrower than ItemSpec on purpose."""

    category: str
    quantity_value: float = Field(ge=0)
    quantity_unit: Unit
    attributes: dict[str, str | float | bool] = Field(default_factory=dict)
    condition: Condition = Condition.SURPLUS
    description: str | None = None
    confidence: float = Field(ge=0, le=1)


class ParseResult(BaseModel):
    """A parse plus whatever is still wrong with it. Empty `problems` = usable."""

    parsed: ParsedItem
    problems: list[str] = Field(default_factory=list)
    attempts: int = 1

    @property
    def needs_review(self) -> bool:
        return bool(self.problems) or self.parsed.confidence < REVIEW_CONFIDENCE


def _taxonomy_block(country: str) -> str:
    lines = []
    for cat in taxonomy_for_country(country).categories:
        attrs = []
        for a in cat.attributes:
            desc = f"{a.key}:{a.type}"
            if a.enum_values:
                desc += "[" + "|".join(a.enum_values) + "]"
            if a.required:
                desc += " (required)"
            attrs.append(desc)
        lines.append(f"- {cat.key} (unit: {cat.unit}; attributes: {', '.join(attrs) or 'none'})")
    return "\n".join(lines)


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=get_settings().anthropic_api_key)


def _call(content, *, country: str) -> ParsedItem:
    response = _client().messages.parse(
        model=MODEL,
        max_tokens=4096,
        system=SYSTEM_PROMPT.format(taxonomy_block=_taxonomy_block(country)),
        messages=[{"role": "user", "content": content}],
        output_format=ParsedItem,
    )
    return response.parsed_output


def _photo_content(image_path: Path, hint: str | None) -> list[dict]:
    media_type = f"image/{image_path.suffix.lstrip('.').lower().replace('jpg', 'jpeg')}"
    data = base64.standard_b64encode(image_path.read_bytes()).decode()
    return [
        {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}},
        {"type": "text", "text": hint or "Identify this material and estimate the quantity."},
    ]


def _retry_note(problems: list[str]) -> str:
    return (
        "\n\nYour previous answer failed validation against the taxonomy:\n"
        + "\n".join(f"- {p}" for p in problems)
        + "\nAnswer again, fixing these."
    )


def parse_text(text: str, *, country: str) -> ParsedItem:
    return _call(text, country=country)


def parse_photo(image_path: Path, *, country: str, hint: str | None = None) -> ParsedItem:
    return _call(_photo_content(image_path, hint), country=country)


def clean_parsed(parsed: ParsedItem, *, country: str) -> ParsedItem:
    """Attribute cleanup before validation, so "12 mm" or "fe500" do not cost
    a retry. See normalise.clean_attributes."""
    attributes = clean_attributes(parsed.attributes, category=parsed.category, country=country)
    return parsed.model_copy(update={"attributes": attributes})


def _validated(
    call: Callable[[list[str]], ParsedItem], *, country: str, retries: int
) -> ParseResult:
    """call(problems) → parse; clean → validate → retry with problems fed back."""
    parsed = clean_parsed(call([]), country=country)
    problems = validate_against_taxonomy(parsed, country=country)
    attempts = 1
    while problems and attempts <= retries:
        parsed = clean_parsed(call(problems), country=country)
        problems = validate_against_taxonomy(parsed, country=country)
        attempts += 1
    return ParseResult(parsed=parsed, problems=problems, attempts=attempts)


def parse_text_validated(text: str, *, country: str, retries: int = 1) -> ParseResult:
    """Parse, clean, validate, and retry with the problems fed back."""

    def call(problems: list[str]) -> ParsedItem:
        return parse_text(text + (_retry_note(problems) if problems else ""), country=country)

    return _validated(call, country=country, retries=retries)


def parse_photo_validated(
    image_path: Path, *, country: str, hint: str | None = None, retries: int = 1
) -> ParseResult:
    """Photo variant. Photo quantities are estimates, so confidence is capped
    below REVIEW_CONFIDENCE: a human always confirms a photo listing."""
    content = _photo_content(image_path, hint)

    def call(problems: list[str]) -> ParsedItem:
        if not problems:
            return _call(content, country=country)
        note = {"type": "text", "text": content[-1]["text"] + _retry_note(problems)}
        return _call(content[:-1] + [note], country=country)

    result = _validated(call, country=country, retries=retries)
    capped = result.parsed.model_copy(
        update={"confidence": min(result.parsed.confidence, REVIEW_CONFIDENCE - 0.01)}
    )
    return result.model_copy(update={"parsed": capped})


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


def _category(key: str, country: str) -> TaxonomyCategory | None:
    for cat in taxonomy_for_country(country).categories:
        if cat.key == key:
            return cat
    return None


def validate_against_taxonomy(parsed: ParsedItem, *, country: str) -> list[str]:
    """Returns a list of problems; empty means the parse is usable.

    Checks: category exists for the country, unit is the category's SI unit,
    required attributes present, no attributes outside the taxonomy, and each
    value has the right type (enum values must be listed).
    """
    cat = _category(parsed.category, country)
    if cat is None:
        problem = f"unknown_category: '{parsed.category}' is not in the {country.upper()} taxonomy"
        closest = suggest_categories(parsed.category, country=country)
        if closest:
            problem += "; closest: " + ", ".join(key for key, _ in closest)
        return [problem]

    problems: list[str] = []

    if parsed.quantity_unit != cat.unit:
        problems.append(
            f"unit_mismatch: {cat.key} is measured in {cat.unit}, got {parsed.quantity_unit}"
        )

    specs = {a.key: a for a in cat.attributes}

    for key in parsed.attributes:
        if key not in specs:
            problems.append(f"unknown_attribute: '{key}' is not an attribute of {cat.key}")

    for spec in specs.values():
        if spec.required and spec.key not in parsed.attributes:
            problems.append(f"missing_required: {cat.key} needs '{spec.key}'")

    for key, value in parsed.attributes.items():
        spec = specs.get(key)
        if spec is None:
            continue
        if spec.type == "number":
            if isinstance(value, bool) or not isinstance(value, int | float):
                problems.append(f"bad_type: '{key}' must be a number, got {value!r}")
            elif value < 0:
                problems.append(f"bad_value: '{key}' must not be negative")
        elif spec.type == "boolean":
            if not isinstance(value, bool):
                problems.append(f"bad_type: '{key}' must be true/false, got {value!r}")
        elif spec.type == "enum":
            if canonical_enum(value) not in spec.enum_values:
                problems.append(
                    f"bad_enum: '{key}' must be one of {spec.enum_values}, got {value!r}"
                )
        elif spec.type == "string":
            if not isinstance(value, str):
                problems.append(f"bad_type: '{key}' must be text, got {value!r}")

    return problems


def to_item_spec(parsed: ParsedItem, *, country: str, source: SpecSource) -> ItemSpec:
    attributes = clean_attributes(parsed.attributes, category=parsed.category, country=country)
    return ItemSpec(
        id=uuid4(),
        taxonomy_version=load_region(country).taxonomy_version,
        category=parsed.category,
        attributes=attributes,
        quantity=Quantity(value=parsed.quantity_value, unit=parsed.quantity_unit),
        condition=parsed.condition,
        country_code=country.upper(),
        description=parsed.description,
        source=source,
        confidence=parsed.confidence,
    )


__all__ = [
    "ParseResult",
    "ParsedItem",
    "category_keys",
    "clean_parsed",
    "parse_photo",
    "parse_photo_validated",
    "parse_text",
    "parse_text_validated",
    "to_item_spec",
    "validate_against_taxonomy",
]
