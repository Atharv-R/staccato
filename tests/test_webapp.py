"""`staccato web`: the local API that makes and changes songs, with a scripted model."""

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_brain import REQUEST, ScriptedModel, plan_text
from test_revise import ENERGY, reply

from staccato.brain import planner
from staccato.config import Settings
from staccato.studio import backend
from staccato.webapp import Busy, Jobs, create_app, slug

ROOT = Path(__file__).parent.parent


def fake_render(midi: Path, wav: Path, soundfont) -> str:
    wav.write_bytes(b"RIFF")
    return "fluidsynth"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "render_wav", fake_render)
    return Settings(out_dir=tmp_path / "out", runs_log=tmp_path / "runs.jsonl", max_retries=2)


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, source=ROOT / "web", site=tmp_path / "site"))


def model_says(monkeypatch, *replies):
    model = ScriptedModel(*replies)
    monkeypatch.setattr(planner, "model_for", lambda settings: model)
    return model


def events(client, job: str) -> list[dict]:
    response = client.get(f"/api/jobs/{job}")
    assert response.headers["content-type"].startswith("text/event-stream")
    lines = response.text.splitlines()
    return [json.loads(line.removeprefix("data: ")) for line in lines if line.startswith("data: ")]


def run(client, url: str, text: str) -> list[dict]:
    response = client.post(url, json={"text": text})
    assert response.status_code == 202, response.text
    return events(client, response.json()["job"])


def test_the_page_and_an_empty_gallery(client):
    assert "Staccato" in client.get("/").text
    assert client.get("/app.js").status_code == 200
    assert client.get("/gallery.json").json() == {"songs": []}
    assert client.get("/secrets.txt").status_code == 404
    assert client.get("/api/health").json() == {"model": Settings().model}


def test_make_a_song(client, monkeypatch):
    model_says(monkeypatch, plan_text())
    got = run(client, "/api/songs", REQUEST)
    assert any("Try 1: passed every rule" in e.get("say", "") for e in got)
    song = got[-1]["done"]
    assert song["local"] and song["prompt"] == REQUEST
    assert song["made"]["by"] == "fake/scripted" and len(song["made"]["tries"]) == 1
    assert song["files"]["audio"] == f"local/{song['id']}/audio.wav"
    for path in song["files"].values():
        assert client.get(f"/{path}").status_code == 200, path
    assert [s["id"] for s in client.get("/api/songs").json()["songs"]] == [song["id"]]


def test_change_a_song(client, monkeypatch):
    model_says(monkeypatch, plan_text(), reply("/sections/2", ENERGY, message="bigger outro"))
    song = run(client, "/api/songs", REQUEST)[-1]["done"]
    got = run(client, f"/api/songs/{song['id']}/revisions", "bigger outro")
    changed = got[-1]["done"]
    assert changed["id"] == f"{song['id']}-r1"
    assert changed["revision"]["of"] == song["id"]
    assert changed["revision"]["target"] == "/sections/2"
    assert changed["revision"]["changed"] == ["/sections/2/energy"]
    assert {"say": "The model: bigger outro"} in got
    songs = client.get("/api/songs").json()["songs"]
    assert {s["id"] for s in songs} == {song["id"], changed["id"]}


def test_a_plan_that_never_passes_is_reported(client, monkeypatch):
    model_says(monkeypatch, "{}", "{}", "{}")
    got = run(client, "/api/songs", REQUEST)
    assert "failed" in got[-1] and "every try" in got[-1]["failed"]
    assert client.get("/api/songs").json() == {"songs": []}


def test_changing_a_song_that_is_not_there(client):
    assert client.post("/api/songs/nothing/revisions", json={"text": "louder"}).status_code == 404
    assert client.post("/api/songs/Bad_Id/revisions", json={"text": "louder"}).status_code == 404


def test_requests_are_checked(client):
    assert client.post("/api/songs", json={"text": "hi"}).status_code == 422
    assert client.get("/api/jobs/nope").status_code == 404


def test_other_sites_cannot_start_jobs(client):
    response = client.post(
        "/api/songs", json={"text": REQUEST}, headers={"Origin": "https://example.com"}
    )
    assert response.status_code == 403


def test_one_job_at_a_time():
    jobs, release = Jobs(), threading.Event()
    first = jobs.start("first", lambda job: release.wait(5) and {})
    with pytest.raises(Busy, match="first"):
        jobs.start("second", lambda job: {})
    release.set()
    for _ in range(100):
        if first.done:
            break
        threading.Event().wait(0.01)
    assert first.done
    assert jobs.start("third", lambda job: {}).what == "third"


def test_slug():
    assert slug("Rainy Window!") == "rainy-window"
    assert slug("???") == "song"


# --- chatting with the agent -----------------------------------------------------------


def chat_step(action: str, **fields) -> str:
    return json.dumps({"action": action, "message": "On it.", **fields})


def test_a_chat_makes_a_song_and_keeps_the_conversation(client, monkeypatch):
    model_says(monkeypatch, chat_step("make", request=REQUEST), plan_text())
    chat = client.post("/api/chats").json()
    assert chat["messages"] == [] and chat["songs"] == []
    got = run(client, f"/api/chats/{chat['id']}/messages", "a sad lo-fi beat")
    assert {"say": "On it."} in got
    done = got[-1]["done"]
    assert done["message"]["action"] == "make" and done["message"]["text"].startswith("Here's")
    assert done["song"]["id"] == done["current"] == done["message"]["song"]
    saved = client.get(f"/api/chats/{chat['id']}").json()  # kept on disk
    assert [m["role"] for m in saved["messages"]] == ["user", "assistant"]
    assert saved["songs"] == [done["song"]["id"]]


def test_a_chat_answers_without_making_anything(client, monkeypatch):
    model_says(monkeypatch, chat_step("ask", options=["lo-fi", "pop"]))
    chat = client.post("/api/chats").json()
    done = run(client, f"/api/chats/{chat['id']}/messages", "hi")[-1]["done"]
    assert done["song"] is None and done["message"]["options"] == ["lo-fi", "pop"]


def test_chats_and_songs_that_do_not_exist(client):
    assert client.get("/api/chats/0123456789ab").status_code == 404
    assert client.get("/api/chats/..%2Fsecrets").status_code == 404
    chat = client.post("/api/chats").json()
    response = client.post(
        f"/api/chats/{chat['id']}/messages", json={"text": "faster", "song": "nope"}
    )
    assert response.status_code == 404
