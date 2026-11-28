"""Intake parser — B2 owns this. Text or photo in, ItemSpec out.

Uses structured outputs (`client.messages.parse`) so the model returns a
validated ParsedItem rather than JSON we have to repair. The LLM never sees
a free choice of category: the prompt carries the country's taxonomy, and
`validate_against_taxonomy` rejects anything off-vocabulary afterwards.
"""

import base64
from pathlib import Path
from uuid import uuid4

import anthropic
from pydantic import BaseModel, Field

from app.config import get_settings
from app.contract_store import category_keys, load_region, taxonomy_for_country
from app.schemas import ItemSpec, Quantity, SpecSource, Unit

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """\
You extract structured building-material listings for a construction \
marketplace.

Rules:
- `category` MUST be one of the taxonomy keys given below. If nothing fits, \
use the closest parent key and lower your confidence.
- Convert every quantity to the SI unit the taxonomy specifies for that \
category. Never return the unit the user wrote if it differs.
- Put only taxonomy-listed attributes in `attributes`, using their exact keys.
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
    condition: str = "surplus"
    description: str | None = None
    confidence: float = Field(ge=0, le=1)


def _taxonomy_block(country: str) -> str:
    lines = []
    for cat in taxonomy_for_country(country).categories:
        attrs = ", ".join(f"{a.key}:{a.type}" for a in cat.attributes) or "none"
        lines.append(f"- {cat.key} (unit: {cat.unit}; attributes: {attrs})")
    return "\n".join(lines)


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=get_settings().anthropic_api_key)


def parse_text(text: str, *, country: str) -> ParsedItem:
    response = _client().messages.parse(
        model=MODEL,
        max_tokens=4096,
        system=SYSTEM_PROMPT.format(taxonomy_block=_taxonomy_block(country)),
        messages=[{"role": "user", "content": text}],
        output_format=ParsedItem,
    )
    return response.parsed_output


def parse_photo(image_path: Path, *, country: str, hint: str | None = None) -> ParsedItem:
    media_type = f"image/{image_path.suffix.lstrip('.').replace('jpg', 'jpeg')}"
    data = base64.standard_b64encode(image_path.read_bytes()).decode()

    content: list[dict] = [
        {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}},
        {"type": "text", "text": hint or "Identify this material and estimate the quantity."},
    ]

    response = _client().messages.parse(
        model=MODEL,
        max_tokens=4096,
        system=SYSTEM_PROMPT.format(taxonomy_block=_taxonomy_block(country)),
        messages=[{"role": "user", "content": content}],
        output_format=ParsedItem,
    )
    return response.parsed_output


def validate_against_taxonomy(parsed: ParsedItem, *, country: str) -> list[str]:
    """Returns a list of problems; empty means the parse is usable."""
    raise NotImplementedError(
        "B2: check category in category_keys(country), unit matches the "
        "category's unit, required attributes present, enum values legal"
    )


def to_item_spec(parsed: ParsedItem, *, country: str, source: SpecSource) -> ItemSpec:
    return ItemSpec(
        id=uuid4(),
        taxonomy_version=load_region(country).taxonomy_version,
        category=parsed.category,
        attributes=dict(parsed.attributes),
        quantity=Quantity(value=parsed.quantity_value, unit=parsed.quantity_unit),
        country_code=country.upper(),
        description=parsed.description,
        source=source,
        confidence=parsed.confidence,
    )


__all__ = [
    "ParsedItem",
    "category_keys",
    "parse_photo",
    "parse_text",
    "to_item_spec",
    "validate_against_taxonomy",
]
