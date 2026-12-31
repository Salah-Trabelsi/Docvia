"""Bounded, stateless conversation orchestration."""

import asyncio
import logging

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.config import Settings
from app.langgraph_llm_service import create_chat_agent
from app.schemas import ChatRequest, ChatResponse, DoctorSearchResponse
from app.availability_schemas import AvailabilityResult
from app.booking_schemas import BookingPreparation
from app.scope_guard import classify_scope, SCOPE_REDIRECT
from app.services.docvia_api_service import DoctorBackendError
from app.conversation_dates import booking_messages, resolve_turn_date, turn_date

logger = logging.getLogger(__name__)


class ChatServiceError(RuntimeError):
    """Safe public message; never includes provider errors or request content."""


async def respond(request: ChatRequest) -> ChatResponse:
    messages = [
        HumanMessage(content=item.content) if item.role == "user"
        else AIMessage(content=item.content)
        for item in request.history
    ]
    messages.append(HumanMessage(content=request.message))
    stage = "initialization"
    conversation = tuple(
        (item.role, item.content) for item in request.history
    ) + (("user", request.message),)
    date_token = turn_date.set(resolve_turn_date(conversation))
    booking_token = booking_messages.set(conversation)
    try:
        async with asyncio.timeout(60):
            stage = "scope_classification"
            decision = await classify_scope(request)
            if decision.classification != "in_scope":
                return ChatResponse(message=SCOPE_REDIRECT)
            stage = "agent_execution"
            agent = create_chat_agent(Settings())
            result = await agent.ainvoke(
                {"messages": messages},
                config={"recursion_limit": 16},
            )
        stage = "response_processing"
        # Only inspect messages generated this turn, not caller-provided history.
        generated = result["messages"][len(messages):]
        if not generated or not isinstance(generated[-1], AIMessage):
            raise ChatServiceError("I couldn't complete that response. Please try again.")
        final = generated[-1]
        if final.tool_calls:
            raise ChatServiceError("I couldn't complete that search. Please try again.")
        text = final.content if isinstance(final.content, str) else "\n".join(
            block["text"] for block in final.content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        )
        if not text.strip():
            raise ChatServiceError("I couldn't complete that response. Please try again.")
        searches = [
            DoctorSearchResponse.model_validate(item.artifact)
            for item in generated
            if isinstance(item, ToolMessage) and item.name == "search_doctors"
            and item.artifact is not None
        ]
        # Empty exploratory calls are not a separate user-visible conclusion when
        # another call found doctors. Keep the model's prose tied to these artifacts.
        successful_searches = [search for search in searches if search.doctors]
        if successful_searches:
            searches = successful_searches
        if any(isinstance(item, ToolMessage) and item.status == "error" for item in generated):
            logger.warning("Chat failed: stage=tool_result category=tool_error")
            raise ChatServiceError("I couldn't complete that search. Please try again.")
        availability = [
            AvailabilityResult.model_validate(item.artifact)
            for item in generated
            if isinstance(item, ToolMessage) and item.name == "check_availability"
            and item.artifact is not None
        ]
        preparations = [
            BookingPreparation.model_validate(item.artifact)
            for item in generated
            if isinstance(item, ToolMessage) and item.name == "prepare_booking"
            and item.artifact is not None
        ]
        # Preserve the agent reply; structured cards use validated artifacts only.
        return ChatResponse(
            message=text.strip(), searches=searches, availability=availability,
            booking_proposals=[item.proposal for item in preparations if item.proposal is not None],
        )
    except DoctorBackendError as error:
        logger.warning("Chat failed: stage=%s category=%s", stage, type(error).__name__)
        raise ChatServiceError(
            "Doctor search is temporarily unavailable. Please try again shortly."
        ) from None
    except ChatServiceError:
        raise
    except Exception as exc:
        logger.warning("Chat failed: stage=%s category=%s", stage, type(exc).__name__)

        raise ChatServiceError(
            "The assistant is temporarily unavailable. Please try again shortly."
        ) from None
    finally:
        booking_messages.reset(booking_token)
        turn_date.reset(date_token)
