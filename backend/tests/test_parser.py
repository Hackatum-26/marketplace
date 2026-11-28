"""Intake parser tests. No AI provider is involved: the pipeline is tested
with a scripted fake LLMClient, and the default DummyLLM is tested directly."""

import pytest

from app.intake.llm import DummyLLM, get_llm
from app.intake.parser import (
    ParsedItem,
    parse_text_validated,
    system_prompt,
    to_item_spec,
    validate_against_taxonomy,
)
from app.schemas import SpecSource, Unit


def _item(**overrides) -> ParsedItem:
    base = dict(
        category="cement.opc",
        quantity_value=500,
        quantity_unit=Unit.KG,
        attributes={"grade": "53"},
        confidence=0.9,
    )
    return ParsedItem(**(base | overrides))


# --------------------------------------------------------------------------
# validate_against_taxonomy
# --------------------------------------------------------------------------


def test_valid_item_has_no_problems():
    assert validate_against_taxonomy(_item(), country="IN") == []


def test_unknown_category():
    [problem] = validate_against_taxonomy(_item(category="cement"), country="IN")
    assert problem.startswith("unknown_category")


def test_unit_mismatch():
    problems = validate_against_taxonomy(_item(quantity_unit=Unit.M3), country="IN")
    assert any(p.startswith("unit_mismatch") for p in problems)


def test_missing_required_attribute():
    # cement.opc requires `grade` in India
    problems = validate_against_taxonomy(_item(attributes={}), country="IN")
    assert any(p.startswith("missing_required") for p in problems)


def test_country_scoped_attributes():
    # `grade` is an India-only attribute; in Germany it is unknown
    problems = validate_against_taxonomy(_item(), country="DE")
    assert any(p.startswith("unknown_attribute") for p in problems)


def test_bad_enum_value():
    problems = validate_against_taxonomy(_item(attributes={"grade": "99"}), country="IN")
    assert any(p.startswith("bad_enum") for p in problems)


def test_numeric_enum_value_is_accepted():
    assert validate_against_taxonomy(_item(attributes={"grade": 53.0}), country="IN") == []


def test_bad_number_and_boolean_types():
    rebar = _item(category="steel.rebar", attributes={"diameter_mm": "twelve"})
    assert any(p.startswith("bad_type") for p in validate_against_taxonomy(rebar, country="IN"))
    sand = _item(category="aggregate.sand", quantity_unit=Unit.M3, attributes={"washed": "yes"})
    assert any(p.startswith("bad_type") for p in validate_against_taxonomy(sand, country="IN"))


# --------------------------------------------------------------------------
# to_item_spec
# --------------------------------------------------------------------------


def test_to_item_spec_keeps_condition_and_canonicalises_enums():
    spec = to_item_spec(
        _item(attributes={"grade": 53.0}, condition="used"),
        country="IN",
        source=SpecSource.TEXT_PARSE,
    )
    assert spec.condition == "used"
    assert spec.attributes["grade"] == "53"
    assert spec.country_code == "IN"
    assert spec.taxonomy_version == "1.1.0"


# --------------------------------------------------------------------------
# parse_text_validated with a fake client
# --------------------------------------------------------------------------


class FakeLLM:
    """Scripted LLMClient: returns the given answers in order, records calls."""

    def __init__(self, *outputs: ParsedItem):
        self._outputs = list(outputs)
        self.calls: list[dict] = []

    def extract(self, text, *, country, system_prompt, problems):
        self.calls.append(
            {"text": text, "country": country, "system": system_prompt, "problems": problems}
        )
        return self._outputs.pop(0)


def test_prompt_carries_country_taxonomy():
    prompt = system_prompt("IN")
    assert "cement.opc" in prompt
    assert "bis_class" in prompt  # IN-only attribute is offered
    assert "din_strength_class" not in prompt  # DE-only is not


def test_provider_receives_prompt_and_text():
    llm = FakeLLM(_item())
    parse_text_validated("10 bags OPC 53", country="IN", llm=llm)
    [call] = llm.calls
    assert call["text"] == "10 bags OPC 53"
    assert call["system"] == system_prompt("IN")
    assert call["problems"] == []


def test_valid_first_answer_needs_no_retry():
    llm = FakeLLM(_item())
    result = parse_text_validated("10 bags OPC 53", country="IN", llm=llm)
    assert result.problems == [] and result.attempts == 1
    assert len(llm.calls) == 1
    assert not result.needs_review


def test_invalid_answer_is_retried_with_problems():
    llm = FakeLLM(_item(category="cement"), _item())
    result = parse_text_validated("10 bags OPC 53", country="IN", llm=llm)
    assert result.problems == [] and result.attempts == 2
    assert llm.calls[1]["text"] == "10 bags OPC 53"  # original text, unchanged
    assert any(p.startswith("unknown_category") for p in llm.calls[1]["problems"])


def test_still_invalid_after_retry_is_flagged():
    llm = FakeLLM(_item(category="cement"), _item(category="cement"))
    result = parse_text_validated("something", country="IN", llm=llm)
    assert result.problems
    assert result.needs_review


def test_low_confidence_needs_review():
    llm = FakeLLM(_item(confidence=0.4))
    assert parse_text_validated("maybe cement?", country="IN", llm=llm).needs_review


# --------------------------------------------------------------------------
# Cleanup and suggestions in the pipeline
# --------------------------------------------------------------------------


def test_unknown_category_problem_suggests_closest():
    [problem] = validate_against_taxonomy(_item(category="tmt bars"), country="IN")
    assert "closest: steel.rebar" in problem


def test_cleanup_saves_a_retry():
    messy = _item(
        category="steel.rebar",
        attributes={"Diameter MM": "12 mm", "grade": "fe500"},
    )
    llm = FakeLLM(messy)
    result = parse_text_validated("12mm TMT fe500, 800 kg", country="IN", llm=llm)
    assert result.problems == [] and len(llm.calls) == 1
    assert result.parsed.attributes == {"diameter_mm": 12, "grade": "Fe500"}


def test_retry_carries_suggestions():
    llm = FakeLLM(
        _item(category="sariya"), _item(category="steel.rebar", attributes={"diameter_mm": 12})
    )
    result = parse_text_validated("sariya 12mm", country="IN", llm=llm)
    assert result.attempts == 2
    assert "closest: steel.rebar" in llm.calls[1]["problems"][0]


# --------------------------------------------------------------------------
# Photos are attached, never parsed
# --------------------------------------------------------------------------


def test_photos_are_attached_unchanged():
    urls = ["https://cdn.example/a.jpg", "https://cdn.example/b.jpg"]
    spec = to_item_spec(_item(), country="IN", photo_urls=urls)
    assert spec.photo_urls == urls
    assert spec.source == "text_parse"
    assert to_item_spec(_item(), country="IN").photo_urls == []


def test_provider_only_ever_receives_text():
    llm = FakeLLM(_item(category="cement"), _item())
    parse_text_validated("10 bags OPC 53", country="IN", llm=llm)
    assert all(isinstance(c["text"], str) for c in llm.calls)


# --------------------------------------------------------------------------
# Default provider: the dummy
# --------------------------------------------------------------------------


def test_default_provider_is_the_dummy():
    assert isinstance(get_llm(), DummyLLM)


def test_pipeline_runs_with_no_provider_configured():
    result = parse_text_validated("800 kg TMT sariya 12mm Fe500", country="IN")
    assert result.problems == []
    assert result.parsed.category == "steel.rebar"
    assert result.needs_review  # dummy output is always confirmed by a human


@pytest.mark.parametrize(
    "text, category, value, unit, attributes",
    [
        ("20 bags OPC 53 cement", "cement.opc", 1000, "kg", {"grade": "53"}),
        (
            "800 kg TMT sariya 12mm Fe500",
            "steel.rebar",
            800,
            "kg",
            {"grade": "Fe500", "diameter_mm": 12},
        ),
        (
            "3000 red bricks 230x110x75 class 7.5",
            "brick.clay.solid",
            3000,
            "pcs",
            {"bis_class": "7.5", "length_mm": 230, "width_mm": 110, "height_mm": 75},
        ),
        (
            "6 cum river sand zone II washed",
            "aggregate.sand",
            6,
            "m3",
            {"zone": "II", "washed": True},
        ),
        (
            "120 sqm GI roofing sheet 0.5 mm",
            "roofing.sheet.metal",
            120,
            "m2",
            {"thickness_mm": 0.5},
        ),
        ("wooden planks 40 m untreated", "timber.plank", 40, "m", {"treated": False}),
        ("cement 53 grade", "cement.opc", 0, "kg", {"grade": "53"}),
    ],
)
def test_dummy_extracts(text, category, value, unit, attributes):
    out = DummyLLM().extract(text, country="IN", system_prompt="", problems=[])
    assert out.category == category
    assert out.quantity_value == pytest.approx(value, rel=1e-3)
    assert out.quantity_unit == unit
    assert out.attributes == attributes


def test_dummy_converts_units():
    out = DummyLLM().extract(
        "used ceramic floor tiles 200 sqft", country="IN", system_prompt="", problems=[]
    )
    assert out.quantity_value == pytest.approx(18.58, abs=0.01)
    assert out.condition == "used"


def test_dummy_reports_unknown_instead_of_guessing():
    out = DummyLLM().extract("some random stuff", country="IN", system_prompt="", problems=[])
    assert out.category == "unknown" and out.confidence == 0


def test_dummy_confidence_is_capped_below_review_threshold():
    out = DummyLLM().extract("20 bags OPC 53 cement", country="IN", system_prompt="", problems=[])
    assert out.confidence < 0.8
