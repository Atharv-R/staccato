# Staccato

An AI producer agent that turns a plain-English request ("lo-fi beat in D minor, 80 BPM,
sad but hopeful") into a music-theory-checked, multi-track MIDI song, built through a
DAW-neutral MCP session server.

Status: Weekend 1, Foundation block.

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync                       # install dependencies into .venv
uv run staccato first-sound   # write out/first_sound.mid and out/first_sound.wav
uv run pytest                 # run the tests
uv run ruff check             # lint
```

For realistic playback, install FluidSynth, download a General MIDI SoundFont (.sf2),
and set `soundfont:` in `config.yaml` to its path. Without one, Staccato uses a basic
built-in synth (sine tones, no drums). You can also open any `.mid` in GarageBand.

## Layout

```
config.yaml        all settings: model, retries, backend, paths, prices
src/staccato/
  config.py        loads config.yaml into a typed Settings object
  log.py           run log: one JSON line per run in runs/runs.jsonl
  first_sound.py   Weekend 1 test loop: 4 bars in D minor
  cli.py           the `staccato` command
tests/             pytest tests
```

Later blocks add `schema/`, `theory/`, `realize/`, `session/` and `agent/` under
`src/staccato/`, plus `web/`, `eval/`, `bench/` and `docs/` at the top level.
