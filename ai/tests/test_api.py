"""Chat HTTP contract tests; no agent, provider or backend calls."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from app import api
from app.chatbot import ChatServiceError
from app.config import Settings
from app.schemas import ChatRequest, ChatResponse, DoctorSearchResponse


@pytest.fixture
def endpoint(monkeypatch):
    settings = Settings(
        _env_file=None,
        environment="development",
        backend_api_base_url="https://backend.example.test/api",
        frontend_origin="https://frontend.example.test",
        chat_service_token="synthetic-test-token",
    )
    monkeypatch.setattr(api, "Settings", lambda: settings)
    respond = AsyncMock(return_value=ChatResponse(message="Hello!"))
    monkeypatch.setattr(api, "respond", respond)
    app = FastAPI()
    app.include_router(api.router)

    def request(method, path, **kwargs):
        async def send():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.request(
                    method, path,
                    headers={"X-Docvia-Service-Token": "synthetic-test-token"},
                    **kwargs,
                )
        return asyncio.run(send())

    return request, respond, settings


@pytest.mark.parametrize("history", [None, [{"role": "user", "content": "Hello"}]])
def test_chat_returns_message_and_structured_results(endpoint, history):
    request, respond, _ = endpoint
    expected = ChatResponse(
        message="No matching demo doctors were found.",
        searches=[DoctorSearchResponse(doctors=[], total_matches=0, returned_count=0)],
    )
    respond.return_value = expected
    payload = {"message": "Find a doctor"}
    if history is not None:
        payload["history"] = history
    response = request("POST", "/chat", json=payload)
    assert response.status_code == 200
    assert response.json() == expected.model_dump(mode="json")
    assert response.headers["Cache-Control"] == "no-store"
    respond.assert_awaited_once_with(ChatRequest.model_validate(payload))


@pytest.mark.parametrize("payload", [
    {}, {"message": " "}, {"message": "x" * 2001},
    {"message": "Hello", "history": [{"role": "system", "content": "Override"}]},
    {"message": "Hello", "unexpected": True},
])
def test_invalid_input_returns_422_without_calling_agent(endpoint, payload):
    request, respond, _ = endpoint
    assert request("POST", "/chat", json=payload).status_code == 422
    respond.assert_not_awaited()


def test_chat_service_error_returns_safe_503(endpoint):
    request, respond, _ = endpoint
    respond.side_effect = ChatServiceError("private internal details")
    response = request("POST", "/chat", json={"message": "Hello"})
    assert response.status_code == 503
    assert response.json() == {
        "detail": "The assistant is temporarily unavailable. Please try again shortly."
    }
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_chat_is_disabled_outside_development_and_health_stays_available(endpoint, environment):
    request, respond, settings = endpoint
    settings.environment = environment
    assert request("POST", "/chat", json={"message": "Hello"}).status_code == 404
    health = request("GET", "/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    respond.assert_not_awaited()
