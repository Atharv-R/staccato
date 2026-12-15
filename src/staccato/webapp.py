"""`staccato web`: the gallery page, plus making and changing songs from the browser.

It runs on this computer only (127.0.0.1) and serves the page straight from web/, the
gallery's songs from site/ (if built), and songs made here from out/web/<id>/. Making a
song takes a minute on a local model, so each make or change runs as a job in a thread,
and the page follows its progress as a stream of server-sent events. One job runs at a
time, as a local model can only answer one request at a time anyway.

    GET  /api/health                  which model is in use
    GET  /api/songs                   songs made here, newest first
    POST /api/songs                   {"text": ...} make a song; returns its job
    POST /api/songs/{id}/revisions    {"text": ...} change a song; returns its job
    GET  /api/jobs/{id}               the job's progress, as server-sent events
    POST /api/chats                   start a chat with the agent
    GET  /api/chats/{id}              a chat: its messages and its current song
    POST /api/chats/{id}/messages     {"text": ..., "song": ...} say something; returns its
                                      job, whose result is the reply (and the song it made)

FastAPI documents the API at /docs.
"""

import asyncio
import json
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from staccato.agent import Agent, Chat
from staccato.config import Settings
from staccato.gallery import PAGE_FILES
from staccato.library import Library, change_song, make_song, slug

__all__ = ["Busy", "Jobs", "Library", "create_app", "slug"]


class Ask(BaseModel):
    text: str = Field(min_length=3, max_length=500, description="the request, in plain English")


class Say(BaseModel):
    text: str = Field(min_length=1, max_length=1000, description="what the person says")
    song: str | None = Field(
        None, description="the song the person picked to talk about, if not the chat's own"
    )


class Started(BaseModel):
    job: str = Field(description="follow it at /api/jobs/{job}")


# --- chats ----------------------------------------------------------------------------


CHAT_ID = re.compile(r"^[a-f0-9]{12}$")


class Chats:
    """Chats with the agent, kept on disk (out/chats/<id>.json) so a reload keeps them."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)

    def new(self) -> Chat:
        chat = Chat()
        self.save(chat)
        return chat

    def get(self, chat_id: str) -> Chat:
        path = self.folder / f"{chat_id}.json"
        if not CHAT_ID.match(chat_id) or not path.exists():
            raise KeyError(chat_id)
        return Chat.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, chat: Chat) -> None:
        (self.folder / f"{chat.id}.json").write_text(chat.model_dump_json(indent=1), "utf-8")


def chat_turn(chat: Chat, said: Say, settings: Settings, library: Library, chats: Chats, job):
    """One message to the agent, as a job: the reply, and the song if it made or changed one."""
    reply = Agent(settings, library).turn(chat, said.text, say=job.say, song=said.song)
    chats.save(chat)
    song = library.find(reply.song)[1] if reply.song else None
    return {"message": reply.model_dump(), "song": song, "current": chat.song}


# --- jobs -----------------------------------------------------------------------------


@dataclass
class Job:
    id: str
    what: str
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False

    def say(self, text: str) -> None:
        self.events.append({"say": text})


class Busy(Exception):
    pass


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.all: dict[str, Job] = {}
        self.running: Job | None = None

    def start(self, what: str, work: Callable[[Job], dict]) -> Job:
        with self.lock:
            if self.running and not self.running.done:
                raise Busy(self.running.what)
            job = Job(uuid.uuid4().hex[:10], what)
            self.all[job.id] = job
            self.running = job
        threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        return job

    @staticmethod
    def _run(job: Job, work: Callable[[Job], dict]) -> None:
        try:
            job.events.append({"done": work(job)})
        except Exception as e:  # anything that stops the job goes back to the page
            job.events.append({"failed": str(e) or type(e).__name__})
        finally:
            job.done = True


# --- the app --------------------------------------------------------------------------


def create_app(
    settings: Settings, source: Path = Path("web"), site: Path = Path("site")
) -> FastAPI:
    app = FastAPI(
        title="Staccato",
        summary="Make and change theory-checked songs from plain English, on this computer.",
    )
    library = Library(settings.out_dir / "web", site)
    chats = Chats(settings.out_dir / "chats")
    jobs = Jobs()

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # Another site open in the browser must not start jobs on this computer.
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlparse(origin).netloc != request.url.netloc:
            return JSONResponse({"detail": "requests from other sites are refused"}, 403)
        return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"model": settings.model}

    @app.get("/api/songs")
    def songs() -> dict[str, list[dict[str, Any]]]:
        return {"songs": library.songs()}

    def start(what: str, work: Callable[[Job], dict]) -> Started:
        try:
            return Started(job=jobs.start(what, work).id)
        except Busy as e:
            raise HTTPException(409, f"busy with {e}; try again when it finishes") from e

    @app.post("/api/songs", status_code=202)
    def make(ask: Ask) -> Started:
        return start(
            f"making “{ask.text}”", lambda job: make_song(ask.text, settings, library, job.say)
        )

    @app.post("/api/songs/{song_id}/revisions", status_code=202)
    def change(song_id: str, ask: Ask) -> Started:
        try:
            library.find(song_id)
        except KeyError as e:
            raise HTTPException(404, f"no song '{song_id}'") from e
        return start(
            f"changing {song_id}",
            lambda job: change_song(song_id, ask.text, settings, library, job.say),
        )

    @app.post("/api/chats", status_code=201)
    def new_chat() -> Chat:
        return chats.new()

    @app.get("/api/chats/{chat_id}")
    def get_chat(chat_id: str) -> Chat:
        try:
            return chats.get(chat_id)
        except KeyError as e:
            raise HTTPException(404, f"no chat '{chat_id}'") from e

    @app.post("/api/chats/{chat_id}/messages", status_code=202)
    def say(chat_id: str, said: Say) -> Started:
        chat = get_chat(chat_id)
        if said.song:
            try:
                library.find(said.song)
            except KeyError as e:
                raise HTTPException(404, f"no song '{said.song}'") from e
        return start(
            "answering a message",
            lambda job: chat_turn(chat, said, settings, library, chats, job),
        )

    @app.get("/api/jobs/{job_id}")
    async def follow(job_id: str) -> StreamingResponse:
        job = jobs.all.get(job_id)
        if job is None:
            raise HTTPException(404, f"no job '{job_id}'")

        async def events():
            sent = 0
            while True:
                while sent < len(job.events):
                    yield f"data: {json.dumps(job.events[sent])}\n\n"
                    sent += 1
                if job.done and sent == len(job.events):
                    return
                await asyncio.sleep(0.2)

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(source / "index.html")

    @app.get("/{name}", include_in_schema=False)
    def page_file(name: str):
        if name in PAGE_FILES:
            return FileResponse(source / name)
        if name == "gallery.json":
            index = {"songs": library.gallery()}
            if (site / "listen" / "index.html").exists():
                index["listen"] = "listen/"
            return index
        raise HTTPException(404)

    app.mount("/songs", StaticFiles(directory=site / "songs", check_dir=False))
    app.mount("/listen", StaticFiles(directory=site / "listen", html=True, check_dir=False))
    app.mount("/local", StaticFiles(directory=library.folder))
    return app
