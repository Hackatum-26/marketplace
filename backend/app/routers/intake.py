"""Listing text → ItemSpec draft, for the web forms. Not part of the frozen
Team A contract: an addition the web app uses before POST /v1/offers or
POST /v1/requirements:batch.

Nothing is stored. The draft comes back with its problems and suggested
categories so the form can ask the user to fix it; only what the user then
submits is validated and saved by the existing endpoints.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth import Principal, require_role
from app.contract_store import load_region
from app.intake.embeddings import suggest_categories
from app.intake.parser import parse_text_validated, to_item_spec
from app.schemas import ItemSpec

router = APIRouter()

Member = Annotated[Principal, Depends(require_role("dealer", "charity"))]


class ParseRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    photo_urls: list[str] = Field(default_factory=list, max_length=10)


class ParseProblem(BaseModel):
    """`code` is stable (unknown_category, unit_mismatch, missing_required, …);
    `detail` is English text for the user."""

    code: str
    detail: str


class CategorySuggestion(BaseModel):
    category: str
    score: float = Field(ge=0, le=1)


class ParseResponse(BaseModel):
    # None when no taxonomy category fits: the user has to pick one.
    item_spec: ItemSpec | None
    problems: list[ParseProblem]
    # True when a human should check the draft before it is listed.
    needs_review: bool
    confidence: float = Field(ge=0, le=1)
    suggested_categories: list[CategorySuggestion]


def _problem(text: str) -> ParseProblem:
    code, _, detail = text.partition(": ")
    return ParseProblem(code=code, detail=detail or code)


@router.post("/intake:parse", response_model=ParseResponse)
def parse_listing(body: ParseRequest, principal: Member) -> ParseResponse:
    country = body.country_code
    load_region(country)  # 404 for a country without a region config

    result = parse_text_validated(body.text, country=country)
    problems = [_problem(p) for p in result.problems]
    known = not any(p.code == "unknown_category" for p in problems)

    return ParseResponse(
        item_spec=(
            to_item_spec(result.parsed, country=country, photo_urls=body.photo_urls)
            if known
            else None
        ),
        problems=problems,
        needs_review=result.needs_review,
        confidence=result.parsed.confidence,
        suggested_categories=[
            CategorySuggestion(category=key, score=min(1.0, score))
            for key, score in suggest_categories(body.text, country=country)
        ],
    )
