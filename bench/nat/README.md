# Profiling Staccato with NVIDIA NeMo Agent Toolkit

I wanted to know where the time goes when Staccato makes a song, so I profiled the chat
agent with NVIDIA NeMo Agent Toolkit (1.10). Each prompt is sent as the first message
of a new chat, exactly as in `staccato web`. The agent decides what to do, the planner
writes the song and checks it against the rules (retrying with the problems if it
fails), and then the notes, the MIDI file and the audio are written.

Staccato doesn't depend on the toolkit. Its own code marks the slow steps
(`src/staccato/trace.py`), and a small plugin (`src/staccato/nat_plugin.py`) turns those
marks into the toolkit's events. Model calls become LLM events with their token counts;
the steps done by code become tool events. That way the toolkit's profiler sees the
whole agent without the agent being rewritten for it.

## Running it

```
uv sync --extra nvidia
uv run --extra nvidia nat eval --config_file bench/nat/profile.yml
```

The reports go to `.tmp/nat/profile/` (git ignores it): a per-song call tree in
`workflow_profiling_report.txt`, latency intervals in `inference_optimization.json`, every
event in `all_requests_profiler_traces.json`, and a Gantt chart. The config uses
Nemotron 3 Nano Omni on Nvidia's hosted endpoint (`NVIDIA_API_KEY` in `.env`). To profile
the local model instead, add `--override workflow.model ollama/qwen3.5:9b`.

## What it showed

12 prompts (4 per genre: plain asks, vague asks and asked-for rule breaks), Nemotron 3
Nano Omni with reasoning off, one song at a time, run on 29 December 2026.

| Step | Time | Share | Calls |
|---|---|---|---|
| Model writes the plan | 397 s | 95.2% | 21 (1.75 per song) |
| Model decides what to do (the agent) | 13 s | 3.1% | 12 |
| Write the MIDI and render the audio | 6.2 s | 1.5% | 10 |
| Tidy and check the plan | 0.4 s | 0.1% | 21 |
| Realize the plan as notes | 0.1 s | 0.0% | 10 |

A song took 28 s at the median and 35 s on average (95% interval 21–48 s, from the
toolkit). 10 of the 12 made a song; the other two, pop-26 and house-27, used up their
tries.

![Gantt chart of the 12 songs](gantt-nemotron.png)

What I take from it:

- Everything Staccato does in code, from the music-theory checks to rendering the
  audio, adds up to under 2% of the time. Optimizing it would change nothing a person
  notices.
- The time is in writing plans, at about 19 s a call, and in how many calls a song
  needs. A song that passes on the first try took 11–32 s (7 of the 12 did);
  each retry adds about as much again, and the two that used all four tries took 71 s
  and 93 s. Getting the first try right more often is the biggest lever, and it's
  also why Nemotron (right first time 63% of the time in the full eval) feels quicker
  than its per-call speed suggests.
- Input tokens outweigh output tokens by about 5 to 1 (98k in, 20k out for the plans).
  Each call sends the whole system prompt again, and a retry also sends the previous
  attempt and its problems. A shorter prompt, or a server that caches the shared start
  of the prompt, would cut that.
- The agent's own decision is cheap: about 1 s and 640 input tokens per message.

Per-call speed on a hosted endpoint varies with load. In the full 99-prompt eval a
couple of weeks earlier the same model took 8 s per song at the median, so treat the
seconds here as a snapshot and the shares as the finding.
