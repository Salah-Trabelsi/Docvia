"""Offline conversation regressions; scripted LLM output is not model-quality evidence."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app import chatbot, scope_guard, tools
from app.availability_schemas import AvailabilityRequest, DayAvailability
from app.booking_schemas import BookingDoctor, PrepareBookingRequest
from app.conversation_dates import (
    booking_messages, booking_selection, resolve_relative_date, resolve_turn_date, turn_date,
)
from app.schemas import ChatRequest
from app.scope_guard import ScopeDecision
from app.services.booking_proposal_service import prepare_booking
from app.services.doctor_availability_service import check_availability
from app.services.docvia_api_service import DocviaApiService


NOW = datetime(2026, 10, 25, 12, tzinfo=ZoneInfo("Europe/Berlin"))
DECEMBER_NOW = datetime(2026, 12, 29, 12, tzinfo=ZoneInfo("Europe/Berlin"))
YEAR_END = datetime(2026, 12, 31, 12, tzinfo=ZoneInfo("Europe/Berlin"))
DATE = "2026-10-27"
START = "2026-10-27T09:30:00.000Z"
END = "2026-10-27T10:00:00.000Z"
INITIAL = ("user", "Book Dr. Mira Example on Tuesday, 27 October 2026 at 09:00.")


@pytest.fixture(autouse=True)
def isolate_external_calls(monkeypatch):
    monkeypatch.setattr(httpx.AsyncClient, "send", AsyncMock(
        side_effect=AssertionError("No network requests allowed"),
    ))
    monkeypatch.setattr(chatbot, "Settings", lambda: None)
    monkeypatch.setattr(scope_guard, "Settings", lambda: None)
    monkeypatch.setattr(chatbot, "create_chat_agent", Mock(
        side_effect=AssertionError("Agent must be explicitly mocked"),
    ))
    monkeypatch.setattr(scope_guard, "create_scope_classifier", Mock(
        side_effect=AssertionError("Classifier must be explicitly mocked"),
    ))
    booking_token = booking_messages.set(())
    date_token = turn_date.set(None)
    yield
    turn_date.reset(date_token)
    booking_messages.reset(booking_token)


@pytest.fixture
def doctors():
    return [BookingDoctor.model_validate({
        "_id": identifier * 24, "slug": slug, "firstName": first,
        "lastName": last, "specialty": "ENT", "isActive": True,
        "acceptingNewPatients": True,
        "clinic": {"name": "Fictional Clinic", "city": "Rastatt"},
    }) for identifier, slug, first, last in [
        ("a", "mira-example", "Mira", "Example"),
        ("b", "theo-sample", "Theo", "Sample"),
        ("c", "felix-wagner", "Felix", "Wagner"),
        ("d", "julia-neumann", "Julia", "Neumann"),
        ("e", "olivia-martinez", "Olivia", "Martinez"),
    ]]


@pytest.fixture
def service(doctors):
    # Mock API methods only: parser, slot matching and proposal construction are real.
    api = Mock(spec=DocviaApiService)
    by_slug = {doctor.slug: doctor for doctor in doctors}
    api.get_doctors = AsyncMock(return_value=doctors)
    api.get_booking_doctor = AsyncMock(side_effect=lambda slug: by_slug[slug])

    async def availability(slug, date):
        assert slug in by_slug
        assert date in {DATE, "2026-10-28", "2026-12-30", "2027-01-06", "2028-01-06", "2027-06-15"}
        # Explicit UTC fixtures independently encode CET and CEST expectations.
        times = [("08:00", "08:30"), ("09:30", "10:00")]
        if date == "2027-06-15":
            times = [("07:00", "07:30"), ("08:30", "09:00")]
        if date in {"2027-01-06", "2028-01-06"}:
            times = [("13:30", "14:00")]
        if date == "2026-12-30":
            times = [("07:30", "08:00"), ("09:00", "09:30"), ("10:30", "11:00"),
                     ("11:30", "12:00"), ("12:30", "13:00")]
        return DayAvailability.model_validate({
            "date": date, "timeZone": "Europe/Berlin",
            "slots": [{"startAt": f"{date}T{start}:00.000Z",
                       "endAt": f"{date}T{end}:00.000Z"} for start, end in times],
        })

    api.get_availability = AsyncMock(side_effect=availability)
    return api


def propose(messages, service, *, now=NOW):
    async def run():
        token = booking_messages.set(tuple(messages))
        try:
            # Deliberately stale model arguments: real user selection must win.
            return await prepare_booking(PrepareBookingRequest(
                doctor_slug="mira-example", starts_at="2026-10-27T08:00:00.000Z",
            ), service=service, now=now)
        finally:
            booking_messages.reset(token)
    return asyncio.run(run())


@pytest.mark.parametrize("messages,slug,date", [
    ([("user", "Book Dr. Mira Example on Tuesday, 27 October 2026 at 10:30.")],
     "mira-example", DATE),
    ([INITIAL, ("user", "10:30 works for me")], "mira-example", DATE),
    ([INITIAL, ("user", "Change the time to 10:30.")], "mira-example", DATE),
    ([INITIAL, ("user", "Book Dr. Theo Sample at 10:30.")], "theo-sample", DATE),
    ([INITIAL, ("user", "Wednesday, 28 October 2026 at 10:30 instead.")],
     "mira-example", "2026-10-28"),
    ([INITIAL, ("user", "10:30 works for me"),
      ("assistant", "Please review the proposal for Dr. Mira Example."),
      ("user", "yeah wnat to boook it")], "mira-example", DATE),
], ids=["direct", "natural-time", "replace-time", "replace-doctor", "replace-date", "typo-confirmation"])
def test_latest_selection_prepares_exact_slot(messages, slug, date, doctors, service):
    result = propose(messages, service)
    assert result.status == "pending_confirmation"
    assert booking_selection(messages, doctors, NOW) == (slug, date, "10:30")
    assert result.proposal is not None
    assert result.proposal.doctor_slug == slug
    assert result.proposal.doctor_id == next(d.id for d in doctors if d.slug == slug)
    assert result.proposal.startAt == f"{date}T09:30:00.000Z"
    assert result.proposal.endAt == f"{date}T10:00:00.000Z"
    assert result.proposal.berlin_start == "10:30 CET"
    assert result.proposal.status == "pending_confirmation"
    service.get_booking_doctor.assert_awaited_once_with(slug)
    service.get_availability.assert_awaited_once_with(slug, date)


@pytest.mark.parametrize("reference", ["her", "that doctor"])
def test_assistant_introduced_doctor_is_preserved(reference, doctors, service):
    messages = [
        ("user", "I need an ENT specialist in Rastatt."),
        ("assistant", "Dr. Mira Example is an ENT specialist in Rastatt."),
        ("user", f"Can you check {reference} on Tuesday 27 October?"),
        ("assistant", "Dr. Mira Example has available appointment start times."),
        ("user", "I'd like to book at 10:30."),
    ]
    assert booking_selection(messages, doctors, NOW) == ("mira-example", DATE, "10:30")
    result = propose(messages, service)
    assert result.proposal is not None
    assert result.proposal.doctor_slug == "mira-example"
    assert (result.proposal.startAt, result.proposal.endAt) == (START, END)


def test_multiple_doctors_require_clarification_not_unavailability(service):
    result = propose([
        ("assistant", "Dr. Mira Example and Dr. Theo Sample offer ENT appointments."),
        ("user", "Book that doctor on 2026-10-27 at 10:30."),
    ], service)
    assert result.proposal is None
    assert "clarify" in result.message.lower()
    assert "availability has not been determined" in result.message.lower()
    service.get_availability.assert_not_awaited()


def test_unavailable_time_never_substitutes_available_slot(doctors, service):
    messages = [INITIAL, ("user", "I'd like to book at 11:30.")]
    assert booking_selection(messages, doctors, NOW) == ("mira-example", DATE, "11:30")
    result = propose(messages, service)
    assert result.status == "slot_unavailable"
    assert result.proposal is None
    assert "No available slot matches" in result.message
    service.get_availability.assert_awaited_once_with("mira-example", DATE)


@pytest.mark.parametrize("when,now", [
    ("on Wednesday, December 30, 2026", DECEMBER_NOW),
    ("tomorrow", DECEMBER_NOW),
    ("tommorw", DECEMBER_NOW),
    ("today", datetime(2026, 12, 29, 23, 30, tzinfo=ZoneInfo("UTC"))),
])
def test_english_date_survives_time_only_selection(when, now, doctors, service):
    messages = [
        ("user", f"Does Dr. Felix Wagner have availability {when}?"),
        ("assistant", "Dr. Felix Wagner has openings that day."),
        ("user", "I'd like the 8:30 AM appointment."),
    ]
    assert booking_selection(messages, doctors, now) == ("felix-wagner", "2026-12-30", "08:30")
    result = propose(messages, service, now=now)
    assert result.status == "pending_confirmation"
    assert result.proposal.startAt == "2026-12-30T07:30:00.000Z"
    service.get_availability.assert_awaited_once_with("felix-wagner", "2026-12-30")


@pytest.mark.parametrize("when", ["tomorrow", "tommorw"])
def test_relative_date_survives_unavailable_time_and_correction(when, doctors, service):
    question = f"Dr. Felix Wagner sounds good. Does he have any appointments on {when} ?"
    date = resolve_relative_date(question, DECEMBER_NOW)
    assert date == "2026-12-30"
    daily = asyncio.run(check_availability(
        AvailabilityRequest(doctor_slug="felix-wagner", date=date), service=service, now=DECEMBER_NOW,
    ))
    starts = {slot["berlin_start"] for slot in daily["slots"]}
    assert {"08:30 CET", "12:30 CET", "13:30 CET"} <= starts
    assert "13:00 CET" not in starts
    messages = [
        ("user", "I'm looking for a dermatologist in Karlsruhe."),
        ("assistant", "Dr. Felix Wagner and Dr. Olivia Martinez are options."),
        ("user", question),
        ("assistant", "Dr. Felix Wagner has openings on Wednesday, 30 December 2026."),
        ("user", "I'd prefer something early, around 8:30 AM. Is that possible?"),
    ]
    early = propose(messages, service, now=DECEMBER_NOW)
    assert early.status == "pending_confirmation"
    assert early.proposal.startAt == "2026-12-30T07:30:00.000Z"

    messages.append(("user", "No problem. Could I take the 1:00 PM appointment instead?"))
    assert booking_selection(messages, doctors, DECEMBER_NOW) == ("felix-wagner", date, "13:00")
    missing = propose(messages, service, now=DECEMBER_NOW)
    assert missing.status == "slot_unavailable"
    assert missing.proposal is None
    assert "No available slot matches" in missing.message

    messages.extend([
        ("assistant", "13:00 is unavailable. Would 12:30 or 13:30 work?"),
        ("user", "Actually, I just realized I have a meeting at 1 PM. Can you change it to 1:30 PM?"),
    ])
    corrected = propose(messages, service, now=DECEMBER_NOW)
    assert corrected.status == "pending_confirmation"
    assert corrected.proposal.doctor_slug == "felix-wagner"
    assert corrected.proposal.berlin_start == "13:30 CET"
    assert corrected.proposal.startAt == "2026-12-30T12:30:00.000Z"
    assert service.get_availability.await_count == 4  # Initial lookup and three fresh checks.


@pytest.mark.parametrize("history,selection,slug,local,utc", [
    ([
        ("user", "Check Dr. Felix Wagner on Wednesday, December 30, 2026."),
        ("assistant", "Dr. Felix Wagner has openings that day."),
    ], "I'd prefer something early, around 8:30 AM. Is that possible?",
     "felix-wagner", "08:30", "07:30"),
    ([
        ("user", "I'd like Dr. Felix Wagner on December 30, 2026 at 1 PM."),
        ("assistant", "13:00 is unavailable."),
    ], "Actually, I just realized I have a meeting at 1 PM. Can you change it to 1:30 PM?",
     "felix-wagner", "13:30", "12:30"),
    ([
        ("user", "Ich möchte am Mittwoch, 30. Dezember 2026 um 10 Uhr zu Dr. Julia Neumann."),
        ("assistant", "Der Terminvorschlag für 10:00 Uhr ist bereit."),
    ], "Entschuldigung, ich habe gerade gesehen, dass ich um 10 Uhr einen anderen Termin habe. "
       "Können wir stattdessen 11:30 Uhr nehmen?",
     "julia-neumann", "11:30", "10:30"),
    ([
        ("user", "Ich möchte morgen um 10 Uhr zu Dr. Julia Neumann."),
        ("assistant", "Der Terminvorschlag für 10:00 Uhr ist bereit."),
    ], "Ich habe um 10 Uhr einen anderen Termin. Können wir stattdessen 11:30 Uhr nehmen?",
     "julia-neumann", "11:30", "10:30"),
], ids=["early-preference", "replace-unavailable-time", "replace-proposal-berlin-default", "morgen-correction"])
def test_same_turn_slot_selection(history, selection, slug, local, utc, doctors, service):
    messages = [*history, ("user", selection)]
    assert booking_selection(messages, doctors, DECEMBER_NOW) == (slug, "2026-12-30", local)
    result = propose(messages, service, now=DECEMBER_NOW)
    assert result.status == "pending_confirmation"
    assert result.proposal.doctor_slug == slug
    assert result.proposal.berlin_start == f"{local} CET"
    assert result.proposal.startAt == f"2026-12-30T{utc}:00.000Z"
    service.get_availability.assert_awaited_once_with(slug, "2026-12-30")


def test_preference_does_not_take_a_nearby_slot(service):
    result = propose([
        ("user", "Check Dr. Felix Wagner on December 30, 2026."),
        ("user", "I'd prefer around 8:45 AM."),
    ], service)
    service.get_availability.assert_awaited_once_with("felix-wagner", "2026-12-30")
    assert result.status == "slot_unavailable"
    assert result.proposal is None


@pytest.mark.parametrize("question", [
    "What times are available?",
    "Could I take 8:30 AM today or tomorrow?",
    "Do you have 8:30 AM or 10:00 AM?",
    "I prefer 8:30 AM. Don't change it to 10:00 AM.",
    "Welche Termine gibt es zwischen 10 und 11:30 Uhr?",
    "Can I book at 10:30 UTC?",
    "I'd prefer around 8:30 AM EST.",
])
def test_no_proposal_without_a_single_berlin_selection(question, service):
    result = propose([
        ("user", "Check Dr. Felix Wagner on December 30, 2026."),
        ("user", question),
    ], service)
    assert result.proposal is None
    service.get_availability.assert_not_awaited()


@pytest.mark.parametrize("date,utc_start,local", [
    (DATE, START, "10:30 CET"),
    ("2027-06-15", "2027-06-15T08:30:00.000Z", "10:30 CEST"),
])
def test_berlin_wall_time_matches_exact_utc_slot(date, utc_start, local, service):
    result = propose([("user", f"Book Dr. Mira Example on {date} at 10:30.")], service)
    assert result.proposal is not None
    assert result.proposal.startAt == utc_start
    assert result.proposal.berlin_date == date
    assert result.proposal.berlin_start == local


@pytest.mark.parametrize("message,label", [
    ("10:30", "uncertain"),
    ("10:30 works for me", "in_scope"),
    ("yeah wnat to boook it", "in_scope"),
])
def test_scope_followups_receive_conversation_context(monkeypatch, message, label):
    # Labels are scripted. Only context delivery and deterministic fallback are tested.
    invoke = AsyncMock(return_value={"classification": label})
    monkeypatch.setattr(scope_guard, "create_scope_classifier",
                        lambda settings: SimpleNamespace(ainvoke=invoke))
    request = ChatRequest(message=message, history=[
        {"role": "user", "content": INITIAL[1]},
        {"role": "assistant", "content": "Which appointment time would you prefer?"},
    ])
    decision = asyncio.run(scope_guard.classify_scope(request))
    assert decision.classification == "in_scope"
    invoke.assert_awaited_once()
    payload = json.loads(invoke.await_args.args[0][1].content)
    assert payload["current_message"] == message
    assert payload["history"] == [item.model_dump() for item in request.history]


def test_chatbot_passes_doctor_context_and_returns_real_proposal_artifact(monkeypatch, service):
    monkeypatch.setattr(chatbot, "classify_scope", AsyncMock(
        return_value=ScopeDecision(classification="in_scope"),
    ))
    reply = "Please review the proposal. Nothing has been booked."

    async def invoke(state, config):
        # Scripted agent invocation, but real request-local parser and proposal service.
        assert booking_messages.get()[1] == (
            "assistant", "Dr. Mira Example offers ENT appointments in Rastatt.",
        )
        preparation = await prepare_booking(PrepareBookingRequest(
            doctor_slug="mira-example", starts_at="2026-10-27T08:00:00.000Z",
        ), service=service, now=NOW)
        return {"messages": [*state["messages"], ToolMessage(
            content=preparation.model_dump_json(), artifact=preparation.model_dump(),
            name="prepare_booking", tool_call_id="synthetic-booking",
        ), AIMessage(content=reply)]}

    agent = AsyncMock(side_effect=invoke)
    monkeypatch.setattr(chatbot, "create_chat_agent", lambda settings: SimpleNamespace(ainvoke=agent))

    async def run():
        response = await chatbot.respond(ChatRequest(message="10:30 works for me", history=[
            {"role": "user", "content": "Find an ENT specialist in Rastatt."},
            {"role": "assistant", "content": "Dr. Mira Example offers ENT appointments in Rastatt."},
            {"role": "user", "content": "Check her on Tuesday, 27 October 2026."},
        ]))
        assert booking_messages.get() == ()
        return response

    response = asyncio.run(run())
    agent.assert_awaited_once()
    assert response.message == reply
    assert len(response.booking_proposals) == 1
    assert response.booking_proposals[0].startAt == START
    assert response.booking_proposals[0].doctor_slug == "mira-example"
    assert response.booking_proposals[0].status == "pending_confirmation"


@pytest.mark.parametrize("date_text,date,weekday", [
    ("9. November 2026", "2026-11-09", "Montag"),
    ("9 November 2026", "2026-11-09", "Montag"),
    ("09.11.2026", "2026-11-09", "Montag"),
    ("2026-11-09", "2026-11-09", "Montag"),
    ("30. Oktober 2026", "2026-10-30", "Freitag"),
])
@pytest.mark.parametrize("switch_doctor", [False, True], ids=["lena-0930", "olivia-correction-1030"])
def test_german_date_context_survives_exact_booking_followups(date_text, date, weekday, switch_doctor):
    # Synthetic directory and UTC slots, using the existing fixed aware clock.
    directory = [BookingDoctor.model_validate({
        "_id": identifier * 24, "slug": slug, "firstName": first,
        "lastName": last, "specialty": specialty, "isActive": True,
        "acceptingNewPatients": True,
    }) for identifier, slug, first, last, specialty in [
        ("c", "lena-schmidt", "Lena", "Schmidt", "Pediatrics"),
        ("d", "olivia-martinez", "Olivia", "Martinez", "Dermatology"),
    ]]
    api = Mock(spec=DocviaApiService)
    api.get_doctors = AsyncMock(return_value=directory)
    by_slug = {doctor.slug: doctor for doctor in directory}
    api.get_booking_doctor = AsyncMock(side_effect=lambda slug: by_slug[slug])
    daily = DayAvailability.model_validate({
        "date": date, "timeZone": "Europe/Berlin", "slots": [
            {"startAt": f"{date}T08:30:00.000Z", "endAt": f"{date}T09:00:00.000Z"},
            {"startAt": f"{date}T09:30:00.000Z", "endAt": f"{date}T10:00:00.000Z"},
        ],
    })
    api.get_availability = AsyncMock(return_value=daily)
    messages = [
        ("user", "Ich suche einen Kinderarzt in Ettlingen."),
        ("assistant", "Dr. Lena Schmidt ist Kinderärztin in Ettlingen."),
        ("user", f"Hat Dr. Lena Schmidt am {weekday}, {date_text}, freie Termine?"),
        ("assistant", "Es sind Termine verfügbar."),
        ("user", "09:30 Uhr wäre perfekt für mich."),
    ]
    if switch_doctor:
        messages.extend([
            ("user", "Ich möchte lieber zu Dr. Olivia Martinez."),
            ("user", f"Hat sie am {weekday}, {date_text}, freie Termine?"),
            ("assistant", "Dr. Olivia Martinez hat freie Termine."),
            ("user", "Ich nehme den Termin um 10:30 Uhr."),
        ])
    doctor = directory[int(switch_doctor)]
    clock = "10:30" if switch_doctor else "09:30"
    assert booking_selection(messages, directory, NOW) == (doctor.slug, date, clock)
    result = propose(messages, api)
    assert result.status == "pending_confirmation"
    assert result.proposal is not None
    assert result.proposal.doctor_id == doctor.id
    assert result.proposal.doctor_slug == doctor.slug
    assert result.proposal.berlin_date == date
    assert result.proposal.berlin_start == f"{clock} CET"
    assert result.proposal.startAt == daily.slots[int(switch_doctor)].startAt
    assert result.proposal.endAt == daily.slots[int(switch_doctor)].endAt
    assert "clarif" not in result.message.lower()
    assert "YYYY-MM-DD" not in result.message
    api.get_booking_doctor.assert_awaited_once_with(doctor.slug)
    api.get_availability.assert_awaited_once_with(doctor.slug, date)


@pytest.mark.parametrize("date_text", [
    "Dienstag, 9. November 2026",
    "31. November 2026",
    "9. November 2026 oder 10. November 2026",
])
def test_conflicting_german_dates_require_clarification_before_availability(date_text, doctors, service):
    messages = [
        ("user", f"Hat Dr. Mira Example am {date_text} freie Termine?"),
        ("user", "09:30 Uhr wäre perfekt für mich."),
    ]
    assert booking_selection(messages, doctors, NOW)[1] is None
    result = propose(messages, service)
    assert result.proposal is None
    assert "Clarification required" in result.message
    assert "weekday must match" in result.message
    assert "availability has not been determined" in result.message
    assert "YYYY-MM-DD" not in result.message
    service.get_availability.assert_not_awaited()


@pytest.mark.parametrize("reference,phrase,expected", [
    (YEAR_END, "Mittwoch, 06. Januar", "2027-01-06"),
    (YEAR_END, "6. Januar 2027", "2027-01-06"),
    (YEAR_END, "January 6", "2027-01-06"),
    (datetime(2027, 1, 1, 12, tzinfo=ZoneInfo("Europe/Berlin")), "6. Januar", "2027-01-06"),
    (datetime(2027, 1, 10, 12, tzinfo=ZoneInfo("Europe/Berlin")), "6. Januar", "2028-01-06"),
])
def test_january_selection_keeps_berlin_year(reference, phrase, expected, doctors, service):
    messages = [("user", f"Hat Dr. Julia Neumann am {phrase}, noch freie Termine?")]
    assert resolve_turn_date(messages, reference) == expected
    messages.extend([
        ("assistant", "Dr. Julia Neumann hat freie Termine."),
        ("user", "Ich würde gerne um 14:30 Uhr kommen. Geht das?"),
    ])
    assert resolve_turn_date(messages, reference) == expected
    assert booking_selection(messages, doctors, reference) == ("julia-neumann", expected, "14:30")
    result = propose(messages, service, now=reference)
    service.get_availability.assert_awaited_once_with("julia-neumann", expected)
    assert result.status == "pending_confirmation"
    assert result.proposal.berlin_start == "14:30 CET"
    assert result.proposal.startAt == f"{expected}T13:30:00.000Z"


def test_time_followup_overrides_previous_year_in_availability_call(monkeypatch, service):
    messages = [
        ("user", "Hat Dr. Julia Neumann am Mittwoch, 06. Januar, noch freie Termine?"),
        ("assistant", "Es gibt 12 freie Termine."),
        ("user", "Ich würde gerne um 14:30 Uhr kommen. Geht das?"),
    ]

    async def lookup(request):
        return await check_availability(request, service=service, now=YEAR_END)

    monkeypatch.setattr(tools, "get_availability", lookup)
    turn_date.set(resolve_turn_date(messages, YEAR_END))
    asyncio.run(tools.check_availability.ainvoke({"doctor_slug": "julia-neumann", "date": "2026-01-06"}))
    service.get_availability.assert_awaited_once_with("julia-neumann", "2027-01-06")


def test_explicit_past_january_is_never_rolled_forward(service):
    now = datetime(2027, 1, 10, 12, tzinfo=ZoneInfo("Europe/Berlin"))
    messages = [("user", "Book Dr. Julia Neumann on January 6, 2027 at 2:30 PM.")]
    assert resolve_turn_date(messages, now) == "2027-01-06"
    result = propose(messages, service, now=now)
    service.get_availability.assert_awaited_once_with("julia-neumann", "2027-01-06")
    assert result.proposal is None


def test_january_rollover_does_not_guess_a_conflicting_weekday(service):
    messages = [("user", "Dr. Julia Neumann am Dienstag, 6. Januar um 14:30 Uhr.")]
    assert resolve_turn_date(messages, YEAR_END) is None
    result = propose(messages, service, now=YEAR_END)
    assert result.proposal is None
    assert "Clarification required" in result.message
    service.get_availability.assert_not_awaited()


@pytest.mark.parametrize("phrase,expected", [
    ("morgen Dienstag, 29.12", "2026-12-29"),
    ("Dienstag, 29.12", "2026-12-29"),
    ("29.12.", "2026-12-29"),
    ("Freitag, 01.01.", "2027-01-01"),
    ("dieses Jahr am 01.01.", None),
    ("Mittwoch, 29.12", None),
    ("morgen Mittwoch, 30.12", None),
])
def test_yearless_numeric_date_with_german_time_followup(phrase, expected):
    now = datetime(2026, 12, 28, 12, tzinfo=ZoneInfo("Europe/Berlin"))
    doctor = BookingDoctor.model_validate({
        "_id": "e" * 24, "slug": "emma-hoffmann", "firstName": "Emma",
        "lastName": "Hoffmann", "specialty": "General Medicine",
        "isActive": True, "acceptingNewPatients": True,
    })
    api = Mock(spec=DocviaApiService)
    api.get_doctors = AsyncMock(return_value=[doctor])
    api.get_booking_doctor = AsyncMock(return_value=doctor)
    messages = [
        ("user", "Hallo, ich habe Fieber und suche einen Hausarzt."),
        ("user", "Ich wohne in Baden-Baden."),
        ("assistant", "Dr. Emma Hoffmann ist Hausärztin in Baden-Baden."),
        ("user", f"Ja, ist sie {phrase} verfügbar?"),
        ("user", "10:30 Uhr passt mir sehr gut."),
    ]
    if expected is None:
        result = propose(messages, api, now=now)
        assert result.proposal is None
        assert "Clarification required" in result.message
        assert "YYYY-MM-DD" not in result.message
        api.get_availability.assert_not_awaited()
        return

    start = f"{expected}T09:30:00.000Z"
    api.get_availability = AsyncMock(return_value=DayAvailability.model_validate({
        "date": expected, "timeZone": "Europe/Berlin",
        "slots": [{"startAt": start, "endAt": f"{expected}T10:00:00.000Z"}],
    }))
    result = propose(messages, api, now=now)
    api.get_availability.assert_awaited_once_with(doctor.slug, expected)
    assert result.status == "pending_confirmation"
    assert result.proposal.doctor_id == doctor.id
    assert result.proposal.berlin_date == expected
    assert result.proposal.berlin_start == "10:30 CET"
    assert result.proposal.startAt == start
