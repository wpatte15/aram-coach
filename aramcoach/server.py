"""HTTP server for the panel."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config


class Question(BaseModel):
    question: str


class Augment(BaseModel):
    name: str


class Stop(BaseModel):
    token: str = ""


def stop_request(coach, token: str, expected: str, stop) -> dict:
    """Answer a newly started coach that asks this one to stop. Returns {ok, why}.

    token: what the caller sent. expected: the token this coach wrote to config.RUN_FILE when it
    started, so only a program that can read that file on this machine can stop it. The panel is
    also reached from other devices, and a request from there must not be able to. stop: called
    to end this process when the answer is yes. A coach that is busy (see Coach.busy) says no.
    """
    if not expected or token != expected:
        return {"ok": False, "why": "the token does not match"}
    busy = coach.busy()
    if busy:
        return {"ok": False, "why": busy}
    stop()
    return {"ok": True, "why": ""}


def create_app(coach, token: str = "", stop=None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/api/shutdown")
    def shutdown(body: Stop):
        return stop_request(coach, body.token, token, stop or (lambda: None))

    @app.get("/")
    def index():
        return FileResponse(config.WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/state")
    def state():
        return coach.view()

    @app.post("/api/refresh")
    def refresh():
        coach.request("the player asked for a fresh plan", urgent=True)
        return {"ok": True}

    @app.post("/api/screen")
    def read_screen():
        coach.read_screen()
        return {"ok": True}

    @app.post("/api/augment")
    def took_augment(body: Augment):
        coach.took_augment(body.name)
        return {"ok": True}

    @app.post("/api/ask")
    def ask(body: Question):
        question = body.question.strip()[:500]
        if not question:
            return {"answer": ""}
        try:
            return {"answer": coach.ask(question)}
        except Exception as exc:
            return {"answer": "", "error": str(exc)}

    return app
