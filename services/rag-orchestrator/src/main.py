from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import conversation_store
import log_rag
import pythia_client
import rag
from athena_client import UpstreamError
from fastapi import FastAPI, HTTPException
from models import (
    AnswerRequest,
    AnswerResponse,
    AppendTurnRequest,
    AppendTurnResponse,
    AskLogsRequest,
    AskRequest,
    AskResponse,
    ConversationListResponse,
    ConversationResponse,
    ConversationSummary,
    ConversationTurn,
    GenerateRequest,
    GenerateResponse,
    GenerateTextRequest,
    GenerateTextResponse,
    HealthResponse,
    ThreadListResponse,
    ThreadResponse,
)

from shared.correlation import CorrelationIdMiddleware
from shared.log_config import setup_logging
from shared.metrics import MetricsMiddleware, metrics_handler

setup_logging("rag-orchestrator")
logger = logging.getLogger("rag-orchestrator")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting rag-orchestrator...")
    yield
    logger.info("Shutting down rag-orchestrator...")


app = FastAPI(
    title="rag-orchestrator",
    description="RAG and LLM orchestration extracted from Hestia",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(MetricsMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_route("/metrics", metrics_handler, include_in_schema=False)


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse()


@app.post("/rag/answer", response_model=AnswerResponse)
async def answer(body: AnswerRequest):
    try:
        result = await rag.answer(
            body.question, history=[turn.model_dump() for turn in body.history]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return AnswerResponse(**result)


@app.post("/query", response_model=AnswerResponse)
async def query(body: AnswerRequest):
    """Canonical internal RAG query endpoint (COM-811).

    Retrieval, prompt assembly, and Pythia generation all happen inside
    rag-orchestrator; callers send a question and optional history.
    """
    try:
        result = await rag.answer(
            body.question, history=[turn.model_dump() for turn in body.history]
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return AnswerResponse(**result)


@app.post("/rag/ask", response_model=AskResponse)
async def ask(body: AskRequest):
    history = [turn.model_dump() for turn in body.history]
    if body.conversation_id and not history:
        try:
            history = [
                {"question": turn.get("question", ""), "answer": turn.get("answer", "")}
                for turn in await conversation_store.get_conversation(
                    body.conversation_id
                )
            ]
        except Exception as exc:
            logger.warning("failed to load conversation history: %s", exc)
    try:
        result = await rag.answer(body.question, history=history)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    conversation_id = body.conversation_id
    try:
        stored = await conversation_store.append_turn(
            body.question,
            result["answer"],
            result["sources"],
            conversation_id=body.conversation_id,
        )
        conversation_id = stored.get("conversation_id")
    except Exception as exc:
        logger.warning("failed to persist ask turn: %s", exc)
    return AskResponse(conversation_id=conversation_id, **result)


@app.post("/rag/ask-logs", response_model=AskResponse)
async def ask_logs(body: AskLogsRequest):
    try:
        result = await log_rag.answer_logs(body.question)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return AskResponse(**result)


@app.get("/rag/ask/threads", response_model=ThreadListResponse)
async def ask_threads(q: str | None = None):
    return ThreadListResponse(threads=await conversation_store.list_threads(q))


@app.get("/rag/ask/threads/{thread_id}", response_model=ThreadResponse)
async def ask_thread(thread_id: str):
    thread = await conversation_store.get_thread(thread_id)
    if thread is None:
        raise HTTPException(status_code=404, detail="thread not found")
    return ThreadResponse(thread=thread)


@app.get("/rag/ask/conversations", response_model=ConversationListResponse)
async def ask_conversations():
    items = await conversation_store.list_conversations()
    return ConversationListResponse(
        conversations=[ConversationSummary(**item) for item in items]
    )


@app.get(
    "/rag/ask/conversations/{conversation_id}", response_model=ConversationResponse
)
async def ask_conversation(conversation_id: str):
    turns = await conversation_store.get_conversation(conversation_id)
    if not turns:
        raise HTTPException(status_code=404, detail="conversation not found")
    return ConversationResponse(
        conversation_id=conversation_id,
        turns=[ConversationTurn(**turn) for turn in turns],
    )


@app.post("/rag/conversations/turns", response_model=AppendTurnResponse)
async def append_turn(body: AppendTurnRequest):
    try:
        turn = await conversation_store.append_turn(
            body.question,
            body.answer,
            body.sources,
            conversation_id=body.conversation_id,
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return AppendTurnResponse(turn=turn)


@app.post("/rag/generate-text", response_model=GenerateTextResponse)
async def generate_text(body: GenerateTextRequest):
    try:
        text = await pythia_client.generate_text(body.prompt, system=body.system)
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return GenerateTextResponse(text=text)


@app.post("/rag/generate", response_model=GenerateResponse)
async def generate(body: GenerateRequest):
    try:
        text = await pythia_client.generate(
            body.question,
            body.context,
            history=[turn.model_dump() for turn in body.history],
        )
    except UpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return GenerateResponse(text=text)
