"""Prepare a proposal using GET requests only; never create or reserve anything."""

from datetime import datetime, timezone

from app.booking_schemas import BookingPreparation, BookingProposal, PrepareBookingRequest
from app.services.docvia_api_service import DocviaApiService, DoctorNotFoundError
from app.services.doctor_availability_service import BERLIN
from app.conversation_dates import booking_messages, booking_selection


async def prepare_booking(
    request: PrepareBookingRequest,
    *,
    service: DocviaApiService | None = None,
    now: datetime | None = None,
) -> BookingPreparation:
    service = service if service is not None else DocviaApiService()
    def current_time() -> datetime:
        value = now if now is not None else datetime.now(timezone.utc)
        if value.utcoffset() is None:
            raise ValueError("An aware current time is required.")
        return value

    unavailable_slot = BookingPreparation(
        status="slot_unavailable",
        message="No available slot matches the selected Berlin date and time. Please choose another time; nothing has been booked.",
    )
    start = datetime.fromisoformat(request.starts_at)
    selected = None
    if booking_messages.get():
        selected = booking_selection(booking_messages.get(), await service.get_doctors(), current_time())
        if not all(selected):
            missing = ", ".join(label for label, value in zip(
                ("doctor identity", "appointment date (any stated weekday must match the date, as must relative terms like 'morgen')", "Berlin time (HH:MM or am/pm)"), selected,
            ) if not value)
            return BookingPreparation(status="slot_unavailable", message=(
                f"Clarification required: please clarify {missing}. "
                "The selection is incomplete or ambiguous; availability has not been determined. Nothing has been booked."
            ))
    if selected is None and start <= current_time():
        return unavailable_slot
    try:
        doctor = await service.get_booking_doctor(selected[0] if selected else request.doctor_slug)
    except DoctorNotFoundError:
        return BookingPreparation(status="doctor_unavailable", message="This doctor is unavailable. Nothing has been booked.")
    if not doctor.isActive:
        return BookingPreparation(status="doctor_unavailable", message="This doctor is unavailable. Nothing has been booked.")
    if doctor.acceptingNewPatients is not True:
        return BookingPreparation(
            status="not_accepting_new_patients",
            message="This doctor is not accepting new patients or acceptance cannot be confirmed. Nothing has been booked.",
        )
    date = selected[1] if selected else start.astimezone(BERLIN).date().isoformat()
    daily = await service.get_availability(doctor.slug, date)
    matches = [slot for slot in daily.slots if (
        datetime.fromisoformat(slot.startAt).astimezone(BERLIN).strftime("%Y-%m-%d %H:%M") == f"{date} {selected[2]}"
        if selected else datetime.fromisoformat(slot.startAt) == start
    )]
    if len(matches) > 1:
        return BookingPreparation(status="slot_unavailable", message="Clarification required: that local time matches multiple available slots. Please clarify the intended time and timezone offset; this is not a finding of unavailability. Nothing has been booked.")
    slot = matches[0] if matches else None
    if slot is not None:
        start = datetime.fromisoformat(slot.startAt)
    if slot is None or start <= current_time():
        return unavailable_slot
    local_start = start.astimezone(BERLIN)
    local_end = datetime.fromisoformat(slot.endAt).astimezone(BERLIN)
    proposal = BookingProposal(
        **slot.model_dump(), doctor_id=doctor.id, doctor_slug=doctor.slug,
        doctor_name=" ".join(f"{doctor.firstName} {doctor.lastName}".split()),
        specialty=doctor.specialty, clinic=doctor.clinic,
        berlin_date=date, berlin_start=local_start.strftime("%H:%M %Z"),
        berlin_end=local_end.strftime("%H:%M %Z"),
    )
    return BookingPreparation(
        status="pending_confirmation", proposal=proposal,
        message=f"Booking proposal prepared for Dr. {proposal.doctor_name} on {date} at {proposal.berlin_start}. Nothing is booked or reserved; explicit confirmation is required.",
    )
