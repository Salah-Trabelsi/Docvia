"""HTTP route definitions."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from app.chatbot import ChatServiceError, respond
from app.config import Settings
from app.schemas import ChatRequest, ChatResponse

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Return liveness without contacting external services."""
    return {"status": "ok"}


def require_chat_caller(
    token: Annotated[str | None, Header(alias="X-Docvia-Service-Token")] = None,
) -> None:
    settings = Settings()
    if settings.environment not in ("development", "production"):
        raise HTTPException(status_code=404, detail="Not found.")
    expected = settings.chat_service_token
    if not expected or not expected.get_secret_value().strip():
        raise HTTPException(status_code=503, detail="Assistant is unavailable.")
    if token is None or not secrets.compare_digest(
        token.encode(), expected.get_secret_value().encode()
    ):
        raise HTTPException(status_code=401, detail="Unauthorized.")


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(require_chat_caller)])
async def chat(request: ChatRequest, response: Response) -> ChatResponse:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await respond(request)
    except ChatServiceError:
        raise HTTPException(
            status_code=503,
            detail="The assistant is temporarily unavailable. Please try again shortly.",
            headers={"Cache-Control": "no-store"},
        ) from None
