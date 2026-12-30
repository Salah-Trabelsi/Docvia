"""Validated availability contracts; dates are Berlin calendar dates."""

from datetime import date as CalendarDate, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.conversation_dates import DATE_PATTERN

DoctorSlug = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=160)]


def validate_date(value: str) -> str:
    parsed = CalendarDate.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Use YYYY-MM-DD.")
    return value


def validate_month(value: str) -> str:
    validate_date(f"{value}-01")
    return value


class AvailabilityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    doctor_slug: DoctorSlug
    date: str | None = None
    month: str | None = None

    @field_validator("date")
    @classmethod
    def check_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if DATE_PATTERN.fullmatch(value.strip()):
            return value.strip().casefold()
        return validate_date(value)

    @field_validator("month")
    @classmethod
    def check_month(cls, value: str | None) -> str | None:
        return validate_month(value) if value is not None else None

    @model_validator(mode="after")
    def exclusive_period(self) -> Self:
        if self.date is not None and self.month is not None:
            raise ValueError("Provide date or month, not both.")
        return self


class Slot(BaseModel):
    model_config = ConfigDict(strict=True)
    startAt: str
    endAt: str

    @model_validator(mode="after")
    def valid_utc_interval(self) -> Self:
        start, end = datetime.fromisoformat(self.startAt), datetime.fromisoformat(self.endAt)
        if start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0) or start >= end:
            raise ValueError("Expected an increasing UTC interval.")
        return self


class DayAvailability(BaseModel):
    model_config = ConfigDict(strict=True)
    date: str
    timeZone: Literal["Europe/Berlin"]
    slots: list[Slot] = Field(max_length=1440)
    _date = field_validator("date")(validate_date)


class CalendarDay(BaseModel):
    model_config = ConfigDict(strict=True)
    date: str
    available: bool
    _date = field_validator("date")(validate_date)


class MonthAvailability(BaseModel):
    model_config = ConfigDict(strict=True)
    month: str
    timeZone: Literal["Europe/Berlin"]
    days: list[CalendarDay] = Field(min_length=28, max_length=31)
    _month = field_validator("month")(validate_month)

    @model_validator(mode="after")
    def complete_month(self) -> Self:
        from calendar import monthrange

        first = CalendarDate.fromisoformat(f"{self.month}-01")
        expected = [(first + timedelta(days=i)).isoformat()
                    for i in range(monthrange(first.year, first.month)[1])]
        if [day.date for day in self.days] != expected:
            raise ValueError("Expected all dates in the requested month.")
        return self


class AvailabilitySummary(BaseModel):
    model_config = ConfigDict(strict=True)
    doctorId: str = Field(pattern=r"^[a-fA-F0-9]{24}$")
    slug: DoctorSlug | None = None
    nextAvailableDate: str | None

    @field_validator("nextAvailableDate")
    @classmethod
    def valid_next_date(cls, value: str | None) -> str | None:
        return validate_date(value) if value is not None else None


class BerlinSlot(Slot):
    berlin_date: str
    berlin_start: str
    berlin_end: str


class AvailabilityResult(BaseModel):
    doctor_slug: str
    doctor_name: str | None = None
    mode: Literal["date", "month", "next"]
    status: Literal["available", "no_availability", "doctor_not_found"]
    timeZone: Literal["Europe/Berlin"] = "Europe/Berlin"
    date: str | None = None
    month: str | None = None
    accepting_new_patients: bool | None = None
    slots: list[BerlinSlot] = Field(default_factory=list)
    total_slots: int = 0
    days: list[CalendarDay] = Field(default_factory=list)
    search_window_days: int | None = None
    demonstration_data: bool = True
    notice: str = (
        "Docvia doctor profiles are demonstration data. Availability is a snapshot, "
        "not a reservation or guarantee of bookability. No appointment has been booked."
    )
