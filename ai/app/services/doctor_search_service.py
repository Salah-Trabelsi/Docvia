"""Deterministic doctor search; no LLM or LangGraph initialization."""

from urllib.parse import urljoin

from app.schemas import (
    DoctorSearchFilters,
    DoctorSearchResponse,
    DoctorSearchResult,
    UpstreamDoctor,
    normalize,
)
from app.services.docvia_api_service import DocviaApiService


def matches(doctor: UpstreamDoctor, filters: DoctorSearchFilters) -> bool:
    city = doctor.clinic.city if doctor.clinic else None
    return all((
        filters.name is None or filters.name in normalize(f"{doctor.firstName} {doctor.lastName}"),
        filters.specialty is None or filters.specialty == normalize(doctor.specialty),
        filters.city is None or (city is not None and filters.city == normalize(city)),
        not filters.cities or (city is not None and normalize(city) in filters.cities),
        filters.currency is None or (
            doctor.currency is not None and filters.currency == normalize(doctor.currency)
        ),
        filters.max_price_per_hour is None or (
            doctor.pricePerHour is not None and doctor.pricePerHour <= filters.max_price_per_hour
        ),
        filters.min_rating is None or (
            doctor.ratingAverage is not None and doctor.ratingAverage >= filters.min_rating
        ),
        filters.min_years_of_experience is None or (
            doctor.yearsOfExperience is not None
            and doctor.yearsOfExperience >= filters.min_years_of_experience
        ),
        not filters.languages or set(filters.languages).issubset(
            normalize(language) for language in (doctor.languages or [])
        ),
    ))


async def search_doctors(
    filters: DoctorSearchFilters | None = None,
    *,
    service: DocviaApiService | None = None,
) -> dict:
    """Filter the full directory, then return a bounded JSON-compatible result.

    Service injection is internal dependency wiring, not user-controlled input.
    Backend errors propagate distinctly from a successful empty result.
    """
    filters = filters if filters is not None else DoctorSearchFilters()
    service = service if service is not None else DocviaApiService()
    doctors = await service.get_doctors()
    matching = [doctor for doctor in doctors if matches(doctor, filters)]
    matching.sort(key=lambda doctor: (
        normalize(f"{doctor.firstName} {doctor.lastName}"), doctor.id,
    ))
    origin = str(service.settings.frontend_origin).rstrip("/") + "/"

    def image_url(value: str | None) -> str | None:
        return urljoin(origin, value) if value is not None else None

    results = [
        DoctorSearchResult(
            id=doctor.id,
            slug=doctor.slug,
            full_name=" ".join(f"{doctor.firstName} {doctor.lastName}".split()),
            specialty=doctor.specialty,
            city=doctor.clinic.city if doctor.clinic else None,
            price_per_hour=doctor.pricePerHour,
            currency=doctor.currency,
            rating=doctor.ratingAverage,
            review_count=doctor.ratingCount,
            years_of_experience=doctor.yearsOfExperience,
            languages=doctor.languages,
            portrait_url=image_url(doctor.imageUrl),
            clinic_image_url=image_url(doctor.clinic.imageUrl) if doctor.clinic else None,
        )
        for doctor in matching[:filters.limit]
    ]
    return DoctorSearchResponse(
        doctors=results,
        total_matches=len(matching),
        returned_count=len(results),
    ).model_dump(mode="json")
