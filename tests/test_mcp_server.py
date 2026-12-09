"""The MCP server, driven by a real MCP client: in-process, and once over stdio."""

import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from staccato.config import Settings
from staccato.studio import Studio
from staccato.studio.server import build_server

ROOT = Path(__file__).parent.parent
RAINY = "examples/plans/good/lofi_d_minor_rainy_window.json"
POP = "examples/plans/good/pop_c_major_bright_lights.json"
TOOLS = {
    "list_plans", "open_plan", "list_songs", "get_song", "get_clip", "set_clip_notes",
    "set_mix", "set_tempo", "verify", "undo", "export", "get_plan", "revise_plan",
}  # fmt: skip


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)  # plan paths are relative to the repository
    return build_server(Studio(Settings(out_dir=tmp_path, runs_log=tmp_path / "runs.jsonl")))


def run(server, steps):
    """Connect a client to the server and run `steps(client)`."""

    async def main():
        async with Client(server) as client:
            return await steps(client)

    return anyio.run(main)


def test_lists_every_tool(server):
    async def steps(client):
        return {t.name for t in (await client.list_tools()).tools}

    assert run(server, steps) == TOOLS


def test_open_read_edit_and_check(server):
    async def steps(client):
        plans = (await client.call_tool("list_plans", {})).structured_content["result"]
        song = (await client.call_tool("open_plan", {"path": POP})).structured_content
        clip = (
            await client.call_tool(
                "get_clip", {"song_id": song["song_id"], "track": "melody", "clip": "02_verse"}
            )
        ).structured_content
        notes = clip["notes"]
        notes[0]["pitch"] = 65  # F4 over A minor: a clash
        edit = await client.call_tool(
            "set_clip_notes",
            {"song_id": song["song_id"], "track": "melody", "clip": "02_verse", "notes": notes},
        )
        undone = await client.call_tool("undo", {"song_id": song["song_id"]})
        check = await client.call_tool("verify", {"song_id": song["song_id"]})
        return plans, song, clip, edit.structured_content, undone, check.structured_content

    plans, song, clip, edit, undone, check = run(server, steps)
    assert POP in plans
    assert song["key"] == "C major" and [t["name"] for t in song["tracks"]][-1] == "melody"
    assert song["sections"][1] == {"name": "verse", "bar": 5}
    assert clip["names"][0] == "E4" and len(clip["names"]) == len(clip["notes"])
    assert not edit["passed"] and edit["errors"][0]["rule"] == "melody_harmony"
    assert undone.structured_content == {"undone": "notes of melody 02_verse"}
    assert check["passed"]


def test_tempo_against_the_request_comes_back_with_a_fix(server):
    async def steps(client):
        await client.call_tool("open_plan", {"path": RAINY})
        result = await client.call_tool(
            "set_tempo", {"song_id": "lofi_d_minor_rainy_window", "bpm": 90}
        )
        return result.structured_content

    report = run(server, steps)
    [error] = report["errors"]
    assert error["rule"] == "request_honoured"
    assert error["fix"]["patch"] == [{"op": "replace", "path": "/bpm", "value": 80}]
    assert report["accepted"][0]["on_purpose"].startswith("the leading tone")


def test_mistakes_come_back_explained(server):
    async def steps(client):
        missing = await client.call_tool("get_song", {"song_id": "nope"})
        broken = await client.call_tool(
            "open_plan", {"path": "examples/plans/broken/chords_dont_fit.json"}
        )
        return missing, broken

    missing, broken = run(server, steps)
    assert missing.is_error and "no open song 'nope'" in missing.content[0].text
    assert broken.is_error and "does not fit 8 bars" in broken.content[0].text


def test_export_writes_files(server, tmp_path):
    async def steps(client):
        await client.call_tool("open_plan", {"path": RAINY})
        await client.call_tool(
            "set_mix", {"song_id": "lofi_d_minor_rainy_window", "track": "melody", "pan": -0.5}
        )
        result = await client.call_tool("export", {"song_id": "lofi_d_minor_rainy_window"})
        return result.structured_content

    written = run(server, steps)
    assert {Path(p).suffix for p in written.values()} == {".mid", ".json", ".wav"}
    assert all(Path(p).exists() and Path(p).is_relative_to(tmp_path) for p in written.values())


def test_serve_speaks_mcp_over_stdio():
    """The real `staccato serve`, as an MCP client launches it: nothing but protocol
    may reach standard output."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from staccato.cli import main; main(['serve'])"],
        cwd=str(ROOT),
    )

    async def steps(client):
        tools = {t.name for t in (await client.list_tools()).tools}
        song = await client.call_tool("open_plan", {"path": RAINY})
        return tools, song.structured_content["title"]

    tools, title = run(params, steps)
    assert tools == TOOLS and title == "Rainy Window"


def test_revise_plan_through_mcp(server):
    async def steps(client):
        await client.call_tool("open_plan", {"path": RAINY})
        song = "lofi_d_minor_rainy_window"
        plan = (await client.call_tool("get_plan", {"song_id": song})).structured_content
        ops = [{"op": "replace", "path": "/sections/2/energy", "value": 0.8}]
        done = await client.call_tool("revise_plan", {"song_id": song, "target": "/sections/2",
                                                      "ops": ops})  # fmt: skip
        wide = await client.call_tool("revise_plan", {"song_id": song, "target": "/sections/2",
                                                      "ops": [{"op": "replace", "path": "/bpm",
                                                               "value": 90}]})  # fmt: skip
        return plan, done.structured_content, wide

    plan, done, wide = run(server, steps)
    assert [s["name"] for s in plan["sections"]] == ["intro", "a", "outro"]
    assert done["changed"] == ["/sections/2/energy"] and done["passed"]
    assert "drums/04_outro" in done["rebuilt"]  # energy changes how hard the drums hit
    assert wide.is_error and "outside the target" in wide.content[0].text
