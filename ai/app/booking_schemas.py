"""Read-only booking proposal contracts, never appointment creation commands."""

from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.availability_schemas import DoctorSlug, BerlinSlot


class PrepareBookingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    doctor_slug: DoctorSlug
    starts_at: str = Field(
        max_length=40,
        pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$",
    )

    @field_validator("starts_at")
    @classmethod
    def aware_timestamp(cls, value: str) -> str:
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError("Select an ISO timestamp with a timezone offset.")
        return value


class ProposalClinic(BaseModel):
    model_config = ConfigDict(strict=True)
    name: str | None = None
    streetAddress: str | None = None
    city: str | None = None
    postalCode: str | None = None
    country: str | None = None


class BookingDoctor(BaseModel):
    model_config = ConfigDict(strict=True)
    id: str = Field(alias="_id", pattern=r"^[a-fA-F0-9]{24}$")
    slug: DoctorSlug
    firstName: str = Field(min_length=1)
    lastName: str = Field(min_length=1)
    specialty: str = Field(min_length=1)
    isActive: bool
    acceptingNewPatients: bool | None = None
    clinic: ProposalClinic | None = None


class BookingProposal(BerlinSlot):
    status: Literal["pending_confirmation"] = "pending_confirmation"
    doctor_id: str = Field(pattern=r"^[a-fA-F0-9]{24}$")
    doctor_slug: DoctorSlug
    doctor_name: str
    specialty: str
    clinic: ProposalClinic | None
    timeZone: Literal["Europe/Berlin"] = "Europe/Berlin"
    notice: str = (
        "Proposal only. Nothing is booked or reserved. An explicit Confirm Booking "
        "action must submit to Express, which rechecks identity and availability."
    )


class BookingPreparation(BaseModel):
    status: Literal["pending_confirmation", "doctor_unavailable", "not_accepting_new_patients", "slot_unavailable"]
    proposal: BookingProposal | None = None
    message: str

    @model_validator(mode="after")
    def proposal_matches_status(self) -> Self:
        if (self.status == "pending_confirmation") != (self.proposal is not None):
            raise ValueError("Only pending confirmations may contain a proposal.")
        return self
