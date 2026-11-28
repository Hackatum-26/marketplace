"""Loads the versioned taxonomy and per-country region config from contract/.

Region config is data, not branches — nothing outside this module should
look at country_code to decide behaviour.
"""

import json
from functools import lru_cache

from fastapi import HTTPException, status

from app.config import CONTRACT_DIR
from app.schemas import RegionConfig, Taxonomy


@lru_cache
def load_region(country: str) -> RegionConfig:
    path = CONTRACT_DIR / "regions" / f"{country.upper()}.json"
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no region config for country '{country}'",
        )
    return RegionConfig.model_validate_json(path.read_text(encoding="utf-8"))


@lru_cache
def load_taxonomy(version: str) -> Taxonomy:
    path = CONTRACT_DIR / "taxonomy" / f"taxonomy.v{version.split('.')[0]}.json"
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no taxonomy for version '{version}'",
        )
    return Taxonomy.model_validate_json(path.read_text(encoding="utf-8"))


@lru_cache
def taxonomy_for_country(country: str) -> Taxonomy:
    """Taxonomy at the version the region pins, filtered to that country.

    An attribute with no `countries` list is global; one with a list applies
    only to the countries it names.
    """
    region = load_region(country)
    full = load_taxonomy(region.taxonomy_version)
    code = country.upper()

    categories = []
    for cat in full.categories:
        scoped = cat.model_copy(
            update={
                "attributes": [
                    a for a in cat.attributes if a.countries is None or code in a.countries
                ]
            }
        )
        categories.append(scoped)

    return Taxonomy(version=full.version, categories=categories)


def category_keys(country: str) -> set[str]:
    return {c.key for c in taxonomy_for_country(country).categories}


def load_fixture(name: str) -> list[dict]:
    """Read a JSON fixture list from contract/fixtures/."""
    path = CONTRACT_DIR / "fixtures" / f"{name}.json"
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))
