"""Read the explicit asks out of a request, without the model.

If the person says "80 BPM" or "in D minor", that is fixed, and the plan's `request`
records it however the model filled it in. Otherwise a model could pass the
request_honoured rule by quietly rewriting the request to match its own plan.

Only clear, explicit phrases are read. "Sad but hopeful" is left to the model.

A melody is opt-in: many people want just the beat (drums, bass and chords), so the
song gets one only when the request names it (a melody, a hook, a lead, a topline, a
riff, something to sing or hum along to). "Tune" does not count: "a house tune" is a
track.
"""

import re

KEY = re.compile(r"\b(?:in\s+)?([A-G])(#|♯|b|♭|\s+sharp|\s+flat)?\s+(major|minor|maj|min)\b")
BPM = re.compile(r"\b(\d{2,3})\s*bpm\b", re.IGNORECASE)
BARS = re.compile(r"\b(\d{1,3})[\s-]*bars?\b", re.IGNORECASE)  # "32 bars", "a 16-bar loop"
GENRES = {
    "lofi": re.compile(r"\blo[\s-]?fi\b", re.IGNORECASE),
    "house": re.compile(r"\bhouse\b", re.IGNORECASE),
    "pop": re.compile(r"\bpop\b", re.IGNORECASE),
}
MELODY = re.compile(
    r"\b(?:melod\w*|hooks?|hooky|leads?|lead line|topline|top line|riffs?|sing\w*|vocal\w*|"
    r"hum\w*|whistl\w*)\b",
    re.IGNORECASE,
)
ACCIDENTALS = {"#": "#", "♯": "#", "sharp": "#", "b": "b", "♭": "b", "flat": "b"}


def explicit_asks(text: str) -> dict:
    """The fields of a plan's `request` that the text states outright."""
    asks: dict = {}
    if m := KEY.search(text):
        letter, accidental, mode = m.groups()
        asks["key"] = letter + ACCIDENTALS.get((accidental or "").strip(), "")
        asks["mode"] = "major" if mode.startswith("maj") else "minor"
    if (m := BPM.search(text)) and 40 <= int(m.group(1)) <= 200:
        asks["bpm"] = int(m.group(1))
    if (m := BARS.search(text)) and 4 <= int(m.group(1)) <= 256:
        asks["length_bars"] = int(m.group(1))
    named = [genre for genre, pattern in GENRES.items() if pattern.search(text)]
    if len(named) == 1:  # "pop with a house beat" is ambiguous: leave it to the model
        asks["genre"] = named[0]
    return asks


def wants_melody(text: str) -> bool:
    """Whether the request asks for a melody, rather than just a beat."""
    return bool(MELODY.search(text))
