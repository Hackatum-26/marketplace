"""Matcher fixtures — B2 fills these in. Unit tests on fixtures are mandatory."""

import pytest

from app.matching.scoring import haversine_m


def test_haversine_mumbai_distance():
    # Colaba -> Bandra, roughly 17 km
    d = haversine_m(18.9067, 72.8147, 19.0596, 72.8295)
    assert 15_000 < d < 20_000


def test_haversine_zero():
    assert haversine_m(19.0, 72.8, 19.0, 72.8) == 0


@pytest.mark.skip(reason="B2: implement passes_hard_constraints")
def test_rejects_offer_outside_radius():
    raise NotImplementedError


@pytest.mark.skip(reason="B2: implement score_offer")
def test_closer_offer_scores_higher():
    raise NotImplementedError


@pytest.mark.skip(reason="B2: implement score_offer")
def test_every_score_has_at_least_one_reason():
    raise NotImplementedError
