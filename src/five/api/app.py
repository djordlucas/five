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
from ..runtime.tick import Ticker


class Status(BaseModel):
    backend: str
    model: str
    endpoint: str
    think: bool
    workspace: str
    busy: bool
    state: str  # "running" | "idle" | "paused"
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
    from ..library import rebuild_index, seed_library

    seed_library(cfg.workspace)
    journal = Journal(sqlite3.connect(cfg.db, check_same_thread=False))
    store = Store(cfg.state_db)
    rebuild_index(cfg.workspace, store)
    embedder = None
    if cfg.embed_endpoint and cfg.embed_model:
        from ..llm.embed import Embedder
        from ..library import index_vectors

        embedder = Embedder(cfg.embed_endpoint, cfg.embed_model, cfg.mistral_api_key)
        try:
            index_vectors(cfg.workspace, store, embedder)
        except Exception:
            embedder = None  # embeddings are optional; word search remains
    if agent is not None and agent.journal is None:
        agent.journal = journal
    _selfmod = None
    executor = None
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
    if embedder is not None and agent is not None and agent.loop is not None:
        agent.loop.dispatcher.registry.embedder = embedder
    ticker = Ticker(cfg, agent, store, journal, executor)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        ticker.start()
        yield
        await ticker.stop()

    app = FastAPI(title="five", lifespan=lifespan)
    app.state.selfmod = _selfmod
    app.state.ticker = ticker

    origins = [o.strip() for o in cfg.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def refuse_foreign_writes(request: Request, call_next):
        # A write whose Origin is a foreign site is refused outright (a
        # cross-site form cannot send JSON, but a script can — CORS alone
        # would not stop it). Browsers send Origin even on same-origin POSTs,
        # and the UI is served on its own port, so "same origin" here means
        # same host name, any port.
        if request.method != "GET":
            origin = request.headers.get("origin")
            if origin:
                from urllib.parse import urlparse

                origin_host = urlparse(origin).hostname or ""
                own_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(":")[0]
                if origin not in origins and origin_host != own_host:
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
            state=ticker.state,
            lastSeq=journal.last_seq(),
        )

    @app.get("/api/v1/chat")
    def chat_history() -> ChatPage:
        return page()

    @app.post("/api/v1/chat")
    async def chat_say(body: SayIn) -> ChatPage:
        if agent.busy:
            # A turn is in flight: queue the message; the tick runs it next.
            store.queued_add(body.text)
            return page()
        await agent.say_async(body.text)
        return page()

    @app.post("/api/v1/pause")
    def pause() -> dict:
        ticker.pause()
        return {"state": ticker.state}

    @app.post("/api/v1/resume")
    def resume() -> dict:
        ticker.resume()
        return {"state": ticker.state}

    @app.get("/api/v1/processes")
    def processes_list() -> dict:
        return {"processes": store.processes_list()}

    @app.get("/api/v1/goals")
    def goals_list() -> dict:
        return {"goals": store.goals_list()}

    @app.post("/api/v1/goals")
    def goals_create(body: dict) -> dict:
        description = str(body.get("description", "")).strip()
        if not description:
            raise ValueError("description must be a non-empty string")
        gid = str(body.get("id", "")).strip() or f"goal-{journal.last_seq() + 1}"
        return store.goal_create(gid, description)

    @app.get("/api/v1/library")
    def library_list(query: str = "") -> dict:
        from ..library import list_docs, search_docs

        if query.strip():
            return {"docs": search_docs(cfg.workspace, query)}
        return {"docs": list_docs(cfg.workspace)}

    @app.get("/api/v1/library/{doc_id}")
    def library_get(doc_id: str) -> dict:
        from ..library import read_doc

        return {"id": doc_id, "content": read_doc(cfg.workspace, doc_id)}

    @app.post("/api/v1/library/{doc_id}")
    def library_put(doc_id: str, body: dict) -> dict:
        from ..library import write_doc

        registry = getattr(getattr(agent, "loop", None), "dispatcher", None)
        registry = getattr(registry, "registry", None)
        embedder = getattr(registry, "embedder", None) if registry is not None else None
        return {"ok": write_doc(cfg.workspace, store, doc_id, str(body.get("content") or ""),
                                overwrite=bool(body.get("overwrite", False)), embedder=embedder)}

    @app.delete("/api/v1/library/{doc_id}")
    def library_del(doc_id: str) -> dict:
        from ..library import delete_doc

        return {"ok": delete_doc(cfg.workspace, store, doc_id)}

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

    @app.get("/api/v1/events/stream")
    async def events_stream(after: int = 0):
        """The journal as an SSE stream: events since `after`, then live ones.
        `seq` is a high-water mark, so a reset arrives as a `reset` event."""
        import asyncio
        import json as _json

        from fastapi.responses import StreamingResponse

        async def gen():
            cursor = after
            while True:
                batch = journal.after(cursor, 500)
                for ev in batch:
                    cursor = ev["seq"]
                    yield f"data: {_json.dumps(ev)}\n\n"
                if not batch:
                    yield ": keepalive\n\n"
                    await asyncio.sleep(0.5)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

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
