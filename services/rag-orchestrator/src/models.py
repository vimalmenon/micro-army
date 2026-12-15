from pydantic import BaseModel, Field


class ChatTurn(BaseModel):
    question: str
    answer: str


class Source(BaseModel):
    id: str
    title: str


class Action(BaseModel):
    type: str
    target: str


class AskRequest(BaseModel):
    question: str
    history: list[ChatTurn] = Field(default_factory=list)
    conversation_id: str | None = None


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]
    actions: list[Action] = Field(default_factory=list)
    conversation_id: str | None = None


class AskLogsRequest(BaseModel):
    question: str


class ConversationTurn(BaseModel):
    id: str
    conversation_id: str
    question: str
    answer: str
    sources: list[Source]
    created_at: str


class ConversationSummary(BaseModel):
    conversation_id: str
    title: str
    turn_count: int
    created_at: str
    updated_at: str


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummary]


class ConversationResponse(BaseModel):
    conversation_id: str
    turns: list[ConversationTurn]


class Thread(BaseModel):
    id: str
    question: str
    answer: str
    sources: list[Source]
    created_at: str


class ThreadListResponse(BaseModel):
    threads: list[Thread]


class ThreadResponse(BaseModel):
    thread: Thread


class AnswerRequest(BaseModel):
    question: str
    history: list[ChatTurn] = Field(default_factory=list)


class AnswerResponse(BaseModel):
    answer: str
    sources: list[Source]
    actions: list[Action] = Field(default_factory=list)


class GenerateTextRequest(BaseModel):
    prompt: str
    system: str = ""


class GenerateTextResponse(BaseModel):
    text: str


class GenerateRequest(BaseModel):
    question: str
    context: str
    history: list[ChatTurn] = Field(default_factory=list)


class GenerateResponse(BaseModel):
    text: str


class AppendTurnRequest(BaseModel):
    question: str
    answer: str
    sources: list[dict] = Field(default_factory=list)
    conversation_id: str | None = None


class AppendTurnResponse(BaseModel):
    turn: dict


class HealthResponse(BaseModel):
    status: str = "healthy"
    service: str = "rag-orchestrator"
