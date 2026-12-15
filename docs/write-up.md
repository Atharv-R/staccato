# Staccato: an AI producer you talk to, with music theory in the loop

Staccato turns the song in your head into multi-track MIDI through a conversation. You
describe it ("something chill to study to, kind of rainy"), listen, and keep talking
("a little faster, and add a soft melody on top", "go back, I liked it before") until
it's the one you meant. You don't need any production knowledge. Every version you hear
has passed music-theory checks, and the session is built through an MCP server of my
own, so the same song can land in a .mid file, the browser, or a DAW.

It runs on a 9B model on my laptop (qwen3.5:9b through Ollama) and costs nothing. The
interesting part isn't that an LLM can write music. It's what it took to make a
small model reliable enough to trust, and how to measure that honestly.

## The core decision: the model decides, code checks and plays

LLMs know music theory, but they slip when executing it. Across 64 bars a model will
spell a B♭ chord with a B natural, leave a section a bar short, or let a melody drift
out of key. Turning "VI in D minor" into MIDI pitches 58, 62 and 65 is arithmetic, and
code does arithmetic right every time, instantly and for free.

So the model writes a **song plan**, not notes: key, tempo, sections, chords as Roman
numerals, a groove and instrument for each part, and the melody in scale degrees. The
plan is a Pydantic schema, which gives the model a JSON Schema to follow and gives me
exact field errors when it doesn't. Code then checks the plan against seven rules and
plays it: chord voicings that move each voice to the nearest note, bass lines, genre
drum patterns, fills into each section, and a fuller arrangement where the energy rises.

The rules come in two tiers, because theory describes conventions, not laws:

- **Hard rules always apply:** the plan fits the genre, and it honours the request (if
  you asked for 80 BPM, you get 80).
- **Style rules can be broken on purpose:** staying in key, cadences, melodic leaps,
  melody against the chords, voice leading. A break passes if the plan declares it with
  a reason, or if your request asked for it. An undeclared break is treated as an
  accident and sent back.

This split also tells me who made a mistake. A broken rule in the plan is the model's
error. A wrong note in the output is a bug in my realizer.

## Making a 9B model reliable

On its first try, the model produces a fully valid plan only **19%** of the time. The
system succeeds on **90%** of 99 eval prompts anyway, because of the loop around it:

1. **Structured output.** The reply is constrained to the plan's JSON Schema.
2. **Code fixes the bookkeeping.** A section defined twice, chords that don't add up to
   their bars, a melody written as note names instead of degrees, a song the wrong
   length: code repairs these and tells the model what it changed. Turning this off
   drops success from 90% to **73%**, the biggest single lever in the project.
3. **Retries with exact problems.** Every failed check names the rule, the place, and a
   fix. "in_key | A, chord 8: V uses C#, which is not in D minor" usually gets fixed
   on the next try. "Invalid chord" doesn't.
4. **Repair.** When retries run out, problems that come with a ready-made patch are
   applied automatically.

A no-LLM baseline that picks a common progression for the genre passes every rule
every time, and scores 82%. But it has a tenth of the variety, and it can't follow a
request written in words (33%) or break a rule on purpose (0%). Beating it on success
*and* variety is what justifies the model.

## Changes are patches, not rewrites

"Brighter chorus" doesn't regenerate the song. The reviser returns a JSON Patch
(RFC 6902) aimed at one target, such as `/sections/2`. Any operation outside the target
is rejected before it's applied, the patched plan is checked again, and only the clips
that changed are rebuilt. On 21 test changes, **95%** pass every check, stay in scope
and do what was asked, with a median of 8 seconds.

Some changes touch more than one place by nature, so code finishes them. Removing the
melody also clears each section's tune. Cutting a section from the song's order also
removes its definition. Switching from minor to major rewrites each chord that leaves
the key to the same-degree chord in the new key, so "make it happier" is a one-field
change.

## The agent: one constrained step per turn

A 9B model can't be trusted to call tools in a loop. So each turn it picks one step,
as JSON constrained to a schema: **make** a song, **change** it, **undo**, **ask** one
short question, or **answer** in words. Code carries the step out. The constrained
choice *is* the tool call.

Code keeps it on the rails. There's nothing to change before a song exists, it never
asks two questions in a row, and there's a fallback when the reply can't be read. A
message asking for two things becomes two changes. Undo takes back everything one
message changed. And the reply after a change is written by code from what actually
happened, so the agent never claims a change that failed.

## Measuring a conversation

Per-request metrics don't tell you whether a conversation works. So I wrote simulated
people. Each has a persona, an opening line, and a song in mind that code can check:
genre, mode, key, tempo range, melody or not, instruments, what the intro leaves out,
and length. A model plays the person. Each turn it's told what is still wrong (never
the plan itself) and asks for it in its own words. A conversation **gets there** when
everything is right within 8 turns. I also count needless questions, failed changes,
and regressions (something right going wrong later).

The trap is tuning against your own test. I improved the agent while watching 12
development conversations (83% at the end), so I treat that number as optimistic and
measure with **held-out rounds**:

- **Round 1:** 12 new people, run once: 9 of 12, with **20 failed changes**. Reading
  the failures showed three general bugs, none specific to a scenario. Asking for
  something the song already did produced a misleading "I couldn't". Two asks in a
  question ("…faster? Also, could you…") weren't split. And the first song ignored
  instruments the request named ("organ chords").
- **Round 2:** after fixing those, 12 more new people, run once: **11 of 12**, with **2
  failed changes**.

Round 1 is now spent, because I've read it and fixed against it. Only the newest round
gets quoted. Two caveats: 12 conversations is a small sample (one conversation moves
the score 8 points), and the simulated person is the same 9B model, which sometimes
contradicts itself. Round 2's one failure was a vague person ("idk something good")
whose target was pop, but who never said so.

## Melody

At first, code developed a short motif across the song. Now the model can write each
section's melody note by note in a compact notation (`3:1 5:1 6:2 | 5:3 r:1`). Code
checks that every bar adds up and fixes unsingable leaps by moving notes an octave. In
a blind A/B test on 14 songs, the model's melody was preferred 13 times out of 14. But
the only listener was me, so this is a signal, not evidence. Outside listeners are
next.

A melody is opt-in. Many people want just the beat, so a song is drums, bass and chords
unless the request asks for a melody, and "no melody" or "I'll play the lead" mean a
beat.

## What didn't work, or isn't there yet

- **Speed.** The median time from request to song is 69 s, over my 60 s target. A
  hosted model is the likeliest fix, but I haven't measured it.
- **Breaking rules on purpose** succeeds on only 5 of 10 prompts. All five misses play
  it safe: the model writes a correct, conventional plan and never makes the break that
  was asked for ("a chromatic chord outside the key", "leaps bigger than an octave").
- **One model.** Every number here is from qwen3.5:9b. A comparison with hosted models
  is planned.
- **MIDI only,** in three genres (lo-fi, pop, house). Sound comes from a General MIDI
  SoundFont, so it shows the composition, not the production.

## Stack

Python with uv, Pydantic v2, pretty_midi, FluidSynth, the MCP Python SDK (13 tools to
open, read, edit, revise, verify, undo and export a song), FastAPI for the local web
app, pytest (750+ tests), and any OpenAI-compatible model API through a small client of
my own. Every run is logged as JSON, so every number above can be regenerated with one
command.
