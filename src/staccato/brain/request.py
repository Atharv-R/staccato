"""Read the explicit asks out of a request, without the model.

If the person says "80 BPM" or "in D minor", that is fixed, and the plan's `request`
records it however the model filled it in. Otherwise a model could pass the
request_honoured rule by quietly rewriting the request to match its own plan.

Only clear, explicit phrases are read. "Sad but hopeful" is left to the model.

A melody is opt-in: many people want just the beat (drums, bass and chords), so the
song gets one only when the request names it (a melody, a hook, a lead, a topline, a
riff, something to sing or hum along to). "Tune" does not count: "a house tune" is a
track. Nor does a melody turned down ("no melody") or one the person will play or sing
themselves ("I'll play the lead", "a beat to rap over").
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


# A melody turned down ("no melody", "without a lead", "don't want a hook"), or one the
# person will play or sing themselves ("I'll play the lead", "a beat to rap over"):
# words that name a melody but ask for a beat.
_MELODY_WORD = r"(?:melod\w*|hooks?|leads?|lead line|topline|top line|riffs?|vocals?)"
NO_MELODY = re.compile(
    r"\b(?:no|without|minus|skip|leave\s+out|(?:do\s+not|don'?t|doesn'?t)\s+"
    r"(?:want|need|add|include)|not)\s+(?:a\s+|an\s+|any\s+|the\s+)?(?:[\w-]+\s+)?"
    rf"{_MELODY_WORD}\b"
    r"|\b(?:i'?ll|i\s+will|i'?m\s+going\s+to|i\s+want\s+to|i\s+can)\s+"
    r"(?:play|sing|write|add|do|record)\s+(?:the\s+|a\s+|my\s+own\s+|my\s+)?(?:[\w-]+\s+)?"
    rf"{_MELODY_WORD}\b"
    r"|\b(?:sing|rap)\s+over\b",
    re.IGNORECASE,
)


def wants_melody(text: str) -> bool:
    """Whether the request asks for a melody, rather than just a beat."""
    return bool(MELODY.search(NO_MELODY.sub(" ", text)))


# --- sounds the request binds to a part --------------------------------------------------
# "organ chords", "a melody on flute", "drums out of the intro": a sound named *for a
# part* is as clear as "80 BPM", so code sets it on the first song. A sound named alone
# ("with piano") could be any part, and is left to the model.

SOUND_WORDS: list[tuple[str, str]] = [  # most specific first
    (r"electric\s+piano|e-?piano|rhodes|wurlitzer", "electric_piano"),
    (r"piano", "grand_piano"),
    (r"organ", "organ"),
    (r"(?:string|violin)s?|orchestra\w*", "strings"),
    (r"choir|voices", "choir"),
    (r"(?:warm\s+)?pads?", "warm_pad"),
    (r"(?:electric|clean)\s+guitar", "clean_guitar"),
    (r"(?:acoustic\s+|nylon\s+)?guitar", "nylon_guitar"),
    (r"pan\s+flute", "pan_flute"),
    (r"flute", "flute"),
    (r"vibraphone", "vibraphone"),
    (r"marimba", "marimba"),
    (r"kalimba", "kalimba"),
    (r"music\s+box", "music_box"),
    (r"trumpet", "trumpet"),
    (r"sax(?:ophone)?", "alto_sax"),
    (r"square(?:\s+wave)?", "square_lead"),
    (r"saw(?:tooth)?|synth", "saw_lead"),  # a synth *lead*; for chords, a pad (below)
]
_SOUND = "|".join(f"(?:{w})" for w, _ in SOUND_WORDS)
_A = r"(?:an?\s+|the\s+|some\s+)?"
_ON = r"(?:on|played\s+on|with|from|by)"
CHORDS_SOUND = re.compile(
    rf"\b({_SOUND})\s+(?:chords?|harmony)\b|\bchords?\s+{_ON}\s+{_A}({_SOUND})\b", re.IGNORECASE
)
MELODY_SOUND = re.compile(
    rf"\b({_SOUND})\s+(?:melod\w*|lead|hook|riff|topline)\b"
    rf"|\b(?:melod\w*|lead|hook|topline)\s+{_ON}\s+{_A}({_SOUND})\b",
    re.IGNORECASE,
)
_PART = r"(drums?|beat|bass|chords)"
INTRO_WITHOUT = re.compile(
    rf"\b(?:no\s+){_PART}\s+in\s+the\s+intro\b"
    rf"|\b{_PART}\s+(?:out\s+of|sit(?:s|ting)?\s+out(?:\s+of)?)\s+the\s+intro\b"
    rf"|\bintro\s+(?:without|with\s+no)\s+(?:the\s+|any\s+)?{_PART}\b",
    re.IGNORECASE,
)


def _instrument(word: str, part: str) -> str:
    for pattern, instrument in SOUND_WORDS:
        if re.fullmatch(pattern, word, re.IGNORECASE):
            if instrument == "saw_lead" and part == "chords" and word.lower() == "synth":
                return "poly_pad"
            return instrument
    raise ValueError(word)  # unreachable: the word came from _SOUND


def named_sounds(text: str) -> dict:
    """Sounds the request names for a part: {"chords": instrument, "melody": instrument,
    "intro_without": [parts]}, each only when stated outright."""
    named: dict = {}
    for part, pattern in (("chords", CHORDS_SOUND), ("melody", MELODY_SOUND)):
        if m := pattern.search(text):
            named[part] = _instrument(next(g for g in m.groups() if g), part)
    out = []
    for m in INTRO_WITHOUT.finditer(text):
        word = next(g for g in m.groups() if g).lower()
        role = "drums" if word.startswith(("drum", "beat")) else word
        if role not in out:
            out.append(role)
    if out:
        named["intro_without"] = out
    return named
