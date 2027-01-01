"""Pfade, Standardwerte und das Laden der config.toml (inkl. Live-Reload)."""

import copy
from collections import defaultdict
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import tomllib
from pathlib import Path

from . import config_names
from .credentials import FIELDS, PLACEHOLDER_MARK, CredentialStore
from .legacy_config_comments import LEGACY_COMMENT_TRANSLATIONS
from .legacy_config_blocks import LEGACY_COMMENT_BLOCKS
from .template import english_template_text

log = logging.getLogger(__name__)
_save_lock = threading.Lock()


SOURCE_DIR = Path(__file__).resolve().parent.parent   # JellyNeko\source


def _app_dir() -> Path:
    # Als .exe: Ordner der .exe. Beim Starten aus dem Quellcode: der JellyNeko-Ordner
    # über source\ – also derselbe Ort, an dem auch die .exe liegt.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return SOURCE_DIR.parent


def resource(name: str) -> Path:
    """Datei, die mit in die .exe gepackt wurde (bzw. im source-Ordner liegt)."""
    return Path(getattr(sys, "_MEIPASS", SOURCE_DIR)) / name


APP_DIR = _app_dir()
CONFIG_PATH = APP_DIR / "config.toml"
EXAMPLE_PATH = APP_DIR / "config.example.toml"
CACHE_DIR = APP_DIR / "cache"
LOG_PATH = APP_DIR / "jellyneko.log"
MISSING_LOG_PATH = APP_DIR / "not_found.log"   # was AniList nicht zuordnen konnte (Specials usw.)
CREDENTIALS_PATH = APP_DIR / "credentials.dat"     # Server, API-Keys & IDs – verschlüsselt, siehe credentials.py

# Standardwerte. Alles, was in der config.toml fehlt, wird hiermit aufgefüllt.
DEFAULTS: dict = {
    "jellyfin": {
        "url": "",
        "api_key": "",
        "benutzer": "",
        "geraet": "",
        "bibliotheken": [],
        "abfrage_intervall": 3,
    },
    "discord": {
        "application_id": "",
        "name": ["{title}", "{episode_label}"],   # leer = App-Name aus dem Developer Portal
        "typ": "schaut",
        "status_anzeige": "name",
        "bei_pause_anzeigen": True,
        "pause_ausblenden_nach": 20,
        "folgenwechsel_puffer": 15,   # Sekunden, die die Anzeige stehen bleibt, wenn kurz nichts läuft
        "tempo_erkennen": True,
    },
    # Gemeinsames Aussehen aller Arten (jede Art kann es überschreiben, z. B. [film.anzeige])
    "anzeige": {
        "emoji_set": "standard",
        "trenner": " • ",
        "rating_stil": "zehn",
        "max_genres": 2,
        "max_folgentitel": 20,
        "folgenzaehler": True,
        "zaehler_format": " ({episode} of {episode_count})",
    },
    "mal": {
        "client_id": "",   # optional – ohne Client-ID gibt es nur AniList
    },
    # Bibliothek -> Art ("anime", "film", "serie"). Fehlt eine: „Anime“ im Namen -> anime,
    # sonst film bzw. serie je nach Eintrag (siehe arten.py).
    "arten": {},
    # ---- Die Arten: je eigene Zeilen, Links & Buttons (arten.py) ----
    "anime": {
        "quelle": "myanimelist",   # zuerst gefragt; die andere ("anilist") ist das Backup
        "mapping_auto_update": True,
        "cover_quelle": "jellyfin",  # jellyfin, myanimelist oder anilist
        "cover_vorschau": "wsrv",  # original oder wsrv (Quadrat; TMDB braucht wsrv dafür nicht)
        "zeile_1": ["{emoji.title} {title}"],
        "zeile_2": ["{emoji.episode} S{season:02}E{episode:02}", "{episode_title}{episode_counter}"],
        "zeile_2_pause": ["{emoji.pause} Paused", "S{season:02}E{episode:02}{episode_counter}"],
        "zeile_2_special": ["{emoji.episode} {episode_label}", "{episode_title}{episode_counter}"],
        "zeile_2_special_pause": ["{emoji.pause} Paused", "{episode_label}{episode_counter}"],
        "zeile_2_film": ["{emoji.year} {year}", "{emoji.rating} {rating}", "{emoji.genres} {genres}"],
        "zeile_2_film_pause": ["{emoji.pause} Paused", "{position} / {duration}"],
        "links": {"titel": "{mal_url}", "zeile_2": "", "cover": "{cover}", "play_pause_icon": ""},
        "buttons": [
            {"label": "AniList", "url": "{anilist_url}"},
            {"label": "MyAnimeList", "url": "{mal_url}"},
        ],
    },
    "film": {
        "cover_vorschau": "wsrv",
        "zeile_1": ["{emoji.title} {title}"],
        "zeile_2": ["{emoji.year} {year}", "{emoji.rating} {rating}", "{emoji.genres} {genres}"],
        "zeile_2_pause": ["{emoji.pause} Paused", "{position} / {duration}"],
        "links": {"titel": "{letterboxd_url}", "zeile_2": "", "cover": "{cover}", "play_pause_icon": ""},
        "buttons": [
            {"label": "IMDb", "url": "{imdb_url}"},
            {"label": "Letterboxd", "url": "{letterboxd_url}"},
        ],
    },
    "serie": {
        "cover_vorschau": "wsrv",
        "zeile_1": ["{emoji.title} {title}"],
        "zeile_2": ["{emoji.episode} S{season:02}E{episode:02}", "{episode_title}{episode_counter}"],
        "zeile_2_pause": ["{emoji.pause} Paused", "S{season:02}E{episode:02}{episode_counter}"],
        "zeile_2_special": ["{emoji.episode} {episode_label}", "{episode_title}{episode_counter}"],
        "zeile_2_special_pause": ["{emoji.pause} Paused", "{episode_label}{episode_counter}"],
        "zeile_2_film": ["{emoji.year} {year}", "{emoji.rating} {rating}", "{emoji.genres} {genres}"],
        "zeile_2_film_pause": ["{emoji.pause} Paused", "{position} / {duration}"],
        "links": {"titel": "{imdb_url}", "zeile_2": "", "cover": "{cover}", "play_pause_icon": ""},
        "buttons": [
            {"label": "IMDb", "url": "{imdb_url}"},
            {"label": "TMDB", "url": "{tmdb_url}"},
        ],
    },
    "meldungen": {                 # Zuordnungs-Meldungen (Anime/Special passt nicht zu MAL/AniList)
        "windows": True,           # Windows-Meldung
        "ton": "ping",             # "aus", "ping", "standard", "hinweis" oder Pfad zu einer .wav
        "auch_hinweise": False,    # auch Kleinigkeiten melden (stehen sonst nur im Fenster)
    },
    "hover": {
        "cover": "Click me",
        "play": "Play",
        "pause": "Pause",
    },
    "bilder": {
        "cover_fallback": "",
        "play_icon": "https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/25b6.png",
        "pause_icon": "https://cdn.jsdelivr.net/gh/jdecked/twemoji@15.1.0/assets/72x72/23f8.png",
    },
    "emoji_sets": {
        "standard": {"titel": "🎬", "folge": "📺", "jahr": "📅", "rating": "⭐", "genres": "🎭", "studio": "🏢", "pause": "⏸️"},
    },
}


def _merge(base: dict, override: dict) -> dict:
    """Legt die Werte aus override über base (verschachtelte Tabellen werden gemischt)."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def _save_text(path: Path, text: str, newline: str | None = None) -> None:
    """Replace the file in one step, so the other thread never reads half of it."""
    with _save_lock:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8", newline=newline)
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:   # being read right now
                if attempt == 19:
                    temporary.unlink(missing_ok=True)
                    raise
                time.sleep(0.05)


def _value_end(lines: list[str], start: int) -> int:
    """Last line of the value that begins in line `start` (lists may span several lines)."""
    for end in range(start, len(lines)):
        try:
            tomllib.loads("".join(lines[start:end + 1]))
            return end
        except tomllib.TOMLDecodeError:
            continue
    return start


def _toml(value) -> str:
    """Python-Wert -> TOML-Text (reicht für Texte, Zahlen, true/false und Listen davon)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)   # JSON-Strings sind gültige TOML-Strings


def _toml_key(key: str) -> str:
    """Schlüssel, wie er in der Datei steht: einfache Namen ohne, alles andere in Anführungszeichen
    ("Anime Movies" = …)."""
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key, ensure_ascii=False)


def _write_toml_value(path: Path, section: str, key: str, value) -> None:
    """Ersetzt `key = …` im Abschnitt [section] (auch mehrzeilige Listen). Fehlt die Zeile,
    kommt sie unter den letzten Wert des Abschnitts (bzw. direkt unter die Überschrift);
    fehlt der Abschnitt, ans Ende.
    Der Schlüssel wird auch gefunden, wenn er in der Datei in "…" oder '…' steht."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    new_line = f"{_toml_key(key)} = {_toml(value)}\n"
    key_line = re.compile(rf"""\s*(?:{re.escape(key)}|"{re.escape(key)}"|'{re.escape(key)}')\s*=""")
    current, insert_at, i = None, None, 0
    while i < len(lines):
        line = lines[i]
        head = re.match(r"\s*\[\[?([^\[\]]+)\]", line)
        if head:
            current = head.group(1).strip()
            if current == section:
                insert_at = i + 1
        elif current == section and re.match(r"\s*[^#\s].*=", line):   # ein Wert des Abschnitts
            end = _value_end(lines, i)
            if key_line.match(line):
                lines[i:end + 1] = [new_line]
                _save_text(path, "".join(lines))
                return
            insert_at, i = end + 1, end
        i += 1
    if insert_at is None:
        lines += ["\n", f"[{section}]\n", new_line]
    else:
        lines.insert(insert_at, new_line)
    _save_text(path, "".join(lines))


def _remove_toml_section(path: Path, section: str) -> None:
    """Delete [section] with its values. Comments after the last value belong to what follows and stay."""
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(rf"\s*\[{re.escape(section)}\]\s*(#.*)?$", line)), None)
    if start is None:
        return
    end = start
    for i in range(start + 1, len(lines)):
        if lines[i].lstrip().startswith("["):
            break
        if re.match(r"\s*[^#\s].*=", lines[i]):
            end = i
    if start and not lines[start - 1].strip():
        start -= 1
    result = "".join(lines[:start] + lines[end + 1:])
    expected = tomllib.loads(original)
    table = expected
    *parents, name = section.split(".")
    for part in parents:
        table = table[part]
    del table[name]
    if tomllib.loads(result) != expected:
        raise ValueError("config.toml has an unusual layout; remove the section there by hand")
    _save_text(path, result)


def _upgrade(user: dict) -> list[str]:
    """Alte config.toml (vor den Arten): Zeilen standen in [anzeige], Links in [links], Buttons in
    [[buttons]] – und galten für alles. Die gehören jetzt zu [anime]; Filme & Serien haben eigene.
    Wird nur beim Laden umgehängt, die Datei bleibt, wie sie ist. Gibt zurück, was umgehängt wurde."""
    anime, look, moved = user.setdefault("anime", {}), user.get("anzeige") or {}, []
    for key in [k for k in look if k.startswith("zeile_")]:
        anime.setdefault(key, look.pop(key))
        moved.append(f"[anzeige] {key}")
    for key in ("links", "buttons"):
        if key in user:
            anime.setdefault(key, user.pop(key))
            moved.append(f"[[{key}]]" if key == "buttons" else f"[{key}]")
    return moved


def _legacy_default_changes(user: dict) -> list[tuple[str, str, object]]:
    changes: list[tuple[str, str, object]] = []
    for section in ("anime", "film", "serie", "anzeige"):
        values = user.get(section) or {}
        for key in ("zeile_2_pause", "zeile_2_special_pause", "zeile_2_film_pause"):
            pause = values.get(key)
            if isinstance(pause, list) and pause and pause[0] == "{emoji.pause} Pausiert":
                updated = list(pause)
                updated[0] = "{emoji.pause} Paused"
                changes.append((section, key, updated))
    old_hover = {"cover": ("bshhhhhhhh :d", "Click me"), "play": ("kyarooooo", "Play"), "pause": ("pwouswe :c", "Pause")}
    for section in ("hover", "anime.hover", "film.hover", "serie.hover"):
        values = user.get("hover") if section == "hover" else (user.get(section.split(".")[0]) or {}).get("hover")
        for key, (old, new) in old_hover.items():
            if (values or {}).get(key) == old:
                changes.append((section, key, new))
    counter = (user.get("anzeige") or {}).get("zaehler_format")
    if counter == " ({folge} von {folgen})":
        changes.append(("anzeige", "zaehler_format", " ({folge} of {folgen})"))
    return changes


def _migrate_legacy_defaults(path: Path, user: dict, *, create_backup: bool = True) -> bool:
    """Translate only exact legacy default templates; preserve customized text."""
    changes = _legacy_default_changes(user)
    if not changes:
        return False
    if create_backup:
        from . import backup
        backup.create_backup(path.parent)
    for section, key, value in changes:
        _write_toml_value(path, section, key, value)
    return True


_SECTION_LINE = re.compile(r"^\s*(\[\[?[^]]+\]\]?)\s*$")
_KEY_LINE = re.compile(r"^\s*([A-Za-z0-9_\"'-]+)\s*=")


def _translate_comment_blocks(original: str) -> tuple[str, bool]:
    """Use unchanged TOML anchors to identify exact old comment blocks safely."""
    section = "@before"
    section_counts: dict[str, int] = defaultdict(int)
    key_counts: dict[tuple[str, str], int] = defaultdict(int)
    pending: list[str] = []
    output: list[str] = []
    changed = False
    newline = "\r\n" if "\r\n" in original else "\n"

    def flush(anchor: str) -> None:
        nonlocal changed
        pair = LEGACY_COMMENT_BLOCKS.get(anchor)
        old_block = tuple(line.rstrip("\r\n") for line in pending)
        if pair is not None and old_block == pair[0]:
            output.extend(line + newline for line in pair[1])
            changed = True
        else:
            output.extend(pending)
        pending.clear()

    for line in original.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        section_match = _SECTION_LINE.match(body)
        key_match = _KEY_LINE.match(body) if not section_match else None
        if section_match:
            name = section_match.group(1)
            section_counts[name] += 1
            section = f"{name}#{section_counts[name]}"
            anchor = f"{section}|@section"
        elif key_match:
            key = key_match.group(1)
            key_counts[(section, key)] += 1
            anchor = f"{section}|{key}#{key_counts[(section, key)]}"
        else:
            pending.append(line)
            continue
        flush(anchor)
        output.append(line)
    flush("@after")
    return "".join(output), changed


def _migrate_names(path: Path, *, create_backup: bool = True) -> bool:
    """Translate the German setting names of earlier versions; values and own comments stay."""
    original = path.read_text(encoding="utf-8")
    translated = config_names.translate(original)
    if translated == original:
        return False
    if create_backup:
        from . import backup
        backup.create_backup(path.parent)
    _save_text(path, translated, newline="")
    return True


def _has_legacy_comments(path: Path) -> bool:
    text, changed = _translate_comment_blocks(path.read_text(encoding="utf-8"))
    return changed or any(LEGACY_COMMENT_TRANSLATIONS.get(line.rstrip("\r\n"), line.rstrip("\r\n"))
                          != line.rstrip("\r\n") for line in text.splitlines(keepends=True))


def _migrate_legacy_comments(path: Path, *, create_backup: bool = True) -> bool:
    """Translate only exact, known legacy template comment lines; preserve all other text."""
    original = path.read_text(encoding="utf-8")
    translated, changed = _translate_comment_blocks(original)
    lines = translated.splitlines(keepends=True)
    updated: list[str] = []
    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        replacement = LEGACY_COMMENT_TRANSLATIONS.get(body) if body.lstrip().startswith("#") else None
        if replacement is not None and replacement != body:
            body = replacement
            changed = True
        updated.append(body + ending)
    if not changed:
        return False
    if create_backup:
        from . import backup
        backup.create_backup(path.parent)
    _save_text(path, "".join(updated), newline="")
    return True


def _migrate_legacy_placeholders(path: Path, *, create_backup: bool = True) -> bool:
    """Use equivalent English placeholder names in the editable configuration."""
    original = path.read_text(encoding="utf-8")
    translated = english_template_text(original)
    if translated == original:
        return False
    if create_backup:
        from . import backup
        backup.create_backup(path.parent)
    _save_text(path, translated, newline="")
    return True


class ConfigStore:
    """Hält die aktuelle Config und lädt sie neu, sobald die Datei gespeichert wird."""

    def __init__(self) -> None:
        self.data: dict = copy.deepcopy(DEFAULTS)
        self.error: str | None = None
        self._stamp: tuple | None = None
        self.credentials = CredentialStore(CREDENTIALS_PATH)

    def ensure_exists(self) -> bool:
        """Legt config.toml (und die Beispieldatei) an. True, wenn die Config neu erstellt wurde."""
        example = resource("config.example.toml")
        if example.resolve() != EXAMPLE_PATH.resolve():
            shutil.copyfile(example, EXAMPLE_PATH)  # Beispiel immer aktuell halten
        if CONFIG_PATH.exists():
            return False
        shutil.copyfile(example, CONFIG_PATH)
        log.info("Created config.toml: %s", CONFIG_PATH)
        return True

    def reload_if_changed(self) -> bool:
        """Lädt neu, wenn sich config.toml ODER credentials.dat geändert hat. True bei erfolgreichem Neuladen."""
        try:
            stamp = (CONFIG_PATH.stat().st_mtime, self.credentials.mtime())
        except FileNotFoundError:
            self.error = f"config.toml is missing ({CONFIG_PATH})"
            return False
        if stamp == self._stamp:
            return False
        self._stamp = stamp
        try:
            text = CONFIG_PATH.read_text(encoding="utf-8")
            if text.startswith("\ufeff"):   # invisible mark that some editors add; TOML does not allow it
                text = text.removeprefix("\ufeff")
                _save_text(CONFIG_PATH, text)
                self._stamp = (CONFIG_PATH.stat().st_mtime, self.credentials.mtime())
            user = tomllib.loads(text)
        except OSError as exc:   # for example, still being saved by an editor
            self._stamp = None
            self.error = f"Could not read config.toml: {exc.strerror or exc}"
            return False
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            self.error = f"Error in config.toml: {exc}"
            log.error(self.error)
            return False
        try:
            comments_need_migration = _has_legacy_comments(CONFIG_PATH)
            defaults_need_migration = bool(_legacy_default_changes(user))
            raw_config = CONFIG_PATH.read_text(encoding="utf-8")
            placeholders_need_migration = english_template_text(raw_config) != raw_config
            names_need_migration = config_names.translate(raw_config) != raw_config
            if (comments_need_migration or defaults_need_migration or placeholders_need_migration
                    or names_need_migration):
                from . import backup
                backup.create_backup(CONFIG_PATH.parent)
            comments_changed = _migrate_legacy_comments(CONFIG_PATH, create_backup=False)
            defaults_changed = _migrate_legacy_defaults(CONFIG_PATH, user, create_backup=False)
            placeholders_changed = _migrate_legacy_placeholders(CONFIG_PATH, create_backup=False)
            names_changed = _migrate_names(CONFIG_PATH, create_backup=False)   # last: the steps above know the old names
            if comments_changed or defaults_changed or placeholders_changed or names_changed:
                # Read back the preserved file representation before credential handling.
                user = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                self._stamp = (CONFIG_PATH.stat().st_mtime, self.credentials.mtime())
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            log.warning("Could not update the old config format: %s", exc)
            try:
                user = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            except (tomllib.TOMLDecodeError, UnicodeDecodeError) as parse_exc:
                self.error = f"Error in config.toml: {parse_exc}"
                log.error(self.error)
                return False
        user = config_names.to_internal(user)
        try:
            # Zugangsdaten, die (noch) im Klartext in der config.toml stehen, verschlüsselt wegspeichern
            self.credentials.absorb(user, CONFIG_PATH)
        except OSError as exc:
            log.warning("Could not encrypt credentials: %s", exc)
        moved = _upgrade(user)
        if moved:
            log.warning("config.toml uses an old format – %s now applies to [anime]. Movies and TV shows have "
                        "their own sections [movie]/[tv]; see config.example.toml.", ", ".join(moved))
        self.data = _merge(DEFAULTS, user)
        self.credentials.apply(self.data)
        self.error = None
        log.info("Config loaded.")
        return True

    def write(self, section: str, key: str, value) -> None:
        """Ändert EINEN Wert direkt in der config.toml (z. B. aus dem Fenster heraus).
        Kommentare und alles andere bleiben unberührt; Live-Reload übernimmt den Rest."""
        section, key, value = config_names.to_file(section, key, value)
        _write_toml_value(CONFIG_PATH, section, key, value)
        log.info("config.toml: [%s] %s = %s", section, key, _toml(value))

    def remove_section(self, section: str) -> None:
        """Delete a whole section, such as an emoji set of the user's own."""
        section = config_names.to_file(section, "", "")[0]
        _remove_toml_section(CONFIG_PATH, section)
        log.info("config.toml: [%s] removed", section)

    def value(self, section: str, key: str) -> str:
        """Aktueller Wert als Text – Beispielwerte ("HIER_…") zählen als leer."""
        value = str(self.data.get(section, {}).get(key) or "").strip()
        return "" if PLACEHOLDER_MARK in value else value

    def missing(self) -> list[str]:
        """Pflichtfelder („Einstellungen → API / Credentials“), die noch leer sind."""
        return [f"{f.group} {f.label}" for f in FIELDS if f.required and not self.value(f.section, f.key)]
