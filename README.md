# Staccato

An AI producer agent that turns a plain-English request ("lo-fi beat in D minor, 80 BPM,
sad but hopeful") into a music-theory-checked, multi-track MIDI song, built through a
DAW-neutral MCP session server.

Status: Foundation and contract blocks done. Music engine in progress: theory core and
realizer done; verifiers in progress (genre_fit, request_honoured, in_key). Next: the
cadence, voice leading and melody rules.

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
  first_sound.py         test loop: 4 bars in D minor
  cli.py                 the `staccato` command
tests/                   pytest tests
V2.md                    ideas parked for later
```
