import pytest

from app.contract_store import category_keys
from app.intake.embeddings import CATEGORY_SYNONYMS, cosine, embed, suggest_categories


def test_embedding_is_unit_length():
    v = embed("TMT bars")
    assert sum(x * x for x in v.values()) == pytest.approx(1.0)


def test_identical_text_has_similarity_one():
    assert cosine(embed("river sand"), embed("River  Sand!")) == pytest.approx(1.0)


def test_empty_text_has_empty_vector():
    assert embed("  !!  ") == {}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("TMT bars 12mm", "steel.rebar"),
        ("sariya", "steel.rebar"),
        ("20 bags opc cement", "cement.opc"),
        ("red bricks", "brick.clay.solid"),
        ("GI tin sheet", "roofing.sheet.metal"),
        ("river sand 6 cum", "aggregate.sand"),
        ("ceramic floor tiles", "tile.floor.ceramic"),
        ("hollow concrete blocks", "block.concrete.hollow"),
        ("wooden planks", "timber.plank"),
        ("Ziegel", "brick.clay.solid"),
    ],
)
def test_top_suggestion(text, expected):
    assert suggest_categories(text, country="IN")[0][0] == expected


def test_unrelated_text_gets_no_suggestion():
    assert suggest_categories("xyz qqq", country="IN") == []


def test_suggestions_are_sorted_and_limited():
    out = suggest_categories("cement block", country="IN", k=2)
    assert len(out) <= 2
    assert [s for _, s in out] == sorted((s for _, s in out), reverse=True)


def test_synonyms_only_name_real_categories():
    assert set(CATEGORY_SYNONYMS) <= category_keys("IN")
