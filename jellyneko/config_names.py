"""English names in config.toml.

The program code grew up with German setting names. Users only ever see and edit the English ones:
  - to_internal()  reads a config (English, old German, or mixed) into the names used by the code
  - to_file()      translates a single setting before it is written
  - translate()    converts an existing German config.toml, keeping comments, order and values

New setting with a German name in the code? Add its English name below.
"""

import re
import tomllib

from .config_comments import COMMENTS

SECTIONS = {"arten": "media_types", "anzeige": "display", "bilder": "images", "meldungen": "notifications",
            "film": "movie", "serie": "tv"}
EMOJI_SETS = {"nacht": "night"}
_LINES = {
    "zeile_1": "line_1", "zeile_2": "line_2", "zeile_2_pause": "line_2_paused",
    "zeile_2_special": "line_2_special", "zeile_2_special_pause": "line_2_special_paused",
    "zeile_2_film": "line_2_movie", "zeile_2_film_pause": "line_2_movie_paused",
}
# Kind of table -> {name in the code: name in the file}
KEYS = {
    "jellyfin": {"benutzer": "username", "geraet": "device", "bibliotheken": "libraries",
                 "abfrage_intervall": "check_interval"},
    "discord": {"typ": "activity_type", "status_anzeige": "status_text", "bei_pause_anzeigen": "show_when_paused",
                "pause_ausblenden_nach": "hide_pause_after", "folgenwechsel_puffer": "episode_change_delay",
                "tempo_erkennen": "detect_speed"},
    "anzeige": {"trenner": "separator", "rating_stil": "rating_style", "max_folgentitel": "max_episode_title",
                "folgenzaehler": "show_episode_count", "zaehler_format": "episode_count_format", **_LINES},
    "meldungen": {"ton": "sound", "auch_hinweise": "extra_notes"},
    "media": {"quelle": "source", "cover_quelle": "cover_source", "cover_vorschau": "cover_preview", **_LINES},
    "links": {"titel": "title", "zeile_2": "line_2"},
    "emoji": {"titel": "title", "folge": "episode", "jahr": "year"},
}
# (Kind of table, name in the code) -> {value in the code: value in the file}
VALUES = {
    ("discord", "typ"): {"schaut": "watching", "spielt": "playing", "hoert": "listening"},
    ("discord", "status_anzeige"): {"zeile_1": "line_1", "zeile_2": "line_2"},
    ("anzeige", "emoji_set"): EMOJI_SETS,
    ("anzeige", "rating_stil"): {"zehn": "number", "prozent": "percent", "von_zehn": "out_of_ten"},
    ("meldungen", "ton"): {"aus": "off", "hinweis": "alert"},
    ("media", "cover_quelle"): {"hauptquelle": "primary"},
    ("arten", "*"): {"film": "movie", "serie": "tv"},
}


def _flip(names: dict) -> dict:
    return {new: old for old, new in names.items()}


_SECTIONS_BACK, _EMOJI_BACK = _flip(SECTIONS), _flip(EMOJI_SETS)
_KEYS_BACK = {kind: _flip(names) for kind, names in KEYS.items()}
_VALUES_BACK = {place: _flip(names) for place, names in VALUES.items()}


def _internal_path(path: list[str]) -> list[str]:
    if path and path[0] == "emoji_sets":
        return [path[0], *(_EMOJI_BACK.get(part, part) for part in path[1:])]
    return [_SECTIONS_BACK.get(part, part) for part in path]


def _file_path(path: list[str]) -> list[str]:
    if path and path[0] == "emoji_sets":
        return [path[0], *(EMOJI_SETS.get(part, part) for part in path[1:])]
    return [SECTIONS.get(part, part) for part in path]


def _kind(path: list[str]) -> str:
    """Which table of KEYS applies to a section, given with the names used by the code."""
    if not path:
        return ""
    if path[0] == "emoji_sets":
        return "emoji" if len(path) == 2 else ""
    return "media" if path in (["anime"], ["film"], ["serie"]) else path[-1]


def _translate_value(table: dict, kind: str, key: str, value):
    names = table.get((kind, key)) or (table.get((kind, "*")) if kind == "arten" else None)
    return names.get(value.casefold(), value) if names and isinstance(value, str) else value


def to_internal(data: dict, _path: tuple[str, ...] = ()) -> dict:
    """Config as read from the file -> names used by the code. An English name wins over an old German one."""
    path, result = list(_path), {}
    keys = _KEYS_BACK.get(_kind(path), {})
    # Old names first, so that a current name overwrites them.
    for key, value in sorted(data.items(), key=lambda item: _is_current(path, item[0])):
        if isinstance(value, dict):
            name = _internal_path([*_file_path(path), key])[-1] if path != ["arten"] else key
            inner = to_internal(value, (*path, name))
            result[name] = {**result[name], **inner} if isinstance(result.get(name), dict) else inner
        else:
            name = keys.get(key, key)
            result[name] = _translate_value(_VALUES_BACK, _kind(path), name, value)
    return result


def _is_current(path: list[str], key: str) -> bool:
    return key not in KEYS.get(_kind(path), {}) and not (not path and key in SECTIONS)


def to_file(section: str, key: str, value) -> tuple[str, str, object]:
    """One setting with the names used by the code -> section, key and value as they stand in the file."""
    path = section.split(".")
    kind = _kind(path)
    return (".".join(_file_path(path)), KEYS.get(kind, {}).get(key, key), _translate_value(VALUES, kind, key, value))


# ---------- converting an existing file ----------

# Explanations behind a setting in the former German template
_INLINE = {
    "# Klick auf Zeile 1 (Titel) → MyAnimeList-Seite": "# click the title → MyAnimeList page",
    "# Klick auf Zeile 2": "# click line 2",
    "# Klick aufs Cover → Cover in voller Größe im Browser": "# click the cover → full-size cover in the browser",
    "# Klick aufs kleine ▶/⏸-Symbol": "# click the small ▶/⏸ icon",
    "# Klick auf den Titel → Letterboxd": "# click the title → Letterboxd",
    "# Klick aufs Cover → Poster in groß": "# click the cover → large poster",
    "# Klick auf den Titel → IMDb": "# click the title → IMDb",
}
_HEADER = re.compile(r"^(\s*(?:#\s*)?\[\[?)([A-Za-z0-9_.-]+)(\]\]?\s*(?:#.*)?)$", re.DOTALL)
_SETTING = re.compile(r"""^(\s*(?:#\s*)?)("[^"]*"|'[^']*'|[A-Za-z0-9_-]+)(\s*=\s*)(.*)$""", re.DOTALL)
_TEXT = re.compile(r"""^(["'])([^"']*)\1""")


def _translate_line(line: str, path: list[str]) -> str:
    match = _SETTING.match(line)
    if not match:
        return line
    start, key, equals, rest = match.groups()
    kind = _kind(path)
    text = _TEXT.match(rest)
    if kind == "arten":   # the key is a library name and must stay as it is
        key_in_code = "*"
    else:
        key_in_code = key
        key = KEYS.get(kind, {}).get(key, key)
    if text:
        value = _translate_value(VALUES, kind, key_in_code, text[2])
        rest = f"{text[1]}{value}{text[1]}{rest[text.end():]}"
    return f"{start}{key}{equals}{rest}"


def translate(original: str) -> str:
    """Old German names -> English ones. Returns the text unchanged if the result would mean something else."""
    path: list[str] = []
    comment_path: list[str] | None = None   # inside a commented-out example block
    lines = []
    for line in original.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        is_comment = body.lstrip().startswith("#")
        if is_comment and body in COMMENTS:
            lines.append(COMMENTS[body] + ending)
            continue
        header = _HEADER.match(body)
        if header:
            internal = _internal_path(header[2].split("."))
            if is_comment:
                comment_path = internal
            else:
                path, comment_path = internal, None
            body = f"{header[1]}{'.'.join(_file_path(internal))}{header[3]}"
        else:
            if not is_comment:
                comment_path = None
            body = _translate_line(body, comment_path if is_comment and comment_path else path)
        start, mark, comment = body.partition("  # ")
        if f"# {comment}" in _INLINE:
            body = f"{start}  {_INLINE[f'# {comment}']}"
        lines.append(body + ending)
    result = "".join(lines)
    if result == original:
        return original
    try:
        same = to_internal(tomllib.loads(result)) == to_internal(tomllib.loads(original))
    except tomllib.TOMLDecodeError:
        return original
    return result if same else original
