"""Read-only access to the configured Express doctor listing."""

import logging
from urllib.parse import quote

import httpx
from pydantic import TypeAdapter, ValidationError

from app.config import Settings
from app.schemas import UpstreamDoctor
from app.booking_schemas import BookingDoctor
from app.availability_schemas import (
    AvailabilityRequest, AvailabilitySummary, DayAvailability, MonthAvailability,
)

doctor_list = TypeAdapter(list[UpstreamDoctor])
logger = logging.getLogger(__name__)


class DoctorBackendError(RuntimeError):
    """The doctor backend could not be reached or returned an HTTP error."""


class InvalidDoctorResponseError(DoctorBackendError):
    """The doctor backend returned malformed or invalid data."""


class DoctorNotFoundError(DoctorBackendError):
    """The requested doctor is absent from the active directory."""


class DocviaApiService:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings if settings is not None else Settings()
        # Transport injection is for tests; it is never a tool/client argument.
        self._transport = transport

    async def get_doctors(self) -> list[UpstreamDoctor]:
        return await self._get("/doctors", doctor_list)

    async def get_booking_doctor(self, slug: str) -> BookingDoctor:
        validated = AvailabilityRequest(doctor_slug=slug)
        doctor = await self._get(
            f"/doctors/{quote(validated.doctor_slug, safe='')}",
            TypeAdapter(BookingDoctor), allow_not_found=True,
        )
        if doctor.slug != slug:
            raise InvalidDoctorResponseError("Doctor service returned a different doctor.")
        return doctor

    async def get_availability(self, slug: str, date: str) -> DayAvailability:
        validated = AvailabilityRequest(doctor_slug=slug, date=date)
        # Relative dates are resolved by the availability service, not HTTP routing.
        from app.availability_schemas import validate_date
        validate_date(date)
        result = await self._get(
            f"/doctors/{quote(validated.doctor_slug, safe='')}/availability",
            TypeAdapter(DayAvailability), {"date": date},
        )
        if result.date != date:
            raise InvalidDoctorResponseError("Doctor service returned a different date.")
        return result

    async def get_calendar(self, slug: str, month: str) -> MonthAvailability:
        validated = AvailabilityRequest(doctor_slug=slug, month=month)
        result = await self._get(
            f"/doctors/{quote(validated.doctor_slug, safe='')}/calendar",
            TypeAdapter(MonthAvailability), {"month": month},
        )
        if result.month != month:
            raise InvalidDoctorResponseError("Doctor service returned a different month.")
        return result

    async def get_availability_summary(self) -> list[AvailabilitySummary]:
        return await self._get("/doctors/availability-summary", TypeAdapter(list[AvailabilitySummary]))

    async def _get(self, path: str, adapter: TypeAdapter, params: dict[str, str] | None = None, *, allow_not_found: bool = False):
        url = f"{str(self.settings.backend_api_base_url).rstrip('/')}{path}"
        timeout = httpx.Timeout(
            self.settings.read_timeout_seconds,
            connect=self.settings.connect_timeout_seconds,
        )
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                transport=self._transport,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = await client.get(url, params=params, headers={"Accept": "application/json"})
                response.raise_for_status()
        except httpx.HTTPStatusError as error:
            if allow_not_found and error.response.status_code == 404:
                raise DoctorNotFoundError("Doctor unavailable.") from None
            logger.warning("Doctor backend request failed: HTTP status=%s", error.response.status_code)
            raise DoctorBackendError("Doctor service is unavailable. Please try again later.") from None
        except httpx.HTTPError as error:
            # Exception strings can contain URLs or credentials; log only the class.
            logger.warning("Doctor backend request failed: transport=%s", type(error).__name__)
            # Do not expose upstream bodies, URLs or credentials in errors.
            raise DoctorBackendError("Doctor service is unavailable. Please try again later.") from None

        try:
            return adapter.validate_python(response.json())
        except ValidationError as error:
            # Do not log validation input, messages or context (they contain doctor data).
            logger.warning("Doctor backend response failed schema validation: errors=%s", error.error_count())
            raise InvalidDoctorResponseError("Doctor service returned invalid data.") from None
        except ValueError:
            logger.warning("Doctor backend response was not valid JSON")
            raise InvalidDoctorResponseError("Doctor service returned invalid data.") from None
