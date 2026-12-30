"""The agent-facing doctor search tool and a compatible deterministic export."""

import json
from datetime import datetime
from app.conversation_dates import BERLIN, booking_messages, turn_date

from langchain_core.tools import tool

from app.schemas import DoctorSearchFilters
from app.services.doctor_search_service import search_doctors
from app.availability_schemas import AvailabilityRequest
from app.services.doctor_availability_service import check_availability as get_availability
from app.booking_schemas import PrepareBookingRequest
from app.services.booking_proposal_service import prepare_booking as create_booking_proposal


@tool("search_doctors", args_schema=DoctorSearchFilters, response_format="content_and_artifact")
async def search_doctors_tool(**filters) -> tuple[str, dict]:
    """Find Docvia demo doctors using live directory data, never model memory.

    Optional filters: name (substring), specialty, city, max_price_per_hour,
    currency (e.g. EUR), min_rating (0-5), min_years_of_experience, languages
    (all must match), limit (1-50, default 6). All filters combine with AND,
    except cities: an explicit list of alternative cities matching ANY one (OR).
    Use city OR cities, never both. Pediatrician/Kinderarzt maps to Pediatrics.
    Never omit a requested specialty/city or broaden a failed search without asking.
    Use canonical specialty names such as ENT, General Medicine, Neurology,
    Dermatology; use language names such as German or English. Prices are hourly.
    Omit unknown filters rather than guessing. Results include total matches,
    doctor IDs/slugs, image URLs and synthetic-data notice. No available slots
    or booking functionality. No patient identity or backend URL arguments.
    """
    result = await search_doctors(DoctorSearchFilters(**filters))
    return json.dumps(result, ensure_ascii=False), result


@tool("check_availability", args_schema=AvailabilityRequest, response_format="content_and_artifact")
async def check_availability(**arguments) -> tuple[str, dict]:
    """Check real schedule availability for a doctor slug returned by search_doctors.

    Provide date (YYYY-MM-DD, today/tomorrow or heute/morgen resolved in Berlin),
    OR month (YYYY-MM), never both. Omit both for the next available date within
    30 calendar dates including today. Returns up to 24 slots with UTC timestamps,
    Berlin clock times, total slot count, or all monthly calendar dates.
    Respect accepting_new_patients: false means no new-patient booking; null means
    unknown. Availability is a snapshot, never a reservation or booking guarantee.
    Doctor not found and empty availability are distinct from service errors.
    No URLs, patient credentials or booking operations are accepted.
    """
    if turn_date.get() is not None:
        arguments = {**arguments, "date": turn_date.get(), "month": None}
    result = await get_availability(AvailabilityRequest(**arguments))
    return json.dumps(result, ensure_ascii=False), result


@tool("prepare_booking", args_schema=PrepareBookingRequest, response_format="content_and_artifact")
async def prepare_booking(**arguments) -> tuple[str, dict]:
    """Prepare a READ-ONLY booking proposal after a patient chooses a doctor and slot.

    Accept only doctor_slug from real doctor data and starts_at, the selected ISO
    appointment start timestamp with timezone from check_availability. Ask for any
    missing doctor/date/time; do not guess a slot. Rechecks doctor acceptance and
    current daily availability using GET requests. Returns pending_confirmation
    with real doctor/clinic data and UTC/Berlin times, or a safe rejection.
    Never creates/reserves an appointment, sends emails, or confirms booking.
    No patient ID, cookie, JWT, notes, URL or confirmation flag is accepted.
    A chat message such as 'yes' cannot create a booking; only a separate explicit
    frontend Confirm Booking action may submit to authenticated Express later.
    """
    request = PrepareBookingRequest(**arguments)
    if not booking_messages.get() and turn_date.get() is not None and datetime.fromisoformat(request.starts_at).astimezone(BERLIN).date().isoformat() != turn_date.get():
        result = {"status": "slot_unavailable", "proposal": None,
                  "message": "The selected timestamp does not match the requested Berlin date. Please check availability for that date and select a returned slot. Nothing has been booked."}
        return json.dumps(result), result
    result = (await create_booking_proposal(request)).model_dump(mode="json")
    return json.dumps(result, ensure_ascii=False), result
