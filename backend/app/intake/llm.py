"""LLM boundary for the intake parser — B2.

No AI provider has been chosen yet. Everything provider-specific sits behind
`LLMClient`; the default is `DummyLLM`, a deterministic heuristic that needs no
key, no network and no vendor. It is good enough to demo the intake flow and
to test the pipeline, not a substitute for a model.

To plug in a real provider later: implement `LLMClient.extract` (send
`system_prompt` plus the listing text, return a `ParsedItem`, use `problems`
on a retry), then return it from `get_llm()`. Nothing else in B2 changes.
"""

import re
from typing import Protocol

from pydantic import BaseModel, Field

from app.contract_store import taxonomy_for_country
from app.intake.embeddings import suggest_categories
from app.normalise import to_si
from app.schemas import Condition, TaxonomyCategory, Unit

# Confidence ceiling for the dummy: it is a heuristic, so a human always
# confirms what it produces (the parser's review threshold is 0.8).
DUMMY_MAX_CONFIDENCE = 0.79

# Below this lexical similarity the dummy reports "unknown" instead of guessing.
DUMMY_MIN_SIMILARITY = 0.4

# A number next to one of these words is a grade/class, not a quantity.
_GRADE_WORDS = re.compile(r"\b(?:grade|class|opc|zone|fe)\b", re.IGNORECASE)


class ParsedItem(BaseModel):
    """What a provider returns. Narrower than ItemSpec on purpose."""

    category: str
    quantity_value: float = Field(ge=0)
    quantity_unit: Unit
    attributes: dict[str, str | float | bool] = Field(default_factory=dict)
    condition: Condition = Condition.SURPLUS
    description: str | None = None
    confidence: float = Field(ge=0, le=1)


class LLMClient(Protocol):
    def extract(
        self, text: str, *, country: str, system_prompt: str, problems: list[str]
    ) -> ParsedItem:
        """Listing text → ParsedItem. `problems` is empty on the first call and
        holds the validation problems of the previous answer on a retry."""
        ...


def get_llm() -> LLMClient:
    """The provider the parser uses. Dummy until an AI provider is chosen."""
    return DummyLLM()


# --------------------------------------------------------------------------
# Dummy provider
# --------------------------------------------------------------------------

# Written unit → key `normalise.to_si` understands. Longest spellings first so
# "m3" wins over "m" and "sq ft" over "ft".
_UNIT_WORDS: list[tuple[str, str]] = [
    (r"sq\.?\s?ft|sqft|square\s?feet", "sqft"),
    (r"sq\.?\s?m|sqm|square\s?met(?:er|re)s?|m2|m²", "m2"),
    (r"m3|m³|cum|cubic\s?met(?:er|re)s?", "m3"),
    (r"cft|cubic\s?feet", "cft"),
    (r"kgs?|kilos?|kilograms?", "kg"),
    (r"tonnes?|tons?", "tonne"),
    (r"quintals?", "quintal"),
    (r"bags?|sacks?|säcke|saecke|bori|boriyan|katta|kattas", "bag"),
    (r"pcs|pieces?|nos|units?", "pcs"),
    (r"litres?|liters?|l", "l"),
    (r"feet|ft", "ft"),
    (r"met(?:er|re)s?|m", "m"),
]
_NUM = r"(\d+(?:[.,]\d+)?)"
_QUANTITY = re.compile(
    _NUM + r"\s*(" + "|".join(p for p, _ in _UNIT_WORDS) + r")(?![\w²³])",
    re.IGNORECASE,
)
# A standalone number that is not a dimension: not "12 mm", not part of
# "230x110", and not the "12" of a comma decimal like "12,5 mm".
_BARE_NUMBER = re.compile(r"(?<![\w.,])" + _NUM + r"(?![\w.]|,\d|\s*(?:mm|x|×))", re.IGNORECASE)
_DIMENSIONS = re.compile(
    _NUM + r"\s*[x×*]\s*" + _NUM + r"(?:\s*[x×*]\s*" + _NUM + r")?", re.IGNORECASE
)
_MM = re.compile(_NUM + r"\s*mm\b", re.IGNORECASE)

_CONDITION_WORDS: list[tuple[str, Condition]] = [
    (r"salvage|salvaged|demolition|reclaimed", Condition.SALVAGE),
    (r"used|second[\s-]?hand|old", Condition.USED),
    (r"brand[\s-]?new|unused|sealed|new", Condition.NEW),
]


def _number(text: str) -> float:
    value = float(text.replace(",", "."))
    return int(value) if value.is_integer() else value


def _unit_key(written: str) -> str:
    for pattern, key in _UNIT_WORDS:
        if re.fullmatch(pattern, written, re.IGNORECASE):
            return key
    return written.lower()


def _category(key: str, country: str) -> TaxonomyCategory | None:
    for cat in taxonomy_for_country(country).categories:
        if cat.key == key:
            return cat
    return None


class DummyLLM:
    """Rule-based stand-in for a model.

    - category: best lexical match (`suggest_categories`)
    - quantity: first "<number> <unit>" whose SI unit is the category's,
      else the first one found, else a bare number in the category's unit
    - attributes: enum values named in the text, "230x110x75" dimensions,
      a single "<n> mm" for a category with one mm attribute, boolean words
    - condition: keywords, default surplus
    - confidence: category similarity, halved without a quantity, capped
      below the review threshold
    """

    def extract(
        self, text: str, *, country: str, system_prompt: str = "", problems: list[str] = ()
    ) -> ParsedItem:
        suggestions = suggest_categories(text, country=country, k=1, min_score=DUMMY_MIN_SIMILARITY)
        if not suggestions:
            return ParsedItem(
                category="unknown",
                quantity_value=0,
                quantity_unit=Unit.PCS,
                description=text.strip()[:2000] or None,
                confidence=0.0,
            )
        key, similarity = suggestions[0]
        cat = _category(key, country)

        value, unit, used_spans, found = self._quantity(text, cat)
        attributes = self._attributes(text, cat, used_spans)
        confidence = similarity * (1.0 if found else 0.5)

        return ParsedItem(
            category=key,
            quantity_value=value,
            quantity_unit=unit,
            attributes=attributes,
            condition=self._condition(text),
            description=text.strip()[:2000] or None,
            confidence=round(min(DUMMY_MAX_CONFIDENCE, confidence), 2),
        )

    @staticmethod
    def _quantity(text: str, cat: TaxonomyCategory):
        """→ (value, unit, spans used, found?)"""
        candidates = []
        for m in _QUANTITY.finditer(text):
            try:
                q = to_si(_number(m.group(1)), _unit_key(m.group(2)))
            except ValueError:
                continue
            candidates.append((q, m.span()))
        for q, span in candidates:
            if q.unit == cat.unit:
                return q.value, q.unit, [span], True
        if candidates:
            q, span = candidates[0]
            return q.value, q.unit, [span], True

        dims = [m.span() for m in _DIMENSIONS.finditer(text)]
        for m in _BARE_NUMBER.finditer(text):
            if any(a <= m.start() < b for a, b in dims):
                continue
            window = text[max(0, m.start() - 8) : m.end() + 8]
            if _GRADE_WORDS.search(window):
                continue
            return _number(m.group(1)), cat.unit, [m.span()], True
        return 0, cat.unit, [], False

    @staticmethod
    def _attributes(text: str, cat: TaxonomyCategory, used_spans) -> dict:
        out: dict = {}
        specs = {a.key: a for a in cat.attributes}

        def free(span) -> bool:
            return not any(a < span[1] and span[0] < b for a, b in used_spans)

        # Enum values the text names, e.g. "Fe500", "OPC 53", "zone II".
        for spec in specs.values():
            if spec.type != "enum":
                continue
            for option in spec.enum_values:
                pattern = r"(?<![\w.])" + re.escape(option) + r"(?![\w.])"
                m = re.search(pattern, text, re.IGNORECASE)
                if m and free(m.span()):
                    out[spec.key] = option
                    break

        # "230x110x75" → length, width, height
        dims = _DIMENSIONS.search(text)
        if dims:
            for key, raw in zip(("length_mm", "width_mm", "height_mm"), dims.groups(), strict=True):
                if raw is not None and key in specs:
                    out[key] = _number(raw)

        # A single "<n> mm" when the category has exactly one free mm attribute.
        mm_keys = [k for k, s in specs.items() if k.endswith("_mm") and s.type == "number"]
        open_mm = [k for k in mm_keys if k not in out]
        mm = _MM.search(text)
        if mm and len(open_mm) == 1 and not dims:
            out[open_mm[0]] = _number(mm.group(1))

        # Booleans named in the text: "washed", "unwashed", "treated" …
        for spec in specs.values():
            if spec.type != "boolean":
                continue
            word = spec.key.replace("_", " ")
            if re.search(rf"\b(?:un|not\s){re.escape(word)}\b", text, re.IGNORECASE):
                out[spec.key] = False
            elif re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE):
                out[spec.key] = True

        return out

    @staticmethod
    def _condition(text: str) -> Condition:
        for pattern, condition in _CONDITION_WORDS:
            if re.search(rf"\b(?:{pattern})\b", text, re.IGNORECASE):
                return condition
        return Condition.SURPLUS
