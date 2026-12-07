"""The `staccato` command. More subcommands (make, revise) arrive as later blocks are built."""

import argparse
import sys
from pathlib import Path

from pydantic import ValidationError

from staccato.config import load_settings


def _validate(files: list[str]) -> int:
    """Check song plan files: shape first, then fit with the genre.

    Returns the number of files that failed. Warnings are shown but do not fail.
    """
    from staccato.genres.check import check_against_genre
    from staccato.schema import load_plan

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
            issues = check_against_genre(plan)
            errors = [i for i in issues if i.level == "error"]
            warnings = [i for i in issues if i.level == "warning"]
            if errors:
                print(f"✗ {name}: does not fit the {plan.genre} genre, {len(errors)} problem(s)")
                failed += 1
            else:
                print(
                    f"✓ {name}: '{plan.title}', {plan.genre}, {plan.key} {plan.mode}, "
                    f"{plan.bpm} BPM, {plan.total_bars} bars, "
                    f"parts: {', '.join(plan.parts.active())}"
                )
            for issue in errors:
                print(f"    {issue}")
            for issue in warnings:
                print(f"    warning, {issue}")
    return failed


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

    args = parser.parse_args(argv)

    if args.command == "first-sound":
        from staccato.first_sound import run

        run(load_settings(args.config))
    elif args.command == "validate":
        sys.exit(1 if _validate(args.files) else 0)
    elif args.command == "schema":
        _write_schema(args.out)
    elif args.command == "play":
        from staccato.play import open_result, play

        try:
            midi_path = play(args.plan, load_settings(args.config))
            if args.open:
                open_result(midi_path, args.open)
        except (ValueError, FileNotFoundError, RuntimeError) as e:
            print(f"✗ {e}")
            sys.exit(1)
