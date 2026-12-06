"""The contract: what a song plan is. Every other block reads these models."""

import json
from pathlib import Path

from staccato.schema.models import (
    Chord,
    Deviation,
    Melody,
    Mix,
    MotifNote,
    Parts,
    ProducerNote,
    Request,
    Section,
    SongPlan,
)

SCHEMA_FILE = Path(__file__).parents[3] / "schema" / "song_plan.schema.json"


def load_plan(path: str | Path) -> SongPlan:
    """Read and validate a plan from a JSON file. Raises ValidationError if it is wrong."""
    return SongPlan.model_validate_json(Path(path).read_text(encoding="utf-8"))


def json_schema_text() -> str:
    """The JSON Schema for SongPlan, as the LLM planner receives it."""
    return json.dumps(SongPlan.model_json_schema(), indent=2, ensure_ascii=False) + "\n"


__all__ = [
    "Chord",
    "Deviation",
    "Melody",
    "Mix",
    "MotifNote",
    "Parts",
    "ProducerNote",
    "Request",
    "SCHEMA_FILE",
    "Section",
    "SongPlan",
    "json_schema_text",
    "load_plan",
]
