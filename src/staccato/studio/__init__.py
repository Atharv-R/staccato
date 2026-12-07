"""The Studio block: backends, the Studio that edits sessions, and the MCP server."""

from staccato.studio.backend import Backend, MidiFileBackend
from staccato.studio.studio import OpenSong, Studio

__all__ = ["Backend", "MidiFileBackend", "OpenSong", "Studio"]
