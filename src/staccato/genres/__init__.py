"""Load genre profiles from the YAML files in this folder."""

from functools import cache
from pathlib import Path

import yaml

from staccato.genres.profile import DrumPattern, GenreProfile

GENRE_DIR = Path(__file__).parent


@cache
def load_genre(name: str) -> GenreProfile:
    path = GENRE_DIR / f"{name}.yaml"
    if not path.exists():
        known = ", ".join(available_genres())
        raise ValueError(f"no genre profile called '{name}' (available: {known})")
    return GenreProfile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def available_genres() -> list[str]:
    return sorted(p.stem for p in GENRE_DIR.glob("*.yaml"))


__all__ = ["DrumPattern", "GenreProfile", "available_genres", "load_genre"]
