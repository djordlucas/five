"""Entry point: `uvicorn five.main:app`. The app itself lives in five.api."""

from .api.app import app, cfg

__all__ = ["app", "cfg"]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("five.main:app", host=cfg.api_host, port=cfg.api_port, reload=False)
