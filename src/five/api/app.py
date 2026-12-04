"""Five's HTTP API. Plain FastAPI and JSON; the web UI is served separately
(compose's `ui` service, or `npm --prefix web run dev` on the host) and talks
to this API over HTTP.

There is no sign-in: whoever reaches the API can drive the agent. On the host
five listens on loopback by default; in Docker it is published on every
interface for remote access. Cross-origin writes come from the separate UI,
whitelisted by FIVE_CORS_ORIGINS.
"""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from openai import APIError
from pydantic import BaseModel, Field

from ..agent.chat import Agent, MAX_MESSAGE_CHARS
from ..config import Config, load_config
from ..state.journal import Journal
from ..state.store import Store
from ..llm.client import Llm
from ..llm.queue import BudgetExceeded, CallQueue
from ..agent.loop import AgentLoop
from ..tools.dispatch import Dispatcher
from ..tools.executor import LocalExecutor, PodmanExecutor
from ..tools.selfmod import SelfModification
from ..tools.registry import ToolRegistry


class Status(BaseModel):
    backend: str
    model: str
    endpoint: str
    think: bool
    workspace: str
    busy: bool
    state: str  # "running" | "idle" (paused lands with the tick)
    lastSeq: int


class ChatMessageOut(BaseModel):
    id: int
    at: str
    role: str
    content: str
    thinking: str | None = None
    durationMs: int | None = None


class ChatPage(BaseModel):
    messages: list[ChatMessageOut]


class SayIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)


def create_app(cfg: Config, agent: Agent | None = None, queue: CallQueue | None = None) -> FastAPI:
    queue = queue or CallQueue(cfg.llm_slots, cfg.token_budget_per_run)
    import sqlite3

    cfg.home.mkdir(parents=True, exist_ok=True)
    journal = Journal(sqlite3.connect(cfg.db, check_same_thread=False))
    store = Store(cfg.state_db)
    if agent is not None and agent.journal is None:
        agent.journal = journal
    _selfmod = None
    if agent is None:
        llm = Llm(cfg)
        registry = ToolRegistry(cfg.workspace, store=store)
        executor = PodmanExecutor() if cfg.tool_executor == "podman" else LocalExecutor()
        dispatcher = Dispatcher(registry, cfg.workspace, cfg.tool_slots, executor)
        selfmod = SelfModification(cfg.workspace, store, journal, executor, registry)
        registry.selfmod = selfmod
        _selfmod = selfmod
        loop = AgentLoop(llm, queue, dispatcher, journal, store, max_steps=cfg.max_steps, window_tokens=cfg.context_tokens)
        agent = Agent(cfg, llm, queue, journal, store, loop)
    app = FastAPI(title="five")
    app.state.selfmod = _selfmod

    origins = [o.strip() for o in cfg.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def refuse_foreign_writes(request: Request, call_next):
        # A write from another Origin is refused outright (a cross-site form
        # cannot send JSON, but a script can — CORS alone would not stop it).
        if request.method != "GET":
            origin = request.headers.get("origin")
            if origin and origin not in origins:
                return JSONResponse(status_code=403, content={"error": {"message": "cross-origin write refused"}})
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def value_error(_: Request, err: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": {"message": str(err)}})

    @app.exception_handler(BudgetExceeded)
    async def budget_exceeded(_: Request, err: BudgetExceeded) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": {"message": str(err)}})

    # APIConnectionError and friends are APIError subclasses: one handler covers them.
    @app.exception_handler(APIError)
    async def model_error(_: Request, err: APIError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"error": {"message": f"the model did not answer: {err}"}})

    def page() -> ChatPage:
        return ChatPage(messages=[ChatMessageOut(**m.as_dict()) for m in agent.history()])

    @app.get("/")
    def root() -> dict:
        return {"name": "five", "api": "/api/v1/status", "note": "the web UI is served separately"}

    @app.get("/api/v1/status")
    def status() -> Status:
        return Status(
            backend=cfg.backend,
            model=cfg.model,
            endpoint=cfg.endpoint,
            think=cfg.think,
            workspace=str(cfg.workspace),
            busy=agent.busy,
            state="running" if agent.busy else "idle",
            lastSeq=journal.last_seq(),
        )

    @app.get("/api/v1/chat")
    def chat_history() -> ChatPage:
        return page()

    @app.post("/api/v1/chat")
    async def chat_say(body: SayIn) -> ChatPage:
        await agent.say_async(body.text)
        return page()

    @app.get("/api/v1/approvals")
    def approvals_list(status: str = "pending") -> dict:
        selfmod = getattr(app.state, "selfmod", None)
        return {"approvals": selfmod.pending() if selfmod else []}

    @app.post("/api/v1/approvals/{approval_id}")
    async def approvals_decide(approval_id: str, body: dict) -> dict:
        selfmod = getattr(app.state, "selfmod", None)
        if selfmod is None:
            raise ValueError("self-modification is not wired")
        try:
            return await selfmod.decide(approval_id, str(body.get("decision", "")), str(body.get("by", "person")))
        except Exception as err:
            return JSONResponse(status_code=404, content={"error": {"message": str(err)}})

    @app.get("/api/v1/events")
    def events(after: int = 0, limit: int = 500) -> dict:
        return {"events": journal.after(after, limit), "last": journal.last_seq()}

    @app.post("/api/v1/reset")
    def chat_reset() -> ChatPage:
        agent.reset()
        # A reset is an event, not a seq rollback: seq is a high-water mark.
        journal.append("five", 0, f"reset-{journal.last_seq() + 1}", "reset")
        return page()

    return app


cfg = load_config()
app = create_app(cfg)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("five.main:app", host=cfg.api_host, port=cfg.api_port, reload=False)
