"""The `staccato` command. More subcommands (make, revise) arrive in later weekends."""

import argparse

from staccato.config import load_settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="staccato", description="AI music producer agent")
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("first-sound", help="write and render the Weekend 1 test loop")

    args = parser.parse_args(argv)
    settings = load_settings(args.config)

    if args.command == "first-sound":
        from staccato.first_sound import run

        run(settings)
