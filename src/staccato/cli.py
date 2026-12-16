"""The `staccato` command."""

import argparse
import subprocess
import sys
from pathlib import Path

from pydantic import ValidationError

from staccato.config import load_settings


def _validate(files: list[str]) -> int:
    """Check song plan files: their shape, then every verifier rule.

    Returns the number of files that failed. Warnings and declared deviations are shown
    but do not fail.
    """
    from staccato.schema import load_plan
    from staccato.verify import verify

    failed = 0
    for name in files:
        try:
            plan = load_plan(name)
        except FileNotFoundError:
            print(f"✗ {name}: file not found")
            failed += 1
        except ValidationError as e:
            print(f"✗ {name}: {e.error_count()} problem(s)")
            for err in e.errors():
                where = ".".join(str(part) for part in err["loc"]) or "plan"
                message = err["msg"].removeprefix("Value error, ")
                for line in message.splitlines():
                    print(f"    {where}: {line}")
            failed += 1
        else:
            report = verify(plan)
            if report.passed:
                print(
                    f"✓ {name}: '{plan.title}', {plan.genre}, {plan.key} {plan.mode}, "
                    f"{plan.bpm} BPM, {plan.total_bars} bars, "
                    f"parts: {', '.join(plan.parts.active())}"
                )
            else:
                rules = ", ".join(sorted(report.rules_broken()))
                print(f"✗ {name}: {len(report.errors)} problem(s), breaking {rules}")
                failed += 1
            for line in report.lines():
                print(f"    {line}")
    return failed


def _slug(title: str) -> str:
    words = "".join(ch if ch.isalnum() else " " for ch in title.lower()).split()
    return "_".join(words) or "song"


def _make(request: str, settings, how: str | None) -> int:
    """Request -> plan -> song. Returns 0 when the plan passed every rule."""
    from staccato.brain.planner import make_plan
    from staccato.play import open_result, play

    print(f"Planning with {settings.model} (up to {settings.max_retries + 1} tries)...")

    def progress(n: int, problems: list[str]) -> None:
        if not problems:
            print(f"  try {n}: passed every rule")
            return
        print(f"  try {n}: {len(problems)} problem(s)")
        for p in problems[:3]:
            print(f"    - {p[:150]}")
        if len(problems) > 3:
            print(f"    - ...and {len(problems) - 3} more")

    result = make_plan(request, settings, progress=progress)
    record = result.record
    seconds, tokens = record.latency_s, record.tokens_in + record.tokens_out
    print(f"  {seconds:.0f}s, {tokens} tokens, ${record.cost_usd:.4f}, run {record.run_id}")
    if result.plan is None:
        print("✗ no usable plan: every try failed the schema")
        return 1

    plans = settings.out_dir / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    stem = _slug(result.plan.title) + ("" if result.passed else ".failed")
    path, n = plans / f"{stem}.json", 2
    while path.exists():
        path, n = plans / f"{stem}-{n}.json", n + 1
    path.write_text(result.plan.model_dump_json(indent=2, exclude_defaults=True) + "\n")

    if not result.passed:
        print(f"✗ the plan still breaks a rule after every try; saved to {path}")
        for line in result.report.lines():
            print(f"    {line}")
        return 1
    note = " (after applying the verifiers' fixes)" if record.repaired else ""
    print(f"✓ plan passed every rule{note}: {path}")
    midi = play(path, settings, log=False)
    if how:
        open_result(midi, how)
    return 0


def _eval(args, settings) -> int:
    """staccato eval run | baseline | report"""
    from staccato.eval.cases import load_cases, select

    cases = load_cases(Path(args.prompts))
    results = Path(args.results)
    if args.eval_command == "run":
        from staccato.eval.runner import label_for, pending, run_cases

        if args.model:
            settings = settings.model_copy(update={"model": args.model})
        if args.reasoning:
            settings = settings.model_copy(update={"reasoning_effort": args.reasoning})
        ids = args.ids.split(",") if args.ids else None
        chosen = select(cases, ids, args.genre, args.level, args.limit)
        label = label_for(settings.model) + (f"-{args.label}" if args.label else "")
        out = results / f"{label}.jsonl"
        todo = len(pending(chosen, out))
        print(f"Eval: {len(chosen)} prompts with {settings.model}, {todo} to run -> {out}")
        if todo:
            print(
                "Each prompt takes about a minute on a local model. Ctrl-C stops; run again "
                "to resume."
            )
        run_cases(chosen, settings, out, say=lambda line: print(line, flush=True))
    elif args.eval_command == "revisions":
        from staccato.eval.revisions import load_revision_cases, run_revisions
        from staccato.eval.runner import label_for

        if args.model:
            settings = settings.model_copy(update={"model": args.model})
        ids = args.ids.split(",") if args.ids else None
        chosen = [c for c in load_revision_cases(Path(args.revisions)) if not ids or c.id in ids]
        label = label_for(settings.model) + (f"-{args.label}" if args.label else "")
        out = results / "revisions" / f"{label}.jsonl"
        print(f"Revision eval: {len(chosen)} changes with {settings.model} -> {out}")
        run_revisions(chosen, settings, out, say=lambda line: print(line, flush=True))
    elif args.eval_command == "chats":
        from staccato.eval.chats import load_scenarios, run_chats
        from staccato.eval.runner import label_for

        if args.model:
            settings = settings.model_copy(update={"model": args.model})
        ids = args.ids.split(",") if args.ids else None
        if args.heldout:
            source = Path(args.heldout_dir) / f"round{args.heldout}.jsonl"
            folder = results / "chats_heldout" / f"round{args.heldout}"
        else:
            source, folder = Path(args.scenarios), results / "chats"
        chosen = [s for s in load_scenarios(source) if not ids or s.id in ids]
        label = label_for(settings.model) + (f"-{args.label}" if args.label else "")
        out = folder / f"{label}.jsonl"
        person = args.user_model or settings.model
        print(
            f"Conversation eval: {len(chosen)} people, played by {person}, talking to "
            f"{settings.model} -> {out}"
        )
        print(
            "Each conversation takes a few minutes on a local model. Ctrl-C stops; run "
            "again to resume."
        )
        run_chats(chosen, settings, out, args.user_model, args.max_turns,
                  say=lambda line: print(line, flush=True))  # fmt: skip
    elif args.eval_command == "listen":
        from staccato.eval.listen import build_listening_test, plans_with_tunes
        from staccato.eval.runner import label_for

        model = args.model or settings.model
        run = results / f"{label_for(model)}-{args.label}.jsonl"
        plans = plans_with_tunes(run, args.limit)
        if not plans:
            raise ValueError(f"no passing songs with tunes in {run}; run the eval with --label")
        print(f"Listening test: {len(plans)} songs, each with two melodies -> {args.dir}/")
        page = build_listening_test(plans, settings, Path(args.dir))
        print(f"✓ wrote {page}. Open it: open {page}")
        return 0
    elif args.eval_command == "baseline":
        from staccato.eval.baseline import run_baseline

        out = results / "baseline_template.jsonl"
        run_baseline(cases, out, settings.seed)
        print(f"Baseline: {len(cases)} template songs -> {out}")
    if args.eval_command in ("run", "revisions", "chats", "baseline", "report"):
        from staccato.eval.chats import load_rounds, load_scenarios
        from staccato.eval.listen import read_listeners
        from staccato.eval.report import write_report
        from staccato.eval.revisions import load_revision_cases

        revision_cases = load_revision_cases(Path(args.revisions))
        scenarios = load_scenarios(Path(args.scenarios))
        held_out = load_rounds(Path(args.heldout_dir))
        listeners = read_listeners(Path(args.listeners))
        for s in write_report(
            cases, results, Path(args.out), settings.seed, revision_cases, scenarios, held_out,
            listeners,
        ):  # fmt: skip
            print(
                f"  {s.name}: {s.ran}/{s.total_cases} run, success {_pct(s.success)}, "
                f"passes every rule {_pct(s.passed)}, first try {_pct(s.first_try)}"
            )
        print(f"Wrote {args.out}")
    return 0


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def _revised_path(source: Path, folder: Path) -> Path:
    """song.json -> song-r1.json; song-r1.json -> song-r2.json (in `folder`)."""
    stem, _, n = source.stem.rpartition("-r")
    if not (stem and n.isdigit()):
        stem, n = source.stem, "0"
    path, k = folder / f"{stem}-r{int(n) + 1}.json", int(n) + 1
    while path.exists():
        k += 1
        path = folder / f"{stem}-r{k}.json"
    return path


def _revise(plan_path: str, request: str, settings, how: str | None) -> int:
    """Plan + change in plain English -> revised plan -> song. 0 when it passed."""
    from staccato.brain.revise import revise
    from staccato.play import open_result, play
    from staccato.schema import load_plan
    from staccato.studio.studio import rebuild_changed

    source = Path(plan_path)
    plan = load_plan(source)
    print(f"Revising '{plan.title}' with {settings.model}...")

    def progress(n: int, problems: list[str]) -> None:
        if not problems:
            print(f"  try {n}: passed every check")
            return
        print(f"  try {n}: {len(problems)} problem(s)")
        for p in problems[:3]:
            print(f"    - {p[:150]}")

    result = revise(plan, request, settings, progress=progress)
    record = result.record
    print(f"  {record.latency_s:.0f}s, {record.tokens_in + record.tokens_out} tokens")
    if not result.passed:
        print("✗ no revision passed every check; the plan is unchanged")
        return 1
    rebuilt = rebuild_changed(realize_plan(plan, settings), plan, result.plan, settings.seed)
    total = sum(len(t.clips) for t in rebuilt.session.tracks)
    print(f"✓ {result.revision.message}")
    print(f"  target {record.target}; changed: {', '.join(record.changed)}")
    print(f"  {len(rebuilt.rebuilt)} of {total} clips change")
    folder = settings.out_dir / "plans"
    folder.mkdir(parents=True, exist_ok=True)
    path = _revised_path(source, folder)
    path.write_text(result.plan.model_dump_json(indent=2, exclude_defaults=True) + "\n")
    print(f"  saved {path}")
    midi = play(path, settings, log=False)
    if how:
        open_result(midi, how)
    return 0


def realize_plan(plan, settings):
    from staccato.realize import realize

    return realize(plan, seed=settings.seed)


def _gallery(
    settings, serve: bool, port: int, publish: bool = False, open_browser: bool = True
) -> int:
    from staccato import gallery

    print("Building the gallery in site/ (rendering each song takes a few seconds)...")
    site = gallery.build(settings)
    print(f"✓ wrote {site}/")
    if publish:
        commit = gallery.publish(site)
        print(f"✓ committed site/ as the gh-pages branch ({commit[:7]})")
        print("  To put it online: git push --force origin gh-pages")
    if serve:
        import functools
        import http.server

        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
        import webbrowser

        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        url = f"http://127.0.0.1:{port}/"
        print(f"Serving at {url} (only this computer can see it); Ctrl-C stops")
        if open_browser:  # the socket is already listening, so the page can load at once
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print()
    return 0


def _chat(settings) -> int:
    """Talk to the agent in the terminal. Songs are saved where `staccato web` keeps them,
    so they show up there too."""
    from staccato.agent import Agent, Chat
    from staccato.library import Library

    library = Library(settings.out_dir / "web", Path("site"))
    agent, chat = Agent(settings, library), Chat()
    print(f"Talking to Staccato ({settings.model}). Describe the song in your head; Ctrl-C ends.")
    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not text:
            continue
        try:
            reply = agent.turn(chat, text, say=lambda line: print(f"  · {line}"))
        except RuntimeError as e:  # the model could not be reached
            print(f"✗ {e}")
            continue
        print(f"\nstaccato> {reply.text}")
        for option in reply.options:
            print(f"  - {option}")
        if reply.song and reply.action in ("make", "change"):
            folder = library.folder / reply.song
            print(f"  ({folder}/ has the .mid and the audio)")


def _web(settings, port: int, open_browser: bool = True) -> int:
    import threading
    import time
    import webbrowser

    import uvicorn

    from staccato.webapp import create_app

    url = f"http://127.0.0.1:{port}/"
    if not Path("site/gallery.json").exists():
        print("No gallery built yet (uv run staccato gallery); only songs made here will show.")
    print(f"Staccato at {url} (only this computer can see it); Ctrl-C stops")
    print(f"Songs made here are saved in {settings.out_dir / 'web'}/. The API: {url}docs")
    config = uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)

    def open_when_ready() -> None:
        for _ in range(100):  # up to 10 s
            if server.started:
                webbrowser.open(url)
                return
            time.sleep(0.1)

    if open_browser:
        threading.Thread(target=open_when_ready, daemon=True).start()
    server.run()
    return 0


def _write_schema(out: str) -> None:
    from staccato.schema import json_schema_text

    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_schema_text(), encoding="utf-8")
    print(f"Wrote {path}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="staccato", description="AI music producer agent")
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("first-sound", help="write and render a 4-bar test loop")
    val = sub.add_parser("validate", help="check song plan JSON files")
    val.add_argument("files", nargs="+", help="plan files to check")
    sch = sub.add_parser("schema", help="regenerate the song plan JSON Schema file")
    sch.add_argument("--out", default="schema/song_plan.schema.json")
    ply = sub.add_parser("play", help="realize a song plan as MIDI and audio")
    ply.add_argument("plan", help="a song plan JSON file")
    ply.add_argument(
        "--open",
        nargs="?",
        const="garageband",
        choices=["garageband", "audio"],
        help="afterwards, open the .mid in GarageBand (default) or the .wav in QuickTime",
    )

    sub.add_parser("serve", help="run the MCP server on stdio, for MCP clients")
    gal = sub.add_parser("gallery", help="build the web player and gallery in site/")
    gal.add_argument("--serve", action="store_true", help="then serve it at 127.0.0.1")
    gal.add_argument("--port", type=int, default=8000)
    gal.add_argument("--no-open", action="store_true", help="with --serve, don't open the browser")
    gal.add_argument(
        "--publish", action="store_true", help="then commit site/ as the gh-pages branch"
    )
    sub.add_parser("chat", help="talk a song into shape, in the terminal")
    web = sub.add_parser("web", help="the gallery and a chat that makes and changes songs, locally")
    web.add_argument("--port", type=int, default=8000)
    web.add_argument("--no-open", action="store_true", help="don't open it in the browser")
    rv = sub.add_parser("revise", help="change a song plan as you describe, then play it")
    rv.add_argument("plan", help="the song plan JSON file to change")
    rv.add_argument("request", help='the change, e.g. "brighter chorus" or "make it 90 BPM"')
    rv.add_argument(
        "--open",
        nargs="?",
        const="garageband",
        choices=["garageband", "audio"],
        help="afterwards, open the .mid in GarageBand (default) or the .wav in QuickTime",
    )
    mk = sub.add_parser("make", help="write a song from a request in plain English")
    mk.add_argument("request", help='what you want, e.g. "lo-fi beat in D minor, 80 BPM"')
    mk.add_argument(
        "--open",
        nargs="?",
        const="garageband",
        choices=["garageband", "audio"],
        help="afterwards, open the .mid in GarageBand (default) or the .wav in QuickTime",
    )

    ev = sub.add_parser("eval", help="run the eval set and write eval/RESULTS.md")
    ev_sub = ev.add_subparsers(dest="eval_command", required=True)
    ev_run = ev_sub.add_parser("run", help="run the planner on the prompt set (resumes)")
    ev_run.add_argument("--model", help="provider/model; default: the one in config.yaml")
    ev_run.add_argument("--ids", help="only these prompts, comma-separated: lofi-01,pop-02")
    ev_run.add_argument("--genre", choices=["lofi", "pop", "house"])
    ev_run.add_argument("--level", choices=["easy", "hard"])
    ev_run.add_argument("--limit", type=int, help="only the first N chosen prompts")
    ev_run.add_argument("--label", help="a name for this run, kept apart from other runs")
    ev_run.add_argument(
        "--reasoning",
        choices=["none", "low", "medium", "high"],
        help="how long the model thinks first; default: config.yaml's reasoning_effort",
    )
    ev_rev = ev_sub.add_parser("revisions", help="run the reviser on the revision cases (resumes)")
    ev_rev.add_argument("--model", help="provider/model; default: the one in config.yaml")
    ev_rev.add_argument("--ids", help="only these cases, comma-separated: pop-r01,house-r02")
    ev_rev.add_argument("--label", help="a name for this run, kept apart from other runs")
    ev_chat = ev_sub.add_parser(
        "chats", help="simulated people talk to the chat agent until the song is right (resumes)"
    )
    ev_chat.add_argument("--model", help="the agent's provider/model; default: config.yaml's")
    ev_chat.add_argument("--user-model", help="the model playing the people; default: the same")
    ev_chat.add_argument("--ids", help="only these people, comma-separated: lofi-c01,pop-c02")
    ev_chat.add_argument("--label", help="a name for this run, kept apart from other runs")
    ev_chat.add_argument("--max-turns", type=int, default=8)
    ev_chat.add_argument(
        "--heldout", type=int, metavar="ROUND",
        help="a round of held-out people (eval/heldout/roundN.jsonl), run once to measure",
    )  # fmt: skip
    ev_sub.add_parser("baseline", help="score the no-LLM template baseline (seconds)")
    ev_lis = ev_sub.add_parser(
        "listen", help="a blind listening test: the model's tunes against the code's melody"
    )
    ev_lis.add_argument("--model", help="the run's provider/model; default: config.yaml's")
    ev_lis.add_argument("--label", default="tunes", help="the run's label (default: tunes)")
    ev_lis.add_argument("--limit", type=int, help="only the first N songs")
    ev_lis.add_argument("--dir", default="out/listen", help="where to write the test")
    ev_sub.add_parser("report", help="rewrite eval/RESULTS.md from the saved runs")
    for p in ev_sub.choices.values():
        p.add_argument("--prompts", default="eval/prompts.jsonl")
        p.add_argument("--results", default="eval/results", help="folder of run files")
        p.add_argument("--out", default="eval/RESULTS.md")
        p.add_argument("--revisions", default="eval/revisions.jsonl")
        p.add_argument("--scenarios", default="eval/conversations.jsonl")
        p.add_argument("--heldout-dir", default="eval/heldout")
        p.add_argument("--listeners", default="eval/listeners.txt",
                       help="result lines from the blind listening test")  # fmt: skip

    args = parser.parse_args(argv)

    if args.command == "first-sound":
        from staccato.first_sound import run

        run(load_settings(args.config))
    elif args.command == "validate":
        sys.exit(1 if _validate(args.files) else 0)
    elif args.command == "schema":
        _write_schema(args.out)
    elif args.command == "make":
        try:
            sys.exit(_make(args.request, load_settings(args.config), args.open))
        except (RuntimeError, ValueError) as e:
            print(f"✗ {e}")
            sys.exit(1)
    elif args.command == "gallery":
        try:
            sys.exit(
                _gallery(
                    load_settings(args.config),
                    args.serve,
                    args.port,
                    args.publish,
                    not args.no_open,
                )
            )
        except (RuntimeError, ValueError, FileNotFoundError, subprocess.CalledProcessError) as e:
            print(f"✗ {getattr(e, 'stderr', None) or e}")
            sys.exit(1)
    elif args.command == "web":
        sys.exit(_web(load_settings(args.config), args.port, not args.no_open))
    elif args.command == "chat":
        sys.exit(_chat(load_settings(args.config)))
    elif args.command == "revise":
        try:
            sys.exit(_revise(args.plan, args.request, load_settings(args.config), args.open))
        except (RuntimeError, ValueError, FileNotFoundError) as e:
            print(f"✗ {e}")
            sys.exit(1)
    elif args.command == "eval":
        try:
            sys.exit(_eval(args, load_settings(args.config)))
        except (RuntimeError, ValueError, FileNotFoundError) as e:
            print(f"✗ {e}")
            sys.exit(1)
    elif args.command == "serve":
        from staccato.studio.server import build_server
        from staccato.studio.studio import Studio

        build_server(Studio(load_settings(args.config))).run("stdio")
    elif args.command == "play":
        from staccato.play import open_result, play

        try:
            midi_path = play(args.plan, load_settings(args.config))
            if args.open:
                open_result(midi_path, args.open)
        except (ValueError, FileNotFoundError, RuntimeError) as e:
            print(f"✗ {e}")
            sys.exit(1)
