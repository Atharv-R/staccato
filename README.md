# Staccato

Staccato is an AI music producer you talk to. You describe the song you're hearing in
your head, like "lo-fi beat in D minor, 80 BPM, sad but hopeful", and then keep
adjusting it in normal language ("brighter chorus", "make it 90 BPM") until it sounds
right. You don't need to know anything about production.

Under the hood, a language model makes the musical decisions and plain Python checks
them against music theory before writing anything. The output is multi-track MIDI,
built through an MCP server I wrote, so it isn't tied to any one DAW.

**Listen:** [the gallery](https://atharv-r.github.io/staccato/) plays songs it made, with
a piano roll and a note on how each one was made. There's also a
[blind listening test](https://atharv-r.github.io/staccato/listen/), about 15 minutes,
where you pick between two melodies over the same song without knowing which is which.
If you take it, I'd love your result line; an issue on this repo is the easiest way
to send it.

The chat agent, the planner, the reviser and the evals are all working. It also runs on
Nvidia's hosted Nemotron model, and I profiled it with NVIDIA NeMo Agent Toolkit (see
[below](#on-nvidias-stack)). Next up is a demo video.

## Results

Everything below runs on qwen3.5:9b, a 9B model, locally through Ollama, so it costs
nothing. [eval/RESULTS.md](eval/RESULTS.md) has the full tables and explains how each
number is measured.

| What | Result |
|---|---|
| Requests that become a song passing every rule and giving what was asked (99 prompts) | **96%**, against 82% for a no-LLM template baseline with a tenth of the variety |
| The same, without the code that fixes the model's bookkeeping (on an earlier version that scored 90% with it) | 73% |
| Plain-English changes that pass, stay in scope and do what was asked (21 changes) | **86%**, median 15 s |
| Simulated people, never seen before, talked to the song in their head within 8 turns | **11 of 12**, median 58 s a turn |
| Blind A/B: the model's note-by-note melody preferred over code's (14 songs) | 13 of 14 (one listener, the author) |
| Median time from request to song | 51 s (target: under 60 s); 1 in 10 take over 100 s |

```mermaid
flowchart LR
  you([You, in plain English]) --> agent[Chat agent<br/>make · change · undo · ask]
  agent --> planner[Planner LLM<br/>writes the song plan]
  agent --> reviser[Reviser LLM<br/>writes a JSON Patch]
  planner --> checks{Code<br/>tidies, then checks<br/>7 theory rules}
  reviser --> checks
  checks -- "exact problems, retry" --> planner
  checks -. retry .-> reviser
  checks -- passes --> realizer[Realizer<br/>plan → MIDI notes]
  realizer --> studio[MCP session server]
  studio --> out([.mid · .wav · browser · any DAW])
```

A song only gets played once it passes the checks. I wrote up why it's built this way,
how I measured it, and what didn't work in [docs/write-up.md](docs/write-up.md).

## On Nvidia's stack

I also ran the same 99 prompts on Nemotron 3 Nano Omni, a 30B mixture-of-experts model
with about 3B parameters active per token, on Nvidia's free hosted endpoint
(build.nvidia.com). I ran it twice, once with its reasoning off and once with a thinking
budget of 8,192 tokens.

| | Success | Rule breaks done when asked | Median time | Variety |
|---|---|---|---|---|
| qwen3.5:9b, local | **96%** | **7 of 10** | 51 s | 0.92 |
| Nemotron, reasoning off | 91% | 3 of 10 | **8 s** | 0.64 |
| Nemotron, reasoning on | 94% | 4 of 10 | 75 s | **0.96** |

With reasoning off, Nemotron is fast and gets 63% of plans right on the first try, but
it leans hard on the example plan in the prompt, so a lot of its songs come out
similar. Turning reasoning on fixes that, and it got all 12 requests written in words
right, like "sixty-four bars", where the other two each missed some. It also takes
about nine times as long. The gap between 91%, 94% and 96% is a handful of prompts, so
I wouldn't read much into it. Three prompts beat all three setups. Each asks for a rule
to be broken on purpose (a melody that leaps more than an octave, or a lead that clashes
with the chords), and none of them managed it. That looks like a problem with how
Staccato asks for the break, not with any one model.

I then profiled the chat agent with NVIDIA NeMo Agent Toolkit on 12 prompts. About 95%
of the time goes to the model writing the plan. All of Staccato's own code, including
the theory checks and rendering the audio, comes to under 2%. Most of the tokens are
input, roughly 5 to 1, since every retry sends the whole prompt again. So the way to
make a song faster is getting the plan right on the first try, not speeding up the
code. How it's wired up and the full numbers are in [bench/nat/](bench/nat/README.md).

## Setup

You'll need [uv](https://docs.astral.sh/uv/).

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

To make it sound decent, install FluidSynth, download a General MIDI SoundFont (.sf2),
and point `soundfont:` in `config.yaml` at it. Without a SoundFont, Staccato falls back
to a basic built-in synth that plays sine tones and no drums. Any `.mid` it writes also
opens in GarageBand.

## The song plan

Everything in Staccato works off one JSON document, the song plan. It holds the key,
tempo, sections, chords (as Roman numerals), a groove and instrument for each part, the
melody, and any rules the song breaks on purpose. `docs/writing-a-plan.md` walks
through it.

Melody is optional. A lot of people just want a beat, so by default a song is drums,
bass and chords. You get a melody if you ask for one (a melody, hook, lead, topline,
something to sing along to), or you can say "add a melody" later.

When there is a melody, the model writes each section's part note by note in a short
notation: scale degree and length in beats, with bars split by `|`, like
`"3:1 5:1 6:2 | 5:3 r:1"`. That way the chorus can have its own tune, and you can ask
for any single note to change. Code checks that every bar adds up and that there are no
unsingable leaps, and fixes the arithmetic when it's off. A section without its own
tune plays a developed version of the plan's short motif.

Turning the plan into notes is all code, and I tried to make it arrange the way a
producer would:

- Each section plays as full as its energy calls for. An intro stays sparse, while a
  chorus gets extra percussion and a busier bass line.
- Drum fills lead into the next section. They range from a light fill to a snare build
  with a beat of silence before a drop, plus a crash where the genre uses one.
- Ghost notes, and open hats at the end of phrases, keep the groove from sounding
  static.
- Each genre plays chords its own way: rolled keys for lo-fi, driving eighths for pop,
  syncopated piano stabs for house.
- The chorus gets its own hook, and the bass walks into chord changes.
- Each genre has its own timing feel. Lo-fi sits behind the beat; house stays tight.

A section can override any of this.

## The planner

`staccato make` sends your request to whichever model `config.yaml` names, then checks
the plan that comes back against the schema and every rule. If something fails, the
model gets the exact problems back and tries again, up to `max_retries` times. If it
still fails after that, but every remaining problem has an automatic fix, those fixes
are applied. Each run is logged to `runs/runs.jsonl` with the problems on each try,
tokens, cost and time.

Anything you state outright (tempo, key, genre, length) is read by code, not by the
model, so the model can't quietly change what you asked for. Code also fixes the
bookkeeping mistakes the eval showed small models making, like defining a section
twice, chords that don't fit their bars, or a song that's too long or too short. Each
fix is logged with the run.

The default model is free and runs locally through [Ollama](https://ollama.com):

```sh
brew install ollama && brew services start ollama
ollama pull qwen3.5:9b        # about 7 GB, in ~/.ollama/models; `ollama rm` removes it
```

Hosted models work through the same OpenAI-style API. Set `model:` to `nvidia/...`,
`groq/...`, `gemini/...` or `openrouter/...` and put the key in `.env` (for example
`NVIDIA_API_KEY=...`). For Nemotron on Nvidia's free endpoint, that's
`nvidia/nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`. `reasoning_effort` in
`config.yaml` turns its thinking off (`none`) or gives it a budget (`low`, `medium` or
`high`).

## The reviser

`staccato revise plan.json "brighter chorus"` asks the model for a small JSON Patch
aimed at one target, here `/sections/2`, the chorus. Code rejects any operation outside
that target, applies the patch, checks anything you stated outright ("make it 90 BPM"),
and runs every rule again. Problems go back to the model just like with the planner.
The result is saved as `plan-r1.json` and played.

If the change moves the tempo, key or length that the original request set, the
recorded request is updated to match, since what you said last is what you want now.

Only clips whose notes actually change get rebuilt. A brighter chorus rebuilds the
chorus clips and leaves every other clip alone, including any notes you edited by hand.

## The chat agent

The agent is the part you actually talk to. On each message, the model reads the
conversation and the current song and picks one action, returned as JSON that has to
match a schema:

- **make** a song from everything you've described that still applies
- **change** it, as one or more separate changes in your words
- **undo**
- **ask** one short question, with answers you can click
- **answer** a question about the song or about music

Code then carries out that action using the planner and reviser, so every song you
hear has passed the theory checks.

```sh
uv run staccato chat                  # in the terminal
uv run staccato web                   # in the browser, with the player
```

These are real replies from qwen3.5:9b on my laptop. They come from two runs that I
put in one order, and each time is for the whole turn:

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

I didn't let the model call tools in a loop, because a 9B model isn't reliable enough
for that. It picks one action per message and code does the rest.

Code also covers the cases a small model gets wrong:
- It can't try to change a song that doesn't exist yet.
- It never asks two questions in a row.
- If its reply can't be parsed, there's a fallback.
- A message that asks for two things becomes two separate changes, because the reviser
  handles one at a time.
- Undo takes back everything a single message changed.

The reply after a song is made or changed is written by code from what actually
happened. That way the agent never tells you it made a change that failed.

## The eval

There are three eval sets.

**Prompts.** `eval/prompts.jsonl` has 99 prompts, 33 per genre. 60 are easy and state
the genre, key and tempo plainly. The other 39 are harder: asks written in words, a
genre described but not named, a rule to break on purpose, or an unusual tempo or
length. I wrote down by hand what a good plan for each must contain. A run counts as a
success only if the plan passes every rule *and* gives the person what they asked for.

**Revisions.** `eval/revisions.jsonl` has 21 changes to the example plans, each with
the paths it's allowed to touch. A revision succeeds if it passes every check, stays
inside those paths, and does what was asked.

**Conversations.** `eval/conversations.jsonl` has 12 simulated people, each with a song
in mind that code can check. A model plays each person and talks to the chat agent
until the song is right or 8 turns go by. Code scores whether it got there, how many
turns it took, and any needless questions, failed changes and regressions along the
way.

I tuned the agent while watching those 12 conversations, so their score is optimistic.
`eval/heldout/` holds rounds of 12 more people. Each round is written before the
latest changes to the agent are tried, then run once. The newest round is the number I
quote. Once I've read its failures and fixed them, that round is spent, and a new round
measures the fixes.

Results are in [eval/RESULTS.md](eval/RESULTS.md).

```sh
uv run staccato eval baseline         # the no-LLM template baseline, in seconds
uv run staccato eval run              # the model in config.yaml; resumes if stopped
uv run staccato eval run --model ollama/gemma4:e4b --genre pop --limit 5
uv run staccato eval revisions        # the reviser on 21 changes to the example plans
uv run staccato eval chats            # 12 simulated people talk to the chat agent
uv run staccato eval chats --heldout 2  # a round of held-out people, run once
uv run staccato eval report           # rewrite eval/RESULTS.md from eval/results/
```

The rules can tell you a melody is correct, but not whether it's any good, so melodies
also get a listening test. `uv run staccato eval listen` renders each song from a run
twice: once with the model's written tunes, and once with code's developed motif. It
writes a page that plays the pairs in random order and only reveals which was which at
the end.

I'm the only one who has taken it so far. Over 14 songs, I preferred the model's tunes
13 times and code's melody once (a sign test gives p ≈ 0.002). Tunes don't hurt the
checks much: 14 of 15 prompts pass with them, against 15 of 16 without. They do make
each song take about twice as long to plan.

## The web player

`staccato gallery` builds a static site in `site/` from the page files in `web/` and
the songs listed in `web/gallery.yaml`. Every song in it comes from a real eval run, so
the page and [eval/RESULTS.md](eval/RESULTS.md) always agree.

Each song shows:
- a piano roll (melody, chords, bass, drums) that follows the audio
- the prompt it came from
- how many tries it took, and what each try broke
- what code fixed
- any rule breaks it declared on purpose
- its chords
- the `.mid` and the plan, to download

Revisions show the song before and after the change, with the rebuilt clips outlined.

```sh
uv run staccato gallery               # build site/ (needs FluidSynth and macOS afconvert)
uv run staccato gallery --serve       # build, then serve it at http://127.0.0.1:8000
uv run staccato gallery --publish     # build, then commit site/ as the gh-pages branch
git push --force origin gh-pages      # put it online with GitHub Pages
```

Rendering the audio needs FluidSynth and macOS, so the site is built locally, not in
CI. `--publish` commits the built site as the only commit on `gh-pages`, replacing the
previous one, so old audio files don't pile up in the repo. It doesn't touch your
branch or your files. To turn on GitHub Pages the first time, go to Settings → Pages
and deploy from the `gh-pages` branch.

`staccato web` serves the same page from a small FastAPI app on your machine, with a
chat above the player. Talk to the agent there, and each song it makes or changes opens
in the player. To talk about a different song, click it in the list first. The chat
shows each step as it happens (using server-sent events). Songs made there are saved in
`out/web/`, and chats in `out/chats/`. The API docs are at http://127.0.0.1:8000/docs.

| Endpoint | Does |
|---|---|
| `POST /api/chats` | start a chat with the agent |
| `POST /api/chats/{id}/messages` | say `{"text": ...}` (about `"song"`, if given); returns a job |
| `GET /api/chats/{id}` | the chat: its messages and the songs it worked on |
| `POST /api/songs` | make a song from `{"text": ...}` directly; returns a job |
| `POST /api/songs/{id}/revisions` | change a song as `{"text": ...}` asks; returns a job |
| `GET /api/jobs/{id}` | the job's progress, then its result, as server-sent events |
| `GET /api/songs` | the songs made here |

Only one job runs at a time, since a local model handles one request at a time, and
requests from other websites are refused. GitHub Pages has no API, so the chat is
hidden there.

## The MCP server

`staccato serve` lets any MCP client use the Studio. A client can open a plan, read and
edit clips, change the mix and tempo, check the song against every rule, undo, and
export a `.mid` that any DAW can open. Every edit returns the verifier report.

| Tool | Does |
|---|---|
| `list_plans`, `open_plan` | find and open a song plan (it is realized into tracks and clips) |
| `list_songs`, `get_song`, `get_clip` | read the song: sections, tracks, mix, clips, notes |
| `set_clip_notes`, `set_mix`, `set_tempo` | edit, and get the verifier report back |
| `get_plan`, `revise_plan` | read the plan; change it with a JSON Patch aimed at one target |
| `verify`, `undo`, `export` | check every rule, revert the last edit, write the files |

Claude Code picks it up from `.mcp.json` in this folder. Open the folder, start a new
chat, and approve the `staccato` server when it asks. Other clients (Claude Desktop,
IDEs) take the same command in their MCP settings:
`uv run --directory /path/to/staccato staccato serve`.

## Layout

```
config.yaml              all settings: model, retries, backend, paths, prices
schema/                  generated JSON Schema for song plans
examples/plans/good/     hand-written valid plans, 3 genres
examples/plans/broken/   plans with one known mistake each, and what should catch it
docs/                    guides and the write-up
eval/                    prompt, revision and conversation sets, results/, RESULTS.md
bench/nat/               profiling with NVIDIA NeMo Agent Toolkit: config and findings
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
  eval/                  the evals: sets, runners, baseline, scoring, report
  trace.py               marks the slow steps (model calls, checks, rendering) for a profiler
  nat_plugin.py          the chat agent as a NeMo Agent Toolkit workflow (optional extra)
  library.py             songs made on this computer, each change saved as a new song
  gallery.py             `staccato gallery`: songs, piano rolls and run notes for site/
  webapp.py              `staccato web`: the local API: chats, making and changing songs
  play.py                `staccato play`: realize, verify, write, open
  first_sound.py         test loop: 4 bars in D minor
  cli.py                 the `staccato` command
tests/                   pytest tests
V2.md                    ideas parked for later
```
