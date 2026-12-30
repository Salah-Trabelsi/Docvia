"""Validated doctor search inputs, upstream data and compact results."""

from urllib.parse import urlsplit
from app.availability_schemas import AvailabilityResult
from app.booking_schemas import BookingProposal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def normalize(value: str) -> str:
    return " ".join(value.split()).casefold()


def validate_image_url(value: str | None) -> str | None:
    if value is None:
        return None
    parts = urlsplit(value)
    if (
        not value.strip()
        or value != value.strip()
        or (parts.netloc and not parts.scheme)
        or "\\" in value
        or any(ord(character) < 32 for character in value)
        or (parts.scheme and parts.scheme not in ("http", "https"))
        or (parts.scheme and not parts.hostname)
        or parts.username
        or parts.password
    ):
        raise ValueError("Expected a relative image path or HTTP(S) URL.")
    return value


class DoctorSearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    name: str | None = Field(default=None, max_length=160)
    specialty: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    cities: list[str] | None = Field(default=None, min_length=1, max_length=10,
                                   description="Alternative cities (OR). Use city OR cities, never both.")
    max_price_per_hour: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$")
    min_rating: float | None = Field(default=None, ge=0, le=5)
    min_years_of_experience: int | None = Field(default=None, ge=0)
    languages: list[str] | None = Field(default=None, max_length=20)
    limit: int = Field(default=6, ge=1, le=50)

    @field_validator("name", "specialty", "city", "currency")
    @classmethod
    def normalize_filter(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize(value) or None

    @field_validator("languages")
    @classmethod
    def normalize_languages(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if any(not language.strip() or len(language) > 100 for language in value):
            raise ValueError("Language names must be non-empty and at most 100 characters.")
        return sorted({normalize(language) for language in value})

    @field_validator("specialty")
    @classmethod
    def canonical_specialty(cls, value: str | None) -> str | None:
        return {"pediatrician": "pediatrics", "pediatricians": "pediatrics",
                "paediatrics": "pediatrics", "paediatrician": "pediatrics",
                "kinderarzt": "pediatrics", "kinderärztin": "pediatrics",
                "kinderheilkunde": "pediatrics"}.get(value, value)

    @field_validator("cities")
    @classmethod
    def normalize_cities(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if any(not city.strip() or len(city) > 100 for city in value):
            raise ValueError("City names must be non-empty and at most 100 characters.")
        return sorted({normalize(city) for city in value})

    @model_validator(mode="after")
    def one_city_filter(self) -> Self:
        if self.city and self.cities:
            raise ValueError("Use city or alternative cities, not both.")
        return self


class UpstreamClinic(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    city: str | None = None
    imageUrl: str | None = None

    _image_url = field_validator("imageUrl")(validate_image_url)


class UpstreamDoctor(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", allow_inf_nan=False)

    id: str = Field(alias="_id", pattern=r"^[a-fA-F0-9]{24}$")
    slug: str | None = Field(default=None, min_length=1)
    firstName: str = Field(min_length=1)
    lastName: str = Field(min_length=1)
    specialty: str = Field(min_length=1)
    pricePerHour: float | None = Field(default=None, ge=0)
    currency: str | None = None
    ratingAverage: float | None = Field(default=None, ge=0, le=5)
    ratingCount: int | None = Field(default=None, ge=0)
    yearsOfExperience: int | None = Field(default=None, ge=0)
    acceptingNewPatients: bool | None = None
    languages: list[str] | None = None
    imageUrl: str | None = None
    clinic: UpstreamClinic | None = None

    _image_url = field_validator("imageUrl")(validate_image_url)


class DoctorSearchResult(BaseModel):
    id: str
    slug: str | None
    full_name: str
    specialty: str
    city: str | None
    price_per_hour: float | None
    currency: str | None
    rating: float | None
    review_count: int | None
    years_of_experience: int | None
    languages: list[str] | None
    portrait_url: str | None
    clinic_image_url: str | None


class DoctorSearchResponse(BaseModel):
    doctors: list[DoctorSearchResult]
    total_matches: int
    returned_count: int
    demonstration_data: bool = True
    notice: str = (
        "Docvia doctor profiles and seeded ratings, review totals and patient "
        "statistics are demonstration data, not real patient feedback or outcomes."
    )


class ChatHistoryMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def bound_context(self) -> Self:
        if len(self.message) + sum(len(item.content) for item in self.history) > 12000:
            raise ValueError("Conversation exceeds the 12000-character limit.")
        return self


class ChatResponse(BaseModel):
    message: str
    searches: list[DoctorSearchResponse] = Field(default_factory=list)
    availability: list[AvailabilityResult] = Field(default_factory=list)
    booking_proposals: list[BookingProposal] = Field(default_factory=list)
    demonstration_data: bool = True
