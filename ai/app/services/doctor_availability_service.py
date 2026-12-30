"""Read-only availability orchestration; Express remains the schedule authority."""

from datetime import date as CalendarDate, datetime, timedelta
from zoneinfo import ZoneInfo

from app.availability_schemas import AvailabilityRequest, AvailabilityResult, BerlinSlot
from app.services.docvia_api_service import DocviaApiService, InvalidDoctorResponseError
from app.conversation_dates import resolve_relative_date

BERLIN = ZoneInfo("Europe/Berlin")


async def check_availability(
    request: AvailabilityRequest,
    *,
    service: DocviaApiService | None = None,
    now: datetime | None = None,
) -> dict:
    service = service if service is not None else DocviaApiService()
    fixed_now = now
    now = now if now is not None else datetime.now(BERLIN)
    if now.utcoffset() is None:
        raise ValueError("An aware current time is required.")
    today = now.astimezone(BERLIN).date()
    mode = "month" if request.month else "date" if request.date else "next"
    result = AvailabilityResult(
        doctor_slug=request.doctor_slug, mode=mode, status="no_availability",
        month=request.month, search_window_days=30 if mode == "next" else None,
    )
    doctor = next((item for item in await service.get_doctors()
                   if item.slug == request.doctor_slug), None)
    if doctor is None:
        result.status = "doctor_not_found"
        return result.model_dump(mode="json")
    result.accepting_new_patients = doctor.acceptingNewPatients
    result.doctor_name = " ".join(f"{doctor.firstName} {doctor.lastName}".split())
    if doctor.acceptingNewPatients is False:
        result.notice += " This doctor is not accepting new patients; displayed times are schedule availability only."
    elif doctor.acceptingNewPatients is None:
        result.notice += " Whether this doctor accepts new patients is unknown."

    if request.month:
        calendar = await service.get_calendar(request.doctor_slug, request.month)
        result.days = calendar.days
        result.status = "available" if any(day.available for day in calendar.days) else "no_availability"
        return result.model_dump(mode="json")

    date = request.date
    if date is not None:
        date = resolve_relative_date(date, now) or date
    if date is None:
        summary = await service.get_availability_summary()
        matching = [item for item in summary if item.slug == request.doctor_slug and item.doctorId == doctor.id]
        if len(matching) != 1:
            raise InvalidDoctorResponseError("Doctor availability summary is inconsistent.")
        date = matching[0].nextAvailableDate
        if date is None:
            result.notice += " No availability was found within the next 30 calendar dates, including today."
            return result.model_dump(mode="json")
        if not today <= CalendarDate.fromisoformat(date) < today + timedelta(days=30):
            raise InvalidDoctorResponseError("Doctor availability summary is outside its date window.")

    result.date = date
    daily = await service.get_availability(request.doctor_slug, date)
    for slot in daily.slots:
        start = datetime.fromisoformat(slot.startAt).astimezone(BERLIN)
        end = datetime.fromisoformat(slot.endAt).astimezone(BERLIN)
        if start.date().isoformat() != date or end.date().isoformat() != date:
            raise InvalidDoctorResponseError("Doctor service returned an inconsistent slot date.")
        # Drop slots that passed while the request was in flight; never synthesize slots.
        cutoff = fixed_now if fixed_now is not None else datetime.now(BERLIN)
        if start <= cutoff:
            continue
        result.total_slots += 1
        if len(result.slots) < 24:
            result.slots.append(BerlinSlot(
                **slot.model_dump(), berlin_date=date,
                berlin_start=start.strftime("%H:%M %Z"),
                berlin_end=end.strftime("%H:%M %Z"),
            ))
    result.status = "available" if result.total_slots else "no_availability"
    if result.total_slots > len(result.slots):
        result.notice += " Showing the first 24 available slots."
    if mode == "next" and not result.total_slots:
        result.notice += " Availability may have changed since the summary; check again for an updated next date."
    return result.model_dump(mode="json")
