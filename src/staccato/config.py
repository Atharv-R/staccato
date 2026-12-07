"""Load Staccato's settings from config.yaml into one typed object.

Every other module receives a Settings object instead of reading files or
environment variables itself, so there is exactly one place to change behaviour.
"""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: float = Field(0.0, ge=0)  # USD per million input tokens
    output: float = Field(0.0, ge=0)  # USD per million output tokens


class Settings(BaseModel):
    # A typo in config.yaml should be an error, not a silently ignored key.
    model_config = ConfigDict(extra="forbid")

    model: str = "ollama/qwen3.5:9b"
    temperature: float = Field(0.7, ge=0, le=2)
    reasoning_effort: Literal["none", "low", "medium", "high"] | None = "none"
    llm_timeout_s: float = Field(300, gt=0)
    max_retries: int = Field(3, ge=0, le=10)
    seed: int = 7
    backend: Literal["midi"] = "midi"
    out_dir: Path = Path("out")
    runs_log: Path = Path("runs/runs.jsonl")
    soundfont: Path | None = None
    prices_per_million: Prices = Prices()

    @field_validator("soundfont")
    @classmethod
    def _expand_home(cls, v: Path | None) -> Path | None:
        return v.expanduser() if v else None  # "~/SoundFonts/x.sf2" -> your home folder


def load_settings(path: str | Path = "config.yaml") -> Settings:
    """Read settings from a YAML file. A missing file means all defaults."""
    p = Path(path)
    data = yaml.safe_load(p.read_text()) if p.exists() else None
    return Settings.model_validate(data or {})
