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


# Taxonomy 1.1.0: the rest of a basic house bill of materials.
@pytest.mark.parametrize(
    "text, country, expected",
    [
        ("10 bags dry mortar", "IN", "mortar.dry_mix"),
        ("2 cum gravel 20mm", "IN", "aggregate.gravel"),
        ("plywood 18mm 30 sqm", "IN", "timber.plywood"),
        ("100 m PVC pipe 110mm", "IN", "pipe.pvc"),
        ("200 m copper wire", "IN", "wire.electrical"),
        ("3 wooden doors", "IN", "door.wooden"),
        ("Fenster doppelt verglast", "DE", "window.frame"),
        ("Dachziegel 500 Stück", "DE", "roofing.tile.clay"),
        ("Mineralwolle 100mm", "DE", "insulation.mineral_wool"),
        ("Gipskarton 12,5 mm", "DE", "board.gypsum"),
        ("20 l wall paint", "IN", "paint.emulsion"),
        ("Baustahlmatte 30 m2", "DE", "steel.mesh"),
        ("timber beam 6 m", "IN", "timber.beam"),
        ("wooden planks 40 m", "IN", "timber.plank"),
    ],
)
def test_new_categories_are_found(text, country, expected):
    assert suggest_categories(text, country=country)[0][0] == expected


def test_every_category_has_synonyms_and_a_label():
    import json

    from app.config import CONTRACT_DIR

    en = json.loads((CONTRACT_DIR.parent / "web" / "src" / "i18n" / "en.json").read_text("utf-8"))
    for key in category_keys("IN") | category_keys("DE"):
        assert CATEGORY_SYNONYMS.get(key), f"{key} has no synonyms"
        assert f"taxonomy.{key}" in en, f"{key} has no English label"
