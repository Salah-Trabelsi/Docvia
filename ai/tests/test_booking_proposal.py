"""Read-only proposal tests with fictional data and mocked GET responses."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from app import chatbot, tools
from app.booking_schemas import PrepareBookingRequest
from app.config import Settings
from app.schemas import ChatRequest
from app.scope_guard import ScopeDecision
from app.services.booking_proposal_service import prepare_booking
from app.services.docvia_api_service import DocviaApiService, DoctorBackendError

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
START = "2030-01-15T08:00:00.000Z"
END = "2030-01-15T08:30:00.000Z"
DOCTOR = {
    "_id": "a" * 24, "slug": "fictional-doctor", "firstName": "Fictional",
    "lastName": "Doctor", "specialty": "ENT", "isActive": True,
    "acceptingNewPatients": True,
    "clinic": {"name": "Demo Clinic", "city": "Karlsruhe", "streetAddress": "Example Street 1"},
}


def make_service(*, doctor=None, slots=None, status=200, availability_status=200):
    calls = []
    def handler(request):
        calls.append(request)
        assert request.method == "GET"
        assert request.url.host == "backend.example.test"
        assert "cookie" not in request.headers and "authorization" not in request.headers
        assert "/appointments" not in request.url.path
        if request.url.path == "/api/doctors/fictional-doctor":
            return httpx.Response(status, json=DOCTOR if doctor is None else doctor)
        assert request.url.path == "/api/doctors/fictional-doctor/availability"
        assert request.url.params["date"] == "2030-01-15"
        return httpx.Response(availability_status, json={
            "date": "2030-01-15", "timeZone": "Europe/Berlin",
            "slots": [{"startAt": START, "endAt": END}] if slots is None else slots,
        })
    service = DocviaApiService(Settings(
        _env_file=None, backend_api_base_url="https://backend.example.test/api",
        frontend_origin="https://frontend.example.test",
    ), transport=httpx.MockTransport(handler))
    return service, calls


def run(service, start=START):
    return asyncio.run(prepare_booking(
        PrepareBookingRequest(doctor_slug="fictional-doctor", starts_at=start),
        service=service, now=NOW,
    ))


def test_valid_proposal_resolves_real_fields_and_preserves_server_end():
    service, calls = make_service()
    result = run(service, "2030-01-15T09:00:00+01:00")
    assert result.status == "pending_confirmation"
    proposal = result.proposal
    assert proposal is not None
    assert proposal.doctor_id == DOCTOR["_id"]
    assert proposal.doctor_name == "Fictional Doctor"
    assert proposal.clinic.name == "Demo Clinic"
    assert proposal.clinic.postalCode is None
    assert proposal.startAt == START and proposal.endAt == END
    assert proposal.berlin_date == "2030-01-15"
    assert proposal.berlin_start == "09:00 CET" and proposal.berlin_end == "09:30 CET"
    assert len(calls) == 2
    assert "Nothing is booked" in result.message


@pytest.mark.parametrize("updates", [
    {"doctor_slug": "https://evil.test"}, {"starts_at": "2030-01-15T09:00:00"},
    {"starts_at": "2030-02-30T08:00:00Z"}, {"patient_id": "a" * 24},
    {"jwt": "secret"}, {"cookie": "secret"}, {"confirmed": True},
])
def test_invalid_arguments_and_credentials_rejected(updates):
    with pytest.raises(ValidationError):
        PrepareBookingRequest.model_validate({"doctor_slug": "fictional-doctor", "starts_at": START, **updates})


@pytest.mark.parametrize("start,slots", [
    ("2029-01-15T08:00:00Z", None),
    ("2030-01-15T08:15:00Z", None),
    (START, []),
])
def test_past_non_slot_and_occupied_time_have_no_proposal(start, slots):
    service, _ = make_service(slots=slots)
    result = run(service, start)
    assert result.status == "slot_unavailable"
    assert result.proposal is None


@pytest.mark.parametrize("updates,status", [
    ({"isActive": False}, "doctor_unavailable"),
    ({"acceptingNewPatients": False}, "not_accepting_new_patients"),
    ({"acceptingNewPatients": None}, "not_accepting_new_patients"),
])
def test_unavailable_doctors_are_rejected_before_slot_lookup(updates, status):
    service, calls = make_service(doctor={**DOCTOR, **updates})
    result = run(service)
    assert result.status == status and result.proposal is None
    assert len(calls) == 1


def test_missing_doctor_and_backend_failure_are_distinct():
    service, _ = make_service(status=404)
    assert run(service).status == "doctor_unavailable"
    service, _ = make_service(status=503)
    with pytest.raises(DoctorBackendError):
        run(service)


@pytest.mark.parametrize("options", [
    {"availability_status": 503},
    {"doctor": {**DOCTOR, "_id": "invalid-id"}},
    {"doctor": {**DOCTOR, "slug": "different-doctor"}},
    {"slots": [{"startAt": START, "endAt": "invalid-time"}]},
])
def test_failed_or_invalid_upstream_data_never_produces_a_proposal(options):
    service, _ = make_service(**options)
    with pytest.raises(DoctorBackendError):
        run(service)


def test_network_timeout_remains_a_backend_error():
    service, _ = make_service()
    def timeout(request):
        raise httpx.ReadTimeout("synthetic timeout", request=request)
    service = DocviaApiService(service.settings, transport=httpx.MockTransport(timeout))
    with pytest.raises(DoctorBackendError):
        run(service)


def test_tool_artifact_and_natural_proposal_reply_are_preserved(monkeypatch):
    service, calls = make_service()
    async def prepare(request):
        return await prepare_booking(request, service=service, now=NOW)
    monkeypatch.setattr(tools, "create_booking_proposal", prepare)
    tool_message = asyncio.run(tools.prepare_booking.ainvoke({
        "type": "tool_call", "name": "prepare_booking", "id": "synthetic-proposal",
        "args": {"doctor_slug": "fictional-doctor", "starts_at": START},
    }))
    assert isinstance(tool_message, ToolMessage)
    assert tool_message.artifact["proposal"]["status"] == "pending_confirmation"
    invoke = AsyncMock(side_effect=lambda state, config: {"messages": [
        *state["messages"], tool_message, AIMessage(content="I've prepared your proposal. Nothing is booked yet; please review the details before confirming."),
    ]})
    monkeypatch.setattr(chatbot, "Settings", lambda: service.settings)
    monkeypatch.setattr(chatbot, "classify_scope", AsyncMock(return_value=ScopeDecision(classification="in_scope")))
    monkeypatch.setattr(chatbot, "create_chat_agent", lambda settings: SimpleNamespace(ainvoke=invoke))
    response = asyncio.run(chatbot.respond(ChatRequest(message="Prepare the selected appointment")))
    assert response.booking_proposals[0].status == "pending_confirmation"
    assert "Nothing is booked" in response.message
    assert response.message == "I've prepared your proposal. Nothing is booked yet; please review the details before confirming."
    assert len(calls) == 2
