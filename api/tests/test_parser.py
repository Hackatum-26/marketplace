"""Intake parser tests. The Claude client is faked, so no API key is needed."""

from types import SimpleNamespace

import pytest

from app.intake import parser
from app.intake.parser import (
    ParsedItem,
    parse_text_validated,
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
    assert spec.taxonomy_version == "1.0.0"


# --------------------------------------------------------------------------
# parse_text_validated with a fake client
# --------------------------------------------------------------------------


class FakeClient:
    def __init__(self, outputs: list[ParsedItem]):
        self._outputs = list(outputs)
        self.calls: list[dict] = []
        self.messages = SimpleNamespace(parse=self._parse)

    def _parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(parsed_output=self._outputs.pop(0))


@pytest.fixture
def fake(monkeypatch):
    def install(*outputs: ParsedItem) -> FakeClient:
        client = FakeClient(list(outputs))
        monkeypatch.setattr(parser, "_client", lambda: client)
        return client

    return install


def test_prompt_carries_country_taxonomy(fake):
    client = fake(_item())
    parse_text_validated("10 bags OPC 53", country="IN")
    system = client.calls[0]["system"]
    assert "cement.opc" in system
    assert "bis_class" in system  # IN-only attribute is offered
    assert "din_strength_class" not in system  # DE-only is not
    assert client.calls[0]["output_format"] is ParsedItem


def test_valid_first_answer_needs_no_retry(fake):
    client = fake(_item())
    result = parse_text_validated("10 bags OPC 53", country="IN")
    assert result.problems == [] and result.attempts == 1
    assert len(client.calls) == 1
    assert not result.needs_review


def test_invalid_answer_is_retried_with_problems(fake):
    client = fake(_item(category="cement"), _item())
    result = parse_text_validated("10 bags OPC 53", country="IN")
    assert result.problems == [] and result.attempts == 2
    retry_text = client.calls[1]["messages"][0]["content"]
    assert "unknown_category" in retry_text


def test_still_invalid_after_retry_is_flagged(fake):
    fake(_item(category="cement"), _item(category="cement"))
    result = parse_text_validated("something", country="IN")
    assert result.problems
    assert result.needs_review


def test_low_confidence_needs_review(fake):
    fake(_item(confidence=0.4))
    assert parse_text_validated("maybe cement?", country="IN").needs_review


# --------------------------------------------------------------------------
# Cleanup and suggestions in the pipeline
# --------------------------------------------------------------------------


def test_unknown_category_problem_suggests_closest():
    [problem] = validate_against_taxonomy(_item(category="tmt bars"), country="IN")
    assert "closest: steel.rebar" in problem


def test_cleanup_saves_a_retry(fake):
    messy = _item(
        category="steel.rebar",
        attributes={"Diameter MM": "12 mm", "grade": "fe500"},
    )
    client = fake(messy)
    result = parse_text_validated("12mm TMT fe500, 800 kg", country="IN")
    assert result.problems == [] and len(client.calls) == 1
    assert result.parsed.attributes == {"diameter_mm": 12, "grade": "Fe500"}


def test_retry_prompt_carries_suggestions(fake):
    client = fake(
        _item(category="sariya"), _item(category="steel.rebar", attributes={"diameter_mm": 12})
    )
    result = parse_text_validated("sariya 12mm", country="IN")
    assert result.attempts == 2
    assert "closest: steel.rebar" in client.calls[1]["messages"][0]["content"]


# --------------------------------------------------------------------------
# Photos are attached, never parsed
# --------------------------------------------------------------------------


def test_photos_are_attached_unchanged():
    urls = ["https://cdn.example/a.jpg", "https://cdn.example/b.jpg"]
    spec = to_item_spec(_item(), country="IN", photo_urls=urls)
    assert spec.photo_urls == urls
    assert spec.source == "text_parse"
    assert to_item_spec(_item(), country="IN").photo_urls == []


def test_model_only_ever_receives_text(fake):
    client = fake(_item(category="cement"), _item())
    parse_text_validated("10 bags OPC 53", country="IN")
    for call in client.calls:
        assert isinstance(call["messages"][0]["content"], str)
