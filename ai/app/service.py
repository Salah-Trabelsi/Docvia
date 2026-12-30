"""Application entry point for trusted chat callers."""

from app.chatbot import respond
from app.schemas import ChatRequest, ChatResponse


async def handle_chat(request: ChatRequest) -> ChatResponse:
    return await respond(request)
