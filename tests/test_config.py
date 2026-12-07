from pathlib import Path

import pytest
from pydantic import ValidationError

from staccato.config import load_settings

REPO_CONFIG = Path(__file__).parent.parent / "config.yaml"


def test_repo_config_loads():
    settings = load_settings(REPO_CONFIG)
    assert settings.max_retries == 3
    assert settings.backend == "midi"


def test_missing_file_means_defaults(tmp_path):
    settings = load_settings(tmp_path / "nope.yaml")
    assert settings.temperature == 0.7


def test_typo_in_config_is_an_error(tmp_path):
    bad = tmp_path / "config.yaml"
    bad.write_text("max_retires: 5\n")  # misspelled on purpose
    with pytest.raises(ValidationError):
        load_settings(bad)


def test_out_of_range_value_is_an_error(tmp_path):
    bad = tmp_path / "config.yaml"
    bad.write_text("temperature: 5\n")
    with pytest.raises(ValidationError):
        load_settings(bad)


def test_soundfont_path_expands_home(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("soundfont: ~/SoundFonts/x.sf2\n")
    assert load_settings(cfg).soundfont == Path.home() / "SoundFonts" / "x.sf2"
