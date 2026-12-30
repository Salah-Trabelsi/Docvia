"""Doctor search tests using only fictional records and mocked HTTP."""

import asyncio

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.schemas import DoctorSearchFilters
from app.services.docvia_api_service import (
    DocviaApiService,
    DoctorBackendError,
    InvalidDoctorResponseError,
)
from app.tools import search_doctors


@pytest.fixture
def doctors():
    return [
        {
            "_id": "c" * 24,
            "slug": "cedar-example",
            "firstName": "Cedar",
            "lastName": "Example",
            "specialty": "Dermatology",
            "clinic": {"city": "Karlsruhe", "imageUrl": "https://images.example.test/clinic.jpg"},
            "pricePerHour": 70,
            "currency": "EUR",
            "ratingAverage": 4.8,
            "ratingCount": 45,
            "yearsOfExperience": 9,
            "languages": ["German", "English"],
            "imageUrl": "/images/doctors/cedar.png",
        },
        {
            "_id": "a" * 24,
            "slug": "aster-example",
            "firstName": "Aster",
            "lastName": "Example",
            "specialty": "Dermatology",
            "clinic": {"city": "Rastatt"},
            "pricePerHour": 55,
            "currency": "EUR",
            "ratingAverage": 4.6,
            "yearsOfExperience": 6,
            "languages": ["German"],
        },
        {
            "_id": "b" * 24,
            "slug": "birch-example",
            "firstName": "Birch",
            "lastName": "Example",
            "specialty": "Cardiology",
            "clinic": {"city": "Karlsruhe"},
            "pricePerHour": 95,
            "currency": "EUR",
            "ratingAverage": 4.9,
            "yearsOfExperience": 12,
            "languages": ["German", "English"],
        },
    ]


def make_service(handler):
    settings = Settings(
        _env_file=None,
        backend_api_base_url="https://backend.example.test/api",
        frontend_origin="https://frontend.example.test",
        connect_timeout_seconds=2,
        read_timeout_seconds=4,
    )

    def checked_handler(request):
        assert request.method == "GET"
        assert str(request.url) == "https://backend.example.test/api/doctors"
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        assert request.extensions["timeout"]["connect"] == 2
        assert request.extensions["timeout"]["read"] == 4
        return handler(request)

    return DocviaApiService(settings, transport=httpx.MockTransport(checked_handler))


def run_search(doctors, **filters):
    service = make_service(lambda request: httpx.Response(200, json=doctors))
    return asyncio.run(search_doctors(DoctorSearchFilters(**filters), service=service))


def test_specialty_and_city_filtering(doctors):
    result = run_search(doctors, specialty="Dermatology", city="Karlsruhe")
    assert result["total_matches"] == result["returned_count"] == 1
    doctor = result["doctors"][0]
    assert doctor["id"] == "c" * 24
    assert doctor["slug"] == "cedar-example"
    assert doctor["portrait_url"] == "https://frontend.example.test/images/doctors/cedar.png"
    assert doctor["clinic_image_url"] == "https://images.example.test/clinic.jpg"
    assert doctor["price_per_hour"] == 70
    assert doctor["currency"] == "EUR"
    assert doctor["review_count"] == 45
    assert result["demonstration_data"] is True
    assert "demonstration data" in result["notice"]


def test_combined_price_rating_experience_and_all_languages(doctors):
    result = run_search(
        doctors,
        max_price_per_hour=80,
        min_rating=4.7,
        min_years_of_experience=8,
        languages=["German", "English"],
        currency="EUR",
    )
    assert [doctor["slug"] for doctor in result["doctors"]] == ["cedar-example"]
    assert run_search(doctors, languages=["German", "French"])["total_matches"] == 0
    assert run_search(doctors, min_years_of_experience=10)["doctors"][0]["slug"] == "birch-example"


def test_case_and_whitespace_normalization(doctors):
    result = run_search(
        doctors,
        name="  CEDAR   example ",
        specialty=" DERMATOLOGY ",
        city=" karlsruhe ",
        languages=[" german ", "ENGLISH"],
    )
    assert result["returned_count"] == 1
    assert result["doctors"][0]["full_name"] == "Cedar Example"


def test_limit_applies_after_filtering_and_order_is_deterministic(doctors):
    result = run_search(doctors, specialty="Dermatology", limit=1)
    assert result["total_matches"] == 2
    assert result["returned_count"] == 1
    assert result["doctors"][0]["slug"] == "aster-example"
    assert run_search(list(reversed(doctors)), specialty="Dermatology", limit=1) == result


def test_no_matches_is_a_successful_empty_result(doctors):
    result = run_search(doctors, city="Fictional City")
    assert result["doctors"] == []
    assert result["total_matches"] == result["returned_count"] == 0
    assert run_search([])["doctors"] == []


def test_missing_optional_data_stays_null():
    doctor = {
        "_id": "d" * 24,
        "firstName": "Delta",
        "lastName": "Example",
        "specialty": "ENT",
    }
    result = run_search([doctor])["doctors"][0]
    for field in (
        "slug", "city", "price_per_hour", "currency", "rating", "review_count",
        "years_of_experience", "languages", "portrait_url", "clinic_image_url",
    ):
        assert result[field] is None
    assert run_search([doctor], max_price_per_hour=100)["total_matches"] == 0
    assert run_search([doctor], min_rating=0)["total_matches"] == 0


@pytest.mark.parametrize("status", [301, 401, 429, 500, 503])
def test_http_errors_are_not_empty_search_results(status):
    service = make_service(lambda request: httpx.Response(status, text="private upstream error"))
    with pytest.raises(DoctorBackendError, match="unavailable") as error:
        asyncio.run(search_doctors(service=service))
    assert "private upstream error" not in str(error.value)


@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ReadTimeout])
def test_backend_connection_and_timeout_errors(error_type):
    def handler(request):
        raise error_type("private transport details", request=request)

    with pytest.raises(DoctorBackendError, match="unavailable") as error:
        asyncio.run(search_doctors(service=make_service(handler)))
    assert "private transport details" not in str(error.value)


@pytest.mark.parametrize("payload", [
    {"doctors": []},
    [None],
    [{"_id": "not-an-object-id"}],
    [{"_id": "a" * 24, "firstName": "Aster", "lastName": "Example",
      "specialty": "ENT", "ratingAverage": 9}],
    [{"_id": "a" * 24, "firstName": "Aster", "lastName": "Example",
      "specialty": "ENT", "imageUrl": "javascript:alert(1)"}],
])
def test_invalid_upstream_schema(payload):
    service = make_service(lambda request: httpx.Response(200, json=payload))
    with pytest.raises(InvalidDoctorResponseError, match="invalid data"):
        asyncio.run(search_doctors(service=service))


def test_non_json_response():
    service = make_service(lambda request: httpx.Response(200, text="<html>Unavailable</html>"))
    with pytest.raises(InvalidDoctorResponseError):
        asyncio.run(search_doctors(service=service))


@pytest.mark.parametrize("filters", [
    {"limit": 0}, {"limit": 51}, {"limit": True}, {"min_rating": 6},
    {"max_price_per_hour": -1}, {"min_years_of_experience": -1},
    {"languages": [" "]}, {"backend_url": "https://arbitrary.example.test"},
])
def test_invalid_search_arguments(filters):
    with pytest.raises(ValidationError):
        DoctorSearchFilters(**filters)
