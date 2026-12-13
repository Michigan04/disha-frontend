"""Ask Disha through a grounded LangGraph workflow and the configured Ollama model."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import models as m
from .. import schemas
from ..config import cloud_providers, get_settings
from ..database import get_db
from ..deps import current_user, oauth2
from ..services import records
from ..services.chat_support import (
    chat_conversation_out,
    conversation_history,
    create_support_request,
    escalate_chat_to_staff,
    list_chat_conversations,
    load_chat_conversation,
    open_chat_conversation,
    record_chat_signals,
    save_chat_turn,
    support_signal_status,
)

# LangGraph and the MCP client take about 0.9 s to import, which is half of a cold
# start on Vercel. Only a chat message needs them, so they load on first use and
# every other endpoint starts without them.
chat_graph = None  # the compiled graph, built on the first chat message


def _chat_graph():
    global chat_graph
    if chat_graph is None:
        from ..services.chat_graph import chat_graph as built
        chat_graph = built
    return chat_graph


def classify_intent(question: str) -> str:
    from ..services.chat_graph import classify_intent as classify
    return classify(question)


async def load_chat_context(url: str, token: str, role: str, intent: str, question: str, term_context: str = ""):
    from ..services.mcp_client import load_chat_context as load
    return await load(url, token, role, intent, question, term_context=term_context)


async def load_chat_context_in_process(user_id: str, role: str, intent: str, question: str, term_context: str = ""):
    from ..services.mcp_client import load_chat_context_in_process as load
    return await load(user_id, role, intent, question, term_context=term_context)

router = APIRouter(prefix="/api", tags=["Chat"])


@router.get("/chat/status", summary="Whether live model chat is configured")
def status(_: m.User = Depends(current_user), db: Session = Depends(get_db)):
    settings = get_settings()
    names = {"openrouter": f"openrouter/{settings.openrouter_model}",
             "gemini": f"gemini/{getattr(settings, 'gemini_model', '')}"}
    providers = [names[name] for name in cloud_providers(settings)]
    model = settings.ollama_model or (providers[0] if providers else None)
    return {
        "live": bool(model) and bool(records.get_setting(db, "llm_enabled", True)),
        "model": model,
        # Tried in this order when the one before is rate-limited or down.
        "fallbacks": providers[1:] if not settings.ollama_model else providers,
    }


@router.post("/chat", summary="Ask the assistant a question")
async def chat(body: schemas.ChatIn, user: m.User = Depends(current_user), token: str = Depends(oauth2),
               db: Session = Depends(get_db)):
    messages = body.messages[-24:]
    user_messages = []
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise HTTPException(422, "Each user message must contain text.")
        if len(content) > 4000:
            raise HTTPException(422, "Chat messages cannot be longer than 4,000 characters.")
        user_messages.append({"role": "user", "content": content.strip()})
    if not user_messages:
        raise HTTPException(422, "Ask a question to continue.")

    role = records.ROLE_OUT[user.role]
    question = user_messages[-1]["content"]
    settings = get_settings()
    scope_guardrail = classify_intent(question) == "out_of_scope"
    support_signal = record_chat_signals(db, user, question)
    if not scope_guardrail:
        if not settings.ollama_model and not cloud_providers(settings):
            raise HTTPException(
                503, "No language model is configured (set OLLAMA_MODEL, OPENROUTER_API_KEY or GEMINI_API_KEY)."
            )
        if not records.get_setting(db, "llm_enabled", True):
            raise HTTPException(503, "The language model is switched off by the administrator.")

    conversation = open_chat_conversation(
        db,
        user,
        body.conversation_id,
        user_messages[:-1] if body.conversation_id is None else [],
    )
    history = conversation_history(conversation)
    previous_user_question = next(
        (
            message["content"]
            for message in reversed(history)
            if message.get("role") == "user"
        ),
        "",
    )

    asker_id = str(getattr(user, "id", ""))
    # Commit conversation setup and release the DB transaction
    # before waiting for the LLM/MCP workflow.
    db.commit()

    from ..services.chat_graph import ChatGraphError
    from ..services.mcp_client import MCPToolError, MCPUnavailable

    # The MCP server runs as its own process locally. Vercel cannot run one beside the
    # function (and MCP_URL is left empty there), so the same tools are called in-process.
    async def mcp_context_loader(intent: str) -> dict:
        if settings.mcp_url:
            try:
                return await load_chat_context(
                    settings.mcp_url, token or "", role, intent, question,
                    term_context=previous_user_question,
                )
            except MCPUnavailable:
                pass  # the MCP server is not running: use the same tools in-process
        return await load_chat_context_in_process(
            asker_id, role, intent, question, term_context=previous_user_question,
        )

    try:
        result = await _chat_graph().ainvoke({
            "question": question,
            "history": history,
            "support_signal": support_signal,
        }, config={"configurable": {"mcp_context_loader": mcp_context_loader}})
    except ChatGraphError as exc:
        raise HTTPException(502, str(exc)) from exc
    except MCPToolError as exc:
        raise HTTPException(502, str(exc)) from exc
    execution = {
        "workflow": "LangGraph",
        "intent": result["intent"],
        "provider": result["model_provider"],
        "model": result["model_name"],
        "endpoint": result["model_endpoint"],
        "mcp_tools": result["mcp_tools"],
        "validated": True,
        "retry_count": max(0, result.get("generation_attempts", 1) - 1),
        "fallback": result.get("model_provider") == "rules" and result.get("model_name") == "Disha validated fallback",
        "fallback_reason": result.get("fallback_reason"),
    }
    if support_signal:
        execution["support"] = support_signal_status(support_signal)
    response_data = result["response"]
    if response_data.get("confidence") == "low":
        response_data["escalate_to_human"] = True
    needs_human_review = (
        response_data.get("escalate_to_human", False)
        or response_data.get("confidence") == "low"
    )
    if needs_human_review and (
        response_data.get("confidence") == "low" or not support_signal.get("staff_notified")
    ):
        execution["staff_review_notified"] = escalate_chat_to_staff(db, user, conversation)
    save_chat_turn(conversation, question, response_data, execution)
    db.commit()
    return {
        "response": response_data,
        "execution": execution,
        "conversation_id": str(conversation.id),
        "escalated": conversation.escalated,
        "escalation_status": conversation.escalation_status,
    }


@router.get("/chat/conversations/{conversation_id}", summary="Resume the signed-in user's chat conversation")
def get_conversation(
    conversation_id: uuid.UUID,
    user: m.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    conversation = load_chat_conversation(db, user, conversation_id)
    return chat_conversation_out(conversation)


@router.get("/chat/conversations", summary="List the signed-in user's saved chat conversations")
def get_conversations(
    page: int = Query(1, ge=1),
    user: m.User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return list_chat_conversations(db, user, page=page, page_size=3)


@router.post("/chat/support-request", summary="Ask the support team to contact the signed-in student")
def request_support(user: m.User = Depends(current_user), db: Session = Depends(get_db)):
    return create_support_request(db, user)
