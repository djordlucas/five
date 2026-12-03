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

from .agent import Agent, MAX_MESSAGE_CHARS
from .config import Config, load_config
from .llm import Llm
from .queue import BudgetExceeded, CallQueue


class Status(BaseModel):
    backend: str
    model: str
    endpoint: str
    think: bool
    workspace: str
    busy: bool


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
    agent = agent or Agent(cfg, Llm(cfg), queue)
    app = FastAPI(title="five")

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
        )

    @app.get("/api/v1/chat")
    def chat_history() -> ChatPage:
        return page()

    @app.post("/api/v1/chat")
    async def chat_say(body: SayIn) -> ChatPage:
        await agent.say_async(body.text)
        return page()

    @app.post("/api/v1/reset")
    def chat_reset() -> ChatPage:
        agent.reset()
        return page()

    return app


cfg = load_config()
app = create_app(cfg)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("five.main:app", host=cfg.api_host, port=cfg.api_port, reload=False)
