"""Summary accuracy without HTTP, provider calls or live doctor data."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app import chatbot
from app.availability_schemas import AvailabilityResult, BerlinSlot, CalendarDay
from app.availability_summary import summarize_availability
from app.schemas import ChatRequest


def available(**overrides):
    data = dict(
        doctor_slug="fictional-doctor", doctor_name="Fictional Doctor",
        mode="date", status="available", date="2030-01-15", total_slots=1,
        accepting_new_patients=True,
        slots=[BerlinSlot(
            startAt="2030-01-15T08:00:00Z", endAt="2030-01-15T08:30:00Z",
            berlin_date="2030-01-15", berlin_start="09:00 CET", berlin_end="09:30 CET",
        )],
    )
    return AvailabilityResult(**{**data, **overrides})


@pytest.mark.parametrize("mode,count", [("date", 1), ("next", 30)])
def test_counts_total_start_times_not_visible_slots_or_endpoints(mode, count):
    result = available(mode=mode, total_slots=count)
    text = summarize_availability([result], [])
    unit = "start time" if count == 1 else "start times"
    assert text == f"Dr. Fictional Doctor — 2030-01-15: {count} available appointment {unit}."
    assert "09:00" not in text and "09:30" not in text
    assert "demo" not in text.lower()


def test_no_slots_and_bounded_next_window():
    empty = available(status="no_availability", slots=[], total_slots=0)
    assert summarize_availability([empty], []) == (
        "Dr. Fictional Doctor — 2030-01-15: no available appointment start times returned."
    )
    next_result = empty.model_copy(update={"mode": "next", "date": None, "search_window_days": 30})
    assert "within the 30-day search window" in summarize_availability([next_result], [])


def test_month_counts_dates_not_start_times():
    result = available(mode="month", month="2030-01", date=None, slots=[], total_slots=0,
                       days=[CalendarDay(date="2030-01-15", available=True),
                             CalendarDay(date="2030-01-16", available=False)])
    assert summarize_availability([result], []) == "Dr. Fictional Doctor — 2030-01: 1 available date."


def test_restriction_and_unknown_doctor_are_not_bookability_claims():
    assert summarize_availability([available(accepting_new_patients=False)], []).endswith("Not accepting new patients.")
    result = available(status="doctor_not_found", doctor_name=None, slots=[], total_slots=0)
    assert summarize_availability([result], []) == "Doctor (fictional-doctor): doctor not found in the active directory."


def test_inconsistent_count_fails_instead_of_inventing_a_count():
    with pytest.raises(ValueError):
        summarize_availability([available(total_slots=0)], [])


def test_chat_preserves_natural_prose_and_keeps_artifact(monkeypatch):
    from app.scope_guard import ScopeDecision
    monkeypatch.setattr(chatbot, "classify_scope", AsyncMock(
        return_value=ScopeDecision(classification="in_scope"),
    ))
    artifact = available().model_dump(mode="json")
    invoke = AsyncMock(side_effect=lambda state, config: {"messages": [
        *state["messages"],
        ToolMessage(content="availability", name="check_availability",
                    tool_call_id="synthetic", artifact=artifact),
        AIMessage(content="There is one start time for Dr. Fictional Doctor on 15 January. Does that day suit you?"),
    ]})
    monkeypatch.setattr(chatbot, "Settings", lambda: None)
    monkeypatch.setattr(chatbot, "create_chat_agent", lambda settings: SimpleNamespace(ainvoke=invoke))
    response = asyncio.run(chatbot.respond(ChatRequest(message="Check availability")))
    assert response.message == "There is one start time for Dr. Fictional Doctor on 15 January. Does that day suit you?"
    assert response.availability[0].model_dump(mode="json") == artifact
    assert response.searches == []
