"""Pydantic mirror of contract/openapi.yaml.

This module and the OpenAPI file must stay in lockstep. The contract is
frozen at 16:30 — a change here is a change Team A has to hear about.
"""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class Unit(StrEnum):
    M2 = "m2"
    M3 = "m3"
    KG = "kg"
    M = "m"
    PCS = "pcs"
    L = "l"


class Condition(StrEnum):
    NEW = "new"
    SURPLUS = "surplus"
    USED = "used"
    SALVAGE = "salvage"


class SpecSource(StrEnum):
    MANUAL = "manual"
    TEXT_PARSE = "text_parse"
    PHOTO_PARSE = "photo_parse"


class RequirementStatus(StrEnum):
    OPEN = "open"
    PARTIALLY_MATCHED = "partially_matched"
    FULFILLED = "fulfilled"
    CANCELLED = "cancelled"


class OfferStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    RESERVED = "reserved"
    CLOSED = "closed"
    EXPIRED = "expired"


class MatchStatus(StrEnum):
    PROPOSED = "proposed"
    RESERVED = "reserved"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    EXPIRED = "expired"


class Quantity(BaseModel):
    value: float = Field(ge=0)
    unit: Unit


class Money(BaseModel):
    """Integer minor units only. A float here is a bug."""

    amount_minor: int
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class GeoPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class ItemSpec(BaseModel):
    id: UUID
    taxonomy_version: str
    category: str
    attributes: dict[str, Any] = Field(default_factory=dict)
    quantity: Quantity
    condition: Condition = Condition.SURPLUS
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    description: str | None = Field(default=None, max_length=2000)
    photo_urls: list[str] = Field(default_factory=list)
    source: SpecSource = SpecSource.MANUAL
    confidence: float | None = Field(default=None, ge=0, le=1)


class MaterialRequirement(BaseModel):
    id: UUID
    org_id: UUID
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    project_id: UUID | None = None
    item_spec: ItemSpec
    quantity_required: Quantity
    quantity_fulfilled: Quantity | None = None
    needed_by: datetime | None = None
    priority: int = Field(default=1, ge=0, le=3)
    location: GeoPoint | None = None
    max_price: Money | None = None
    status: RequirementStatus = RequirementStatus.OPEN
    created_at: datetime | None = None
    updated_at: datetime | None = None


class Offer(BaseModel):
    id: UUID
    org_id: UUID
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    item_spec: ItemSpec
    quantity_available: Quantity
    quantity_reserved: Quantity | None = None
    price: Money | None = None
    pickup_location: GeoPoint
    available_from: datetime | None = None
    available_until: datetime | None = None
    status: OfferStatus = OfferStatus.ACTIVE
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MatchReason(BaseModel):
    """i18n key plus params — never a rendered sentence.

    Both apps render `match.reason.<code>` with `params`, so reasons survive
    translation without the API knowing any locale.
    """

    code: str
    params: dict[str, Any] = Field(default_factory=dict)
    weight: float | None = None


class Match(BaseModel):
    id: UUID
    requirement_id: UUID
    offer_id: UUID
    offer: Offer | None = None
    score: float = Field(ge=0, le=1)
    distance_m: int | None = None
    reasons: list[MatchReason] = Field(default_factory=list)
    quantity_matched: Quantity
    status: MatchStatus = MatchStatus.PROPOSED
    expires_at: datetime | None = None
    created_at: datetime | None = None


class ApiError(BaseModel):
    code: str
    message: str
    i18n_key: str | None = None
    details: dict[str, Any] | None = None


class BatchItemResult(BaseModel):
    id: UUID
    status: str
    error: ApiError | None = None


class RequirementsBatchRequest(BaseModel):
    requirements: list[MaterialRequirement] = Field(min_length=1, max_length=500)


class RequirementsBatchResponse(BaseModel):
    results: list[BatchItemResult]


class MatchListResponse(BaseModel):
    matches: list[Match]


# -- web app (additive to the frozen contract) -------------------------------


class OfferListResponse(BaseModel):
    offers: list[Offer]


class RequirementListResponse(BaseModel):
    requirements: list[MaterialRequirement]


class Me(BaseModel):
    org_id: UUID
    role: str
    country_code: str | None = None
    org_name: str | None = None
    email: str | None = None
    anonymous: bool


class ClientConfig(BaseModel):
    """Public values the browser needs to sign in. Both are safe to expose:
    the publishable key is designed for browsers and RLS applies to it."""

    supabase_url: str
    supabase_publishable_key: str


class ReserveRequest(BaseModel):
    quantity: Quantity
    note: str | None = Field(default=None, max_length=500)


class ChangeEvent(BaseModel):
    cursor: str
    entity: str
    entity_id: UUID
    op: str
    occurred_at: datetime
    payload: dict[str, Any] | None = None


class ChangesPage(BaseModel):
    changes: list[ChangeEvent]
    next_cursor: str
    has_more: bool


class HouseTemplate(BaseModel):
    key: str
    label_key: str
    floor_area_m2: float | None = None
    rooms: int | None = None


class RegionConfig(BaseModel):
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    units: str
    languages: list[str]
    default_locale: str
    timezone: str
    standards_provider: str
    house_templates: list[HouseTemplate] = Field(default_factory=list)
    receipt_template: str | None = None
    match_radius_m: int = Field(ge=0)
    taxonomy_version: str


class TaxonomyAttribute(BaseModel):
    key: str
    type: str
    unit: str | None = None
    enum_values: list[str] = Field(default_factory=list)
    countries: list[str] | None = None
    required: bool = False


class TaxonomyCategory(BaseModel):
    key: str
    label_key: str
    unit: Unit
    parent: str | None = None
    attributes: list[TaxonomyAttribute] = Field(default_factory=list)


class Taxonomy(BaseModel):
    version: str
    categories: list[TaxonomyCategory]
