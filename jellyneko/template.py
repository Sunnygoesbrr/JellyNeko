"""Mini-Vorlagen-Engine für die Discord-Zeilen.

Eine Zeile ist eine Liste von Bausteinen, z. B.
    ["{emoji.folge} S{staffel}E{folge:02}", "{emoji.jahr} {jahr}"]
Die Bausteine werden mit dem Trenner verbunden. Ist ein Platzhalter in einem
Baustein leer (z. B. kein Rating gefunden), fällt der ganze Baustein weg,
damit keine halben Sachen wie "⭐ " oder doppelte Trenner übrig bleiben.
"""

import string
import re


# Existing names stay valid; this table also drives editor and config translations.
ENGLISH_PLACEHOLDERS = {
    "titel": "title",
    "serie": "series",
    "folgentitel": "episode_title",
    "folgentitel_ganz": "full_episode_title",
    "staffel": "season",
    "folge": "episode",
    "folgen": "episode_count",
    "zaehler": "episode_counter",
    "kennung": "episode_label",
    "jahr": "year",
    "kritiker": "critic_rating",
    "fsk": "age_rating",
    "bibliothek": "library",
    "geraet": "device",
    "laenge": "duration",
    "tempo": "speed",
    "emoji.titel": "emoji.title",
    "emoji.folge": "emoji.episode",
    "emoji.jahr": "emoji.year",
}
_PLACEHOLDER_TOKEN = re.compile(r"(?<!\{)\{([a-z_]+(?:\.[a-z_]+)?)(:[^{}]*)?\}(?!\})")


def english_template_text(text: str) -> str:
    """Translate known template fields without touching custom text or format specs."""
    return _PLACEHOLDER_TOKEN.sub(
        lambda match: "{" + ENGLISH_PLACEHOLDERS.get(match[1], match[1]) + (match[2] or "") + "}",
        text,
    )


class EmojiSet:
    """Erlaubt {emoji.xyz} in Vorlagen. Unbekannte Namen ergeben einfach nichts."""

    def __init__(self, emojis: dict[str, str]) -> None:
        self._emojis = emojis

    def __getattr__(self, name: str) -> str:
        if name in self._emojis:
            return self._emojis[name]
        legacy = {"title": "titel", "episode": "folge", "year": "jahr"}.get(name)
        return self._emojis.get(legacy, "") if legacy else ""


_MISSING = object()


class _Formatter(string.Formatter):
    """str.format, das leere/unbekannte Platzhalter merkt statt abzustürzen."""

    def __init__(self) -> None:
        super().__init__()
        self.had_empty = False

    def get_field(self, field_name, args, kwargs):
        try:
            return super().get_field(field_name, args, kwargs)
        except (KeyError, AttributeError, IndexError):
            return _MISSING, field_name

    def format_field(self, value, format_spec):
        if value is None or value is _MISSING:
            self.had_empty = True
            return ""
        try:
            return super().format_field(value, format_spec)
        except (ValueError, TypeError):
            return str(value)


def render_segment(text: str, values: dict, separator: str = "") -> str | None:
    """Ein Baustein. None, wenn ein Platzhalter darin leer ist.

    Beginnt oder endet er mit dem Trenner, weil ein Platzhalter "" war
    ("{folgentitel}{zaehler}" ohne Folgentitel -> "• 22/24"), fliegt der Trenner raus.
    """
    formatter = _Formatter()
    try:
        result = formatter.vformat(text, (), values)
    except (ValueError, IndexError):  # kaputte Klammern o. Ä. -> Text so lassen
        return text
    if formatter.had_empty:
        return None
    result = result.strip()
    sep = separator.strip()
    if sep:
        result = result.removeprefix(sep).removesuffix(sep).strip()
    return result or None


def render_line(segments: str | list[str], values: dict, separator: str) -> str:
    """Ganze Zeile aus Bausteinen bauen."""
    if isinstance(segments, str):
        segments = [segments]
    parts = [part for seg in segments if (part := render_segment(seg, values, separator))]
    return separator.join(parts)
