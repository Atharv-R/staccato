# Staccato: building an AI music producer on a small local model

Staccato is a music producer you talk to. You tell it what you're after ("something
chill to study to, kind of rainy"), listen to what it makes, and keep going ("a little
faster, and add a soft melody on top", "go back, I liked it before") until it sounds
right. You don't need to know anything about production. Each version is checked
against music theory before you hear it, and the song is built through an MCP server I
wrote, so it can end up as a .mid file, in the browser, or in a DAW.

All of it runs on my laptop, on qwen3.5:9b through Ollama, so it costs nothing to use.
Getting a model that small to write music was the easy part. Most of my time went into
making its output reliable, and then into measuring that without fooling myself. This
write-up is mostly about those two things.

## Letting the model decide and code do the arithmetic

Language models know a lot of music theory, but they make small mistakes when they
apply it. Over 64 bars, a model will spell a B♭ chord with a B natural, leave a section
a bar short, or let a melody wander out of key. Working out that "VI in D minor" means
MIDI pitches 58, 62 and 65 is just arithmetic, and code gets that right every time.

So the model never writes notes. It writes a song plan: the key, tempo, sections,
chords as Roman numerals, a groove and an instrument for each part, and the melody as
scale degrees. The plan is defined in Pydantic, so the model gets a JSON Schema to
follow, and I get exact field errors when it doesn't follow it. Code then checks the
plan against seven rules and turns it into notes. That covers voicing the chords so
each voice moves as little as possible, writing the bass line and drums for the genre,
adding fills into each section, and filling out the arrangement when the energy goes
up.

Music theory is a set of conventions, and people break them on purpose all the time,
so the rules come in two kinds. Two hard rules always apply: the plan has to fit its
genre, and it has to do what you asked (ask for 80 BPM and you get 80). The other five
are style rules: staying in key, cadences, melodic leaps, how the melody sits against
the chords, and voice leading. A plan can break any of those, as long as it says so and
gives a reason, or your request asked for the break. If it breaks one without saying
so, I treat that as a mistake and send it back.

A side benefit is that I always know whose bug it is. If the plan breaks a rule, the
model got it wrong. If the notes come out wrong, the bug is in my code.

## Getting a 9B model to 96%

On its first try, the model writes a fully valid plan only 28% of the time. Across the
99 prompts in my eval, the system still ends up with a correct song 96% of the time.
(An earlier version scored 90%. Part of that rise is simply that melody became
optional, so most songs are now a beat with less to get wrong.) The difference between
the first try and the final song comes from four things around the model.

1. The reply has to match the plan's JSON Schema, so it's always well-formed JSON.
2. Code fixes the bookkeeping mistakes small models keep making: a section defined
   twice, chords that don't add up to the bars they're in, a melody written as note
   names instead of degrees, a song that's the wrong length. It then tells the model
   what it changed. This turned out to matter more than anything else I did. When I
   turned it off on an earlier version, success dropped from 90% to 73%.
3. When a check fails, the model gets the exact problem back: the rule, where it
   happened, and how to fix it. A message like "in_key | A, chord 8: V uses C#, which
   is not in D minor" usually gets fixed on the next try. A message like "invalid
   chord" usually doesn't.
4. If the retries run out, any remaining problem that comes with a ready-made fix gets
   that fix applied automatically.

To check the model was earning its place, I also built a baseline with no LLM at all.
It just picks a common chord progression for the genre. It passes every rule every
time and scores 82%, which is respectable. But its songs have about a tenth of the
variety, it handles only 33% of requests written in everyday words, and it never
breaks a rule on purpose when asked to. The model has to beat it on success and on
variety, and it does.

## Changing a song

When you ask for a "brighter chorus", Staccato doesn't write a new song. The reviser
asks the model for a JSON Patch (RFC 6902) aimed at one part of the plan, like
`/sections/2`. Code throws out any edit outside that part, checks the new plan again,
and rebuilds only the clips that changed. On 21 test changes, 18 (86%) pass the
checks, stay inside their target and do what was asked. The median change takes 15
seconds.

That's down from 20 of 21 (95%) on an earlier version, before the model wrote melodies
note by note. Now, when asked to "make the melody sit lower", it sometimes rewrites
every note of the tune instead of just moving the melody's range down.

Some requests can't be done in one place, so code finishes them off:
- Removing the melody also clears each section's tune.
- Cutting a section from the song's running order also deletes the section itself.
- Switching from minor to major turns each chord that no longer fits into the matching
  chord in the new key. That means "make it happier" only has to change the mode.

## The agent

I didn't let the model call tools in a loop, because a 9B model isn't reliable enough
for that. Instead, every message gets exactly one action, chosen by the model as JSON
that has to match a schema: make a song, change it, undo, ask one short question, or
just answer in words. Code then carries out the action.

Code also covers the cases a small model tends to get wrong:
- It can't try to change a song that doesn't exist yet.
- It never asks two questions in a row.
- If its reply can't be parsed, there's a fallback.
- A message that asks for two things gets split into two separate changes.
- Undo takes back everything one message changed.

After a song is made or changed, the reply you see is written by code from what
actually happened, not by the model. So it never tells you it made a change that
failed.

## Testing whether a conversation works

Scoring each request on its own doesn't tell you whether talking to the agent actually
gets you the song you want. So I wrote simulated people. Each one has a persona, an
opening line, and a song in mind that code can check: genre, major or minor, key, a
tempo range, whether there's a melody, which instruments, what the intro leaves out,
and the length.

A model plays each person. On every turn it's told what's still wrong (but never shown
the plan) and asks for it in its own words. A conversation succeeds if everything is
right within 8 turns. I also count unnecessary questions, failed changes, and
regressions, where something that was right goes wrong later.

The risk with an eval like this is tuning the agent to the test. I improved the agent
while watching 12 development conversations, and it got 10 of them by the end. I
don't trust that number much, so the real measurement uses held-out rounds of people
the agent has never seen.

- **Round 1.** 12 new people, run once. 9 of 12 got their song, with 20 failed changes
  along the way. Reading the failures turned up three bugs, none of them specific to
  one person. When someone asked for something the song already did, the agent said
  "I couldn't" and confused them. Two requests in one message weren't split when the
  first ended in a question mark ("…faster? Also, could you…"). And the first version
  of a song ignored instruments the person had named, like "organ chords".
- **Round 2.** After fixing those, 12 more new people, run once. 11 of 12 got their
  song, with 2 failed changes.

Once I've read a round's failures and fixed them, that round is used up, so I only
quote the newest one. Two caveats. Twelve conversations is a small sample, and one
conversation moves the score by 8 points. And the simulated person is played by the
same 9B model, which sometimes contradicts itself. The one failure in round 2 was a
person who said "idk something good", was supposed to want pop, and never said so.

## Melody

At first, code took a short motif from the plan and developed it across the song. Now
the model can write each section's melody note by note, in a compact notation like
`3:1 5:1 6:2 | 5:3 r:1`. Code checks that every bar adds up and fixes leaps that would
be hard to sing by moving notes up or down an octave.

I ran a blind A/B test on 14 songs, each played once with the model's melody and once
with code's, in random order. I preferred the model's melody 13 times. I was the only
listener, though, so I'd call that encouraging and leave it there until other people
have taken the test.

Melody is optional. A lot of people just want a beat, so a song is drums, bass and
chords unless you ask for a melody. "No melody" or "I'll play the lead" both get you a
beat.

## Trying Nemotron, and where the time goes

Everything above is qwen3.5:9b on my laptop. To see how much of it depends on that one
model, I added Nvidia's hosted endpoint as a provider and ran the same 99 prompts on
Nemotron 3 Nano Omni. It's a 30B mixture-of-experts model that uses about 3B parameters
per token, and it's free to try on build.nvidia.com with a rate limit. It's a reasoning
model, so I ran it twice, once with thinking off and once with a budget of 8,192
thinking tokens. Nothing else changed: same prompts, same checks, same code fixes.

| | Success | First try | Rule breaks done | Median time | Variety |
|---|---|---|---|---|---|
| qwen3.5:9b, local | **96%** | 28% | **7 of 10** | 51 s | 0.92 |
| Nemotron, thinking off | 91% | **63%** | 3 of 10 | **8 s** | 0.64 |
| Nemotron, thinking on | 94% | 52% | 4 of 10 | 75 s | **0.96** |

With thinking off, Nemotron was the quickest by far and got far more plans right on the
first try. But when I listened to the songs, a lot of them sounded alike, and the
variety score agreed. It was leaning on the one example plan in the system prompt. It
did do something I liked: its arrangements had more shape, like drums that come in
after the first verse, or a melody that climbs across the song. Turning thinking on got
the variety back up to qwen's level and gave me more original chord progressions. It
also got every request written in words right, where the others each tripped on one or
two. The cost is time. At 75 seconds a song, it's slower than qwen on my laptop.

One thing surprised me. With thinking on, fewer plans were right on the first try (52%
against 63%). They weren't worse. The model took more risks, so the checks caught more
cadence and genre problems on the first try, and the retries fixed them. That's the
checks doing their job, and it's why first-try rate on its own would have given me the
wrong idea about which setup was better.

I wouldn't rank the three on success. 91%, 94% and 96% are a few prompts apart, from
one run each. What the runs agree on is more useful. Three prompts beat every setup,
and all three ask for a rule to be broken on purpose. That points at how Staccato asks
for a deliberate break, not at the model.

I also wanted to know where a song's time actually goes, so I profiled the chat agent
with NVIDIA NeMo Agent Toolkit. I didn't rewrite the agent for it. Staccato marks its
own slow steps in a small module, and a plugin turns those marks into the toolkit's
events, so the profiler sees each model call with its tokens and each step done by
code. On 12 prompts with Nemotron, about 95% of the time was the model writing plans.
The agent deciding what to do took 3%, and everything my code does, from the theory
checks to rendering audio, came to under 2%. Input tokens outnumbered output about 5 to
1, because every retry resends the system prompt and the last attempt. So making the
code faster would change nothing anyone notices. What would help is fewer retries and
a shorter prompt, or a server that caches the part of the prompt every call shares. The
setup and numbers are in [bench/nat/](../bench/nat/README.md).

## What doesn't work yet

- **The slow end.** With qwen on my laptop, the median time from request to song is 51
  seconds, under my 60-second target, but one request in ten takes more than 100
  seconds. Nemotron with thinking off gets the median down to 8 seconds, but its songs
  have less variety, so there's still a trade-off I haven't solved.
- **Breaking rules on request.** qwen manages 7 of 10 of these prompts, and Nemotron 3
  or 4. In the misses, the model writes a conventional plan and doesn't make the break,
  whether that's "a jumpy melody that leaps wider than an octave" or "a dissonant lead
  that clashes with the chords". Every model I've tried misses the same three.
- **One run per model.** Each number above comes from a single run of the 99 prompts,
  so I can't yet say how much a rerun would move it.
- **MIDI only,** in three genres (lo-fi, pop and house). The audio comes from a General
  MIDI SoundFont, so it's a fair test of the songwriting and arrangement, but it
  doesn't sound like a finished production.

## Stack

Python with uv, Pydantic v2, pretty_midi and FluidSynth. The MCP server uses the MCP
Python SDK and has 13 tools to open, read, edit, revise, verify, undo and export a
song. The local web app runs on FastAPI. There are over 750 pytest tests. Model calls
go through a small client I wrote for any OpenAI-compatible API (Ollama, Nvidia's
hosted endpoint, Gemini, Groq, OpenRouter). Profiling uses NVIDIA NeMo Agent Toolkit as
an optional install. Every run is logged as JSON, so each number in this write-up can be
regenerated with one command.
