"""The instrument menu.

The LLM may only pick names from these menus, so every backend can play whatever it
picks. The MIDI file backend uses the General MIDI numbers below; a DAW backend
(Ableton, REAPER) maps the same names to its own presets.
"""

from typing import Literal

# General MIDI program numbers, counted from 0 as MIDI files store them.
GM_PROGRAMS: dict[str, int] = {
    "grand_piano": 0,
    "bright_piano": 1,
    "electric_piano": 4,  # Rhodes-style
    "electric_piano_2": 5,  # FM / DX-style
    "music_box": 10,
    "vibraphone": 11,
    "marimba": 12,
    "organ": 16,
    "nylon_guitar": 24,
    "clean_guitar": 27,
    "acoustic_bass": 32,
    "finger_bass": 33,
    "pick_bass": 34,
    "fretless_bass": 35,
    "synth_bass": 38,
    "synth_bass_2": 39,
    "strings": 48,
    "slow_strings": 49,
    "synth_strings": 50,
    "choir": 52,
    "trumpet": 56,
    "alto_sax": 65,
    "flute": 73,
    "pan_flute": 75,
    "square_lead": 80,
    "saw_lead": 81,
    "new_age_pad": 88,
    "warm_pad": 89,
    "poly_pad": 90,
    "kalimba": 108,
}

# Drum kits, as program numbers in the GS drum bank (FluidSynth and most
# General MIDI SoundFonts support these).
GM_DRUM_KITS: dict[str, int] = {
    "standard": 0,
    "room": 8,
    "power": 16,
    "electronic": 24,
    "tr808": 25,
    "jazz": 32,
    "brush": 40,
}

# General MIDI percussion: on the drum channel, the pitch picks the drum. No clap: the
# SoundFont's clap sounds amateurish, so 2 and 4 are always a snare.
DRUM_SOUNDS: dict[str, int] = {
    "kick": 36,
    "rim": 37,
    "snare": 38,
    "closed_hat": 42,
    "open_hat": 46,
    "floor_tom": 43,
    "low_tom": 45,
    "mid_tom": 47,
    "high_tom": 50,
    "crash": 49,
    "ride": 51,
    "tambourine": 54,
    "shaker": 82,
}

Instrument = Literal[tuple(GM_PROGRAMS)]  # type: ignore[valid-type]
DrumKit = Literal[tuple(GM_DRUM_KITS)]  # type: ignore[valid-type]
DrumSound = Literal[tuple(DRUM_SOUNDS)]  # type: ignore[valid-type]
