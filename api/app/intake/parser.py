"""Intake parser — B2 owns this. Listing text in, ItemSpec out.

Only the text is parsed. Photos are not analysed: they are attached to the
listing as they are (`ItemSpec.photo_urls`, see `to_item_spec`).

The AI provider is not chosen yet: the parser talks to an `LLMClient`
(`app/intake/llm.py`), which defaults to a deterministic dummy. The prompt
below is what a real provider will send; the dummy ignores it. Either way the
output never gets a free choice of category: `validate_against_taxonomy`
rejects anything off-vocabulary afterwards.

Flow: extract → clean → validate → (one retry with the problems fed back) →
caller decides. A parse that still has problems is returned with its problem
list so the UI can ask the dealer to correct it, rather than being stored.
"""

from uuid import uuid4

from pydantic import BaseModel, Field

from app.contract_store import category_keys, load_region, taxonomy_for_country
from app.intake.embeddings import suggest_categories
from app.intake.llm import DummyLLM, LLMClient, ParsedItem, get_llm
from app.normalise import canonical_enum, clean_attributes
from app.schemas import ItemSpec, Quantity, SpecSource, TaxonomyCategory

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
- Do not invent dimensions, grades, or standards that the text does not state.

Available categories for this country:
{taxonomy_block}
"""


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


def system_prompt(country: str) -> str:
    """The instructions a real provider sends, with the country's taxonomy."""
    return SYSTEM_PROMPT.format(taxonomy_block=_taxonomy_block(country))


def retry_note(problems: list[str]) -> str:
    """Text a real provider appends to the listing on a retry."""
    return (
        "\n\nYour previous answer failed validation against the taxonomy:\n"
        + "\n".join(f"- {p}" for p in problems)
        + "\nAnswer again, fixing these."
    )


def parse_text(
    text: str,
    *,
    country: str,
    llm: LLMClient | None = None,
    problems: list[str] | None = None,
) -> ParsedItem:
    return (llm or get_llm()).extract(
        text, country=country, system_prompt=system_prompt(country), problems=problems or []
    )


def clean_parsed(parsed: ParsedItem, *, country: str) -> ParsedItem:
    """Attribute cleanup before validation, so "12 mm" or "fe500" do not cost
    a retry. See normalise.clean_attributes."""
    attributes = clean_attributes(parsed.attributes, category=parsed.category, country=country)
    return parsed.model_copy(update={"attributes": attributes})


def parse_text_validated(
    text: str, *, country: str, retries: int = 1, llm: LLMClient | None = None
) -> ParseResult:
    """Extract, clean, validate, and retry with the problems fed back.

    The dummy is deterministic, so it gets no retry: asking again would give
    the same answer.
    """
    llm = llm or get_llm()
    if isinstance(llm, DummyLLM):
        retries = 0
    parsed = clean_parsed(parse_text(text, country=country, llm=llm), country=country)
    problems = validate_against_taxonomy(parsed, country=country)
    attempts = 1
    while problems and attempts <= retries:
        retry = parse_text(text, country=country, llm=llm, problems=problems)
        parsed = clean_parsed(retry, country=country)
        problems = validate_against_taxonomy(parsed, country=country)
        attempts += 1
    return ParseResult(parsed=parsed, problems=problems, attempts=attempts)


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


def to_item_spec(
    parsed: ParsedItem,
    *,
    country: str,
    source: SpecSource = SpecSource.TEXT_PARSE,
    photo_urls: list[str] | None = None,
) -> ItemSpec:
    """Parsed text → contract ItemSpec. Photos are attached unchanged; they
    are never sent to the model."""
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
        photo_urls=list(photo_urls or []),
        source=source,
        confidence=parsed.confidence,
    )


__all__ = [
    "LLMClient",
    "ParseResult",
    "ParsedItem",
    "category_keys",
    "clean_parsed",
    "retry_note",
    "system_prompt",
    "parse_text",
    "parse_text_validated",
    "to_item_spec",
    "validate_against_taxonomy",
]
