# Staccato

An AI producer agent that turns a plain-English request ("lo-fi beat in D minor, 80 BPM,
sad but hopeful") into a music-theory-checked, multi-track MIDI song, built through a
DAW-neutral MCP session server.

Status: Foundation, contract, music engine (theory core, realizer, verifiers for 7
rules) and Studio (backends, session editing, MCP server) blocks done. Next: the Brain
block, the LLM planner that writes song plans from a request.

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                    # install dependencies into .venv
uv run staccato first-sound                # write out/first_sound.mid and .wav
uv run staccato validate examples/plans/good/*.json   # check song plans against every rule
uv run staccato play examples/plans/good/pop_e_major_hopecore.json --open
                                           # realize a plan, open it in GarageBand
                                           # (--open audio: the .wav in QuickTime)
uv run staccato schema                     # regenerate schema/song_plan.schema.json
uv run staccato serve                      # run the MCP server (stdio) for MCP clients
uv run pytest                              # run the tests
uv run ruff check                          # lint
```

For realistic playback, install FluidSynth, download a General MIDI SoundFont (.sf2),
and set `soundfont:` in `config.yaml` to its path. Without one, Staccato uses a basic
built-in synth (sine tones, no drums). You can also open any `.mid` in GarageBand.

## The song plan

Every part of Staccato works from one document, the song plan: key, tempo, sections,
chords as Roman numerals, a groove and instrument for each part, a melody idea in scale
degrees, and any rules broken on purpose. See `docs/writing-a-plan.md`.

## The MCP server

`staccato serve` exposes the Studio to any MCP client: open a plan, read and edit clips,
mix and tempo, check the song against every rule, undo, and export a `.mid` any DAW
opens. Every edit returns the verifier report.

| Tool | Does |
|---|---|
| `list_plans`, `open_plan` | find and open a song plan (it is realized into tracks and clips) |
| `list_songs`, `get_song`, `get_clip` | read the song: sections, tracks, mix, clips, notes |
| `set_clip_notes`, `set_mix`, `set_tempo` | edit, and get the verifier report back |
| `verify`, `undo`, `export` | check every rule, revert the last edit, write the files |

Claude Code picks it up from `.mcp.json` in this folder: open the folder, start a new
chat, and approve the `staccato` server when asked. Other clients (Claude Desktop, IDEs)
take the same command in their MCP settings: `uv run --directory /path/to/staccato
staccato serve`.

## Layout

```
config.yaml              all settings: model, retries, backend, paths, prices
schema/                  generated JSON Schema for song plans
examples/plans/good/     hand-written valid plans, 3 genres
examples/plans/broken/   plans with one known mistake each, and what should catch it
docs/                    guides
src/staccato/
  config.py              loads config.yaml into a typed Settings object
  log.py                 run log: one JSON line per run in runs/runs.jsonl
  schema/                the song plan models and the instrument menu
  genres/                genre profiles (YAML): tempo, progressions, drum grids
  theory/                scales, Roman numeral chords, chord spelling
  realize/               plan -> session: drums, bass, chords, melody
  session/               the DAW-neutral session model, MIDI and audio writers
  verify/                the rules: hard (genre, request) and style (key, cadence, ...)
  studio/                backends, the Studio (edits, undo, export), the MCP server
  play.py                `staccato play`: realize, verify, write, open
  first_sound.py         test loop: 4 bars in D minor
  cli.py                 the `staccato` command
tests/                   pytest tests
V2.md                    ideas parked for later
```
