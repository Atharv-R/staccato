# Staccato

An AI producer agent you talk to. Describe the song in your head ("lo-fi beat in D minor,
80 BPM, sad but hopeful"), then shape it in plain English ("brighter chorus", "make it
90 BPM") until it's the one you meant, with no production knowledge needed. Every step is
checked against music theory and written as multi-track MIDI, through a DAW-neutral MCP
session server.

Status: Foundation, contract, music engine (theory core, realizer, verifiers for 7
rules), Studio (backends, session editing, MCP server), Brain (planner, reviser, and an
eval of each against a no-LLM baseline), web player, musicality and chat agent blocks
done. The agent got 11 of 12 held-out simulated people to their song (round 2, run once
with no changes after; 10 of 12 on the 12 it was tuned on).

## Setup

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync                                    # install dependencies into .venv
uv run staccato first-sound                # write out/first_sound.mid and .wav
uv run staccato make "lo-fi beat in D minor, 80 BPM, sad but hopeful" --open audio
                                           # request -> plan -> song (needs a model, below)
uv run staccato revise out/plans/rainy_window.json "brighter chorus" --open audio
                                           # change it in plain English
uv run staccato validate examples/plans/good/*.json   # check song plans against every rule
uv run staccato play examples/plans/good/pop_e_major_hopecore.json --open
                                           # realize a plan, open it in GarageBand
                                           # (--open audio: the .wav in QuickTime)
uv run staccato gallery --serve            # build the web gallery in site/ and serve it
uv run staccato web                        # the gallery, plus making and changing songs
                                           # from the browser (needs a model)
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
chords as Roman numerals, a groove and instrument for each part, the melody, and any
rules broken on purpose. See `docs/writing-a-plan.md`.

A melody is opt-in. Many people want just the beat, so a song is drums, bass and chords
unless the request asks for a melody (a melody, a hook, a lead, a topline, something to
sing along to); "add a melody" later works too. When there is one, the model writes
each section's melody out note by note, in a compact notation (scale degree and beats,
bars split by `|`: `"3:1 5:1 6:2 | 5:3 r:1"`), so a chorus gets a tune of its own and
any note can be changed later by asking. Code checks it (each bar adds up, no
unsingable leaps) and fixes the arithmetic; a section without a tune plays the plan's
short motif, developed.

Code turns the plan into notes, and arranges it the way a producer would: each section's
energy decides how full it plays (a sparse intro, a chorus with extra percussion and a
driving bass; each genre says how), and drum fills lead from one section into the next,
from a light fill to a snare build and a beat of silence before a drop, with a crash
where the genre uses one. Ghost notes and open hats at the end of each phrase keep the
groove moving. Chords are played the genre's way (rolled lo-fi keys, driving pop eighths,
syncopated house piano stabs), the chorus gets a hook of its own, the bass steps into
new chords, and each genre has a feel: lo-fi leans behind the beat, house stays tight.
A section's overrides change any of this for that section.

## The planner

`staccato make` sends the request to the model named in `config.yaml`, checks the plan it
writes against the schema and every rule, and sends back the exact problems until it
passes (up to `max_retries` more tries). If retries run out and every remaining problem
has an automatic fix, the fixes are applied. Each run is logged in `runs/runs.jsonl`:
problems per try, tokens, cost and time. Explicit asks in the request (tempo, key,
genre, length) are read by code, so the model cannot change what was asked for. Code also
fixes the bookkeeping the eval showed small models getting wrong (a section defined
twice; chords that do not fit their bars; a song longer or shorter than asked) and logs
each fix with the run.

The default model runs locally and free through [Ollama](https://ollama.com):

```sh
brew install ollama && brew services start ollama
ollama pull qwen3.5:9b        # about 7 GB, in ~/.ollama/models; `ollama rm` removes it
```

Hosted models use the same OpenAI-style API: set `model:` to `groq/...`, `gemini/...` or
`openrouter/...` and put the key in `.env` (for example `GROQ_API_KEY=...`).

## The reviser

`staccato revise plan.json "brighter chorus"` asks the model for a small JSON Patch aimed
at one target (here `/sections/2`, the chorus). Code refuses any op outside the target,
applies the patch, checks explicit asks ("make it 90 BPM") and runs every rule again;
problems go back to the model, as with the planner. The revised plan is saved as
`plan-r1.json` and played. If the change moves the tempo, key or length the original
request pinned, the request follows: the newest words win.

Only the clips whose notes change are rebuilt: a brighter chorus rebuilds the chorus
clips, and every other clip keeps its notes, including notes edited by hand in the
Studio.

## The chat agent

The agent is what you talk to. Each message, the model reads the conversation and the
current song and picks one step, as JSON constrained to a schema: **make** a song (from
everything you have described that still applies), **change** it (one or more changes,
each one thing, in your words), **undo**, **ask** one short question with answers to
click, or **answer** a question about the song or about music. Code carries the step
out with the planner and reviser, so every song you hear has passed the theory checks.

```sh
uv run staccato chat                  # in the terminal
uv run staccato web                   # in the browser, with the player
```

Real replies from qwen3.5:9b on this computer (two runs, put in one order; times are
for the whole turn):

```
you> something chill to study to, kind of rainy
staccato> Here's "Rainy Study": lo-fi in C minor at 75 BPM, about 2:59 long (intro, a,
          b, outro), with drums, bass and electric piano chords. There's no melody yet:
          say "add a melody" if you'd like one. Tell me anything you'd change.   [60 s]
you> why does it sound kind of sad?
staccato> It sounds sad because the song is in C minor, a key that often feels
          melancholy, and it uses lazy drums with no melody to lift the mood. If you
          want something less sad, you could ask to change the key to a major one or
          add a happy melody.                                                    [6 s]
you> make it a little faster and add a soft melody on top
staccato> Increased the tempo from 75 to 80 BPM to make the track a little faster.
          Added a soft vibraphone melody with a gentle motif and section-specific
          tunes to create a cozy rainy atmosphere.                              [51 s]
you> hmm, go back, I liked it before
staccato> Back to the version before: "Rainy Study", 75 BPM.                    [1 s]
```

A small local model cannot be trusted to call tools in a loop, so it picks one step and
code runs it: the constrained choice is the tool call. Code also keeps it on the rails:
nothing to change before a song exists, never two questions in a row, and a fallback if
the reply cannot be read. A message asking for two things is split into two changes
(the reviser makes one at a time), and undo takes back everything one message changed.
The reply after a song is made or changed is written by code from what actually
happened, so it never claims a change that failed. A song is a beat unless you ask for
a melody; you can add one later.

## The eval

`eval/prompts.jsonl` holds 99 prompts, 33 per genre: 60 easy ones that state the genre,
key and tempo plainly, and 39 hard ones (asks written in words, a genre described but
not named, a rule to break on purpose, an unusual tempo or length). Each records by hand
what a good plan must contain. A run **succeeds** when its plan passes every rule *and*
gives the person what they asked for. `eval/revisions.jsonl` holds 21 changes to the
example plans, each with the paths it may touch; a revision succeeds when it passes
every check, stays inside those paths and does what was asked. `eval/conversations.jsonl`
holds 12 people, each with a song in mind that code can check; a model plays each one
and talks to the chat agent until the song is right or 8 turns pass, and code scores
whether it got there, in how many turns, and the needless questions, failed changes and
regressions on the way. The agent was tuned while watching those 12, so `eval/heldout/`
holds rounds of 12 more, each written before the agent's latest changes were tried and
run once. The newest round is the score to quote; once its failures are read and fixed,
it is spent, and a new round measures the fixes. Results are in
[eval/RESULTS.md](eval/RESULTS.md).

```sh
uv run staccato eval baseline         # the no-LLM template baseline, in seconds
uv run staccato eval run              # the model in config.yaml; resumes if stopped
uv run staccato eval run --model ollama/gemma4:e4b --genre pop --limit 5
uv run staccato eval revisions        # the reviser on 21 changes to the example plans
uv run staccato eval chats            # 12 simulated people talk to the chat agent
uv run staccato eval chats --heldout 2  # a round of held-out people, run once
uv run staccato eval report           # rewrite eval/RESULTS.md from eval/results/
```

Rules say a melody is correct, not that it is good, so melodies get a listening test too.
`uv run staccato eval listen` renders each song from a run twice, once with the model's
written tunes and once with the code's developed motif, and writes a page that plays the
pairs in random order and reveals which was which only at the end. On 14 songs (one
listener, the author), the model's tunes were preferred 13 times and the code's melody
once (a sign test gives p ≈ 0.002). With tunes, 14 of the same 15 prompts pass every
check, against 15 of 16 without; each song takes about twice as long to plan.

## The web player

`staccato gallery` builds a static site in `site/` from the page files in `web/` and the
songs listed in `web/gallery.yaml`. Every song there comes from a real eval run, so the
page and [eval/RESULTS.md](eval/RESULTS.md) agree. Each song has a piano roll (melody,
chords, bass, drums) that follows the audio, the prompt it was made from, the tries it
took and what each one broke, what code fixed, the rule breaks it declared on purpose,
its chords, and the `.mid` and plan to download. Revisions show the song before and
after the change, with the rebuilt clips outlined.

```sh
uv run staccato gallery               # build site/ (needs FluidSynth and macOS afconvert)
uv run staccato gallery --serve       # build, then serve it at http://127.0.0.1:8000
uv run staccato gallery --publish     # build, then commit site/ as the gh-pages branch
git push --force origin gh-pages      # put it online with GitHub Pages
```

The audio needs FluidSynth and macOS, so the site is built locally rather than in CI.
`--publish` commits the built site as the only commit on `gh-pages`, replacing the last
one, so old audio never piles up in the repository; your branch and files are not
touched. Turn on GitHub Pages once: Settings, Pages, deploy from the `gh-pages` branch.

`staccato web` serves the same page from a small FastAPI app on this computer only, with
a chat above the player: talk to the agent there, and each song it makes or changes
opens in the player. Click a song in the list first to talk about that one instead. The
chat follows each step as it happens (server-sent events); songs made there are saved
in `out/web/`, chats in `out/chats/`. The API is documented at
http://127.0.0.1:8000/docs:

| Endpoint | Does |
|---|---|
| `POST /api/chats` | start a chat with the agent |
| `POST /api/chats/{id}/messages` | say `{"text": ...}` (about `"song"`, if given); returns a job |
| `GET /api/chats/{id}` | the chat: its messages and the songs it worked on |
| `POST /api/songs` | make a song from `{"text": ...}` directly; returns a job |
| `POST /api/songs/{id}/revisions` | change a song as `{"text": ...}` asks; returns a job |
| `GET /api/jobs/{id}` | the job's progress, then its result, as server-sent events |
| `GET /api/songs` | the songs made here |

One job runs at a time, as a local model answers one request at a time, and requests
from other websites are refused. On GitHub Pages there is no API, so the chat is hidden.

## The MCP server

`staccato serve` exposes the Studio to any MCP client: open a plan, read and edit clips,
mix and tempo, check the song against every rule, undo, and export a `.mid` any DAW
opens. Every edit returns the verifier report.

| Tool | Does |
|---|---|
| `list_plans`, `open_plan` | find and open a song plan (it is realized into tracks and clips) |
| `list_songs`, `get_song`, `get_clip` | read the song: sections, tracks, mix, clips, notes |
| `set_clip_notes`, `set_mix`, `set_tempo` | edit, and get the verifier report back |
| `get_plan`, `revise_plan` | read the plan; change it with a JSON Patch aimed at one target |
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
eval/                    prompt set, results per model (results/), RESULTS.md
web/                     the web player's page (HTML, CSS, JavaScript) and song list
site/                    the built gallery (generated by `staccato gallery`, not committed)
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
  brain/                 the planner and reviser: model client, request reader, prompts,
                         code fixes, retry loops
  agent/                 the chat agent: one step per message, carried out by code
  eval/                  the eval: prompt set, runner, baseline, scoring, report
  library.py             songs made on this computer, each change saved as a new song
  gallery.py             `staccato gallery`: songs, piano rolls and run notes for site/
  webapp.py              `staccato web`: the local API: chats, making and changing songs
  play.py                `staccato play`: realize, verify, write, open
  first_sound.py         test loop: 4 bars in D minor
  cli.py                 the `staccato` command
tests/                   pytest tests
V2.md                    ideas parked for later
```
