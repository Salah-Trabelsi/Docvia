"""Availability tests with synthetic records, fixed clocks and mocked HTTP only."""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from app import chatbot, tools
from app.availability_schemas import AvailabilityRequest
from app.config import Settings
from app.schemas import ChatRequest
from app.services.docvia_api_service import (
    DocviaApiService, DoctorBackendError, InvalidDoctorResponseError,
)
from app.services.doctor_availability_service import check_availability

NOW = datetime(2030, 1, 14, 23, 30, tzinfo=timezone.utc)
DOCTOR = {
    "_id": "a" * 24, "slug": "fictional-doctor", "firstName": "Fictional",
    "lastName": "Doctor", "specialty": "ENT", "acceptingNewPatients": True,
}


def make_service(handler, doctor=DOCTOR):
    settings = Settings(
        _env_file=None, backend_api_base_url="https://backend.example.test/api",
        frontend_origin="https://frontend.example.test",
    )

    def dispatch(request):
        assert request.url.host == "backend.example.test"
        assert "cookie" not in request.headers
        if request.url.path == "/api/doctors":
            return httpx.Response(200, json=[doctor])
        return handler(request)

    return DocviaApiService(settings, transport=httpx.MockTransport(dispatch))


def run(service, **arguments):
    return asyncio.run(check_availability(
        AvailabilityRequest(doctor_slug="fictional-doctor", **arguments),
        service=service, now=NOW,
    ))


@pytest.mark.parametrize("arguments", [
    {"doctor_slug": "https://example.test"}, {"doctor_slug": "../doctors"},
    {"doctor_slug": "a?token=x"}, {"date": "2030-02-30"},
    {"date": "20300115"}, {"month": "2030-13"},
    {"date": "today", "month": "2030-01"}, {"url": "https://example.test"},
])
def test_invalid_arguments(arguments):
    with pytest.raises(ValidationError):
        AvailabilityRequest.model_validate({"doctor_slug": "fictional-doctor", **arguments})


@pytest.mark.parametrize("date,start,clock", [
    ("today", "2030-01-15T08:00:00.000Z", "09:00 CET"),
    ("morgen", "2030-01-16T08:00:00.000Z", "09:00 CET"),
    ("2030-07-15", "2030-07-15T08:00:00.000Z", "10:00 CEST"),
])
def test_dates_utc_and_berlin_dst(date, start, clock):
    def handler(request):
        assert request.url.params["date"] == start[:10]
        return httpx.Response(200, json={
            "date": start[:10], "timeZone": "Europe/Berlin",
            "slots": [{"startAt": start, "endAt": start.replace("08:00", "08:30")}],
        })
    result = run(make_service(handler), date=date)
    assert result["slots"][0]["startAt"] == start
    assert result["slots"][0]["berlin_start"] == clock
    assert result["total_slots"] == 1


def test_empty_day_and_past_slots_are_not_backend_errors():
    for slots in ([], [{"startAt": "2030-01-14T08:00:00Z", "endAt": "2030-01-14T08:30:00Z"}]):
        payload = {"date": "2030-01-14", "timeZone": "Europe/Berlin", "slots": slots}
        result = run(make_service(lambda request: httpx.Response(200, json=payload)), date="2030-01-14")
        assert result["status"] == "no_availability"
        assert result["slots"] == []


def test_month_calendar_is_preserved():
    days = [{"date": f"2030-02-{day:02}", "available": day == 4} for day in range(1, 29)]
    def handler(request):
        assert request.url.path.endswith("/calendar")
        assert request.url.params["month"] == "2030-02"
        return httpx.Response(200, json={"month": "2030-02", "timeZone": "Europe/Berlin", "days": days})
    result = run(make_service(handler), month="2030-02")
    assert result["days"] == days
    assert result["status"] == "available"


@pytest.mark.parametrize("next_date", [None, "2030-01-16"])
def test_next_available_uses_summary_then_daily_slots(next_date):
    paths = []
    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("availability-summary"):
            return httpx.Response(200, json=[{
                "doctorId": DOCTOR["_id"], "slug": DOCTOR["slug"], "nextAvailableDate": next_date,
            }])
        return httpx.Response(200, json={
            "date": next_date, "timeZone": "Europe/Berlin", "slots": [{
                "startAt": "2030-01-16T08:00:00Z", "endAt": "2030-01-16T08:30:00Z",
            }],
        })
    result = run(make_service(handler))
    assert result["date"] == next_date
    assert result["search_window_days"] == 30
    assert len(paths) == (2 if next_date else 1)
    assert result["status"] == ("available" if next_date else "no_availability")


@pytest.mark.parametrize("accepting", [False, None])
def test_acceptance_is_not_invented(accepting):
    service = make_service(lambda request: httpx.Response(200, json={
        "date": "2030-01-15", "timeZone": "Europe/Berlin", "slots": [],
    }), {**DOCTOR, "acceptingNewPatients": accepting})
    result = run(service, date="today")
    assert result["accepting_new_patients"] is accepting
    assert ("not accepting" if accepting is False else "unknown") in result["notice"]


@pytest.mark.parametrize("status", [404, 429, 500])
def test_http_errors_are_not_empty_availability(status):
    with pytest.raises(DoctorBackendError):
        run(make_service(lambda request: httpx.Response(status, text="private details")), date="today")


def test_timeout_and_invalid_response():
    def timeout(request):
        raise httpx.ReadTimeout("private details", request=request)
    with pytest.raises(DoctorBackendError):
        run(make_service(timeout), date="today")
    with pytest.raises(InvalidDoctorResponseError):
        run(make_service(lambda request: httpx.Response(200, json={"slots": "invalid"})), date="today")


def test_unknown_doctor_is_distinct_from_no_slots():
    def unexpected_request(request):
        pytest.fail("Availability must not be requested for an unknown slug")
    service = make_service(unexpected_request, {**DOCTOR, "slug": "different-doctor"})
    assert run(service, date="today")["status"] == "doctor_not_found"


def test_tool_artifact_is_exposed_by_chat(monkeypatch):
    from app.scope_guard import ScopeDecision
    monkeypatch.setattr(chatbot, "classify_scope", AsyncMock(
        return_value=ScopeDecision(classification="in_scope"),
    ))
    service = make_service(lambda request: httpx.Response(200, json={
        "date": "2030-01-15", "timeZone": "Europe/Berlin", "slots": [],
    }))
    async def lookup(request):
        return await check_availability(request, service=service, now=NOW)
    monkeypatch.setattr(tools, "get_availability", lookup)
    tool_message = asyncio.run(tools.check_availability.ainvoke({
        "type": "tool_call", "name": "check_availability", "id": "availability-test",
        "args": {"doctor_slug": "fictional-doctor", "date": "today"},
    }))
    assert isinstance(tool_message, ToolMessage)
    assert tool_message.artifact["status"] == "no_availability"
    agent = AsyncMock()
    agent.ainvoke.side_effect = lambda state, config: {"messages": [
        *state["messages"], tool_message, AIMessage(content="No slots are available."),
    ]}
    monkeypatch.setattr(chatbot, "Settings", lambda: service.settings)
    monkeypatch.setattr(chatbot, "create_chat_agent", lambda settings: agent)
    result = asyncio.run(chatbot.respond(ChatRequest(message="Check availability")))
    assert result.availability[0].date == "2030-01-15"
    assert result.searches == []
