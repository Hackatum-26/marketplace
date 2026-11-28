"""One validator for every item that enters the marketplace — B2 (decision D12).

Used by the intake parser, `POST /v1/requirements:batch` and `POST /v1/offers`,
so a listing or a need that the matcher cannot place is rejected with a reason
instead of silently never matching.

Before validation, attributes are cleaned (`normalise.clean_attributes`):
"fe500" → "Fe500", "12 mm" → 12, "yes" → true. What is stored is the cleaned
form.

Missing required attributes do not reject anything: a requirement may leave
them out (a charity can ask for "any brick"), and so may an offer, because the
dealer form can submit a hand-picked category with no attributes. For offers
they are reported by `offer_warnings` instead. Unknown attributes, wrong
types, bad enum values and the wrong unit are rejected for both.
"""

from fastapi import HTTPException

from app.contract_store import taxonomy_for_country
from app.intake.embeddings import suggest_categories
from app.normalise import canonical_enum, clean_attributes
from app.schemas import ApiError, ItemSpec, MaterialRequirement, Offer, TaxonomyCategory, Unit


def _category(key: str, country: str) -> TaxonomyCategory | None:
    for cat in taxonomy_for_country(country).categories:
        if cat.key == key:
            return cat
    return None


def spec_problems(
    category: str,
    unit: Unit,
    attributes: dict,
    *,
    country: str,
    require_attributes: bool = True,
) -> list[str]:
    """Problems as "code: detail" strings; empty means valid."""
    try:
        cat = _category(category, country)
    except HTTPException:
        return [f"unknown_country: no region config for '{country}'"]
    if cat is None:
        problem = f"unknown_category: '{category}' is not in the {country.upper()} taxonomy"
        closest = suggest_categories(category, country=country)
        if closest:
            problem += "; closest: " + ", ".join(key for key, _ in closest)
        return [problem]

    problems: list[str] = []
    if unit != cat.unit:
        problems.append(f"unit_mismatch: {cat.key} is measured in {cat.unit}, got {unit}")

    specs = {a.key: a for a in cat.attributes}
    for key in attributes:
        if key not in specs:
            problems.append(f"unknown_attribute: '{key}' is not an attribute of {cat.key}")
    if require_attributes:
        for spec in specs.values():
            if spec.required and spec.key not in attributes:
                problems.append(f"missing_required: {cat.key} needs '{spec.key}'")

    for key, value in attributes.items():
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


def _clean_spec(spec: ItemSpec, country: str) -> ItemSpec:
    try:
        attributes = clean_attributes(spec.attributes, category=spec.category, country=country)
    except HTTPException:  # unknown country: validation reports it
        return spec
    return spec.model_copy(update={"attributes": attributes})


def _country_problems(outer: str, spec: ItemSpec) -> list[str]:
    if spec.country_code != outer:
        return [f"country_mismatch: item_spec is {spec.country_code}, the record is {outer}"]
    return []


def clean_requirement(req: MaterialRequirement) -> MaterialRequirement:
    return req.model_copy(update={"item_spec": _clean_spec(req.item_spec, req.country_code)})


def requirement_problems(req: MaterialRequirement) -> list[str]:
    spec = req.item_spec
    return _country_problems(req.country_code, spec) + spec_problems(
        spec.category,
        req.quantity_required.unit,
        spec.attributes,
        country=req.country_code,
        require_attributes=False,
    )


def clean_offer(offer: Offer) -> Offer:
    return offer.model_copy(update={"item_spec": _clean_spec(offer.item_spec, offer.country_code)})


def offer_problems(offer: Offer) -> list[str]:
    """Errors that reject an offer. Missing required attributes are not among
    them (see `offer_warnings`): the dealer form can submit an offer with a
    hand-picked category and no attributes, and the matcher treats an
    attribute the offer does not state as no conflict."""
    spec = offer.item_spec
    return _country_problems(offer.country_code, spec) + spec_problems(
        spec.category,
        offer.quantity_available.unit,
        spec.attributes,
        country=offer.country_code,
        require_attributes=False,
    )


def offer_warnings(offer: Offer) -> list[str]:
    """What would make the listing better but does not block it: required
    attributes the offer leaves out (the web form can prompt for them)."""
    spec = offer.item_spec
    full = spec_problems(
        spec.category,
        offer.quantity_available.unit,
        spec.attributes,
        country=offer.country_code,
        require_attributes=True,
    )
    return [p for p in full if p.startswith("missing_required")]


def split_problem(text: str) -> dict:
    code, _, detail = text.partition(": ")
    return {"code": code, "detail": detail or code}


def invalid_item_error(problems: list[str]) -> ApiError:
    """The error a rejected requirement carries in its BatchItemResult."""
    return ApiError(
        code="invalid_item_spec",
        message="; ".join(problems),
        i18n_key="error.invalid_item_spec",
        details={"problems": [split_problem(p) for p in problems]},
    )
