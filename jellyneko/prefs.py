"""Kleine Programm-Einstellungen, die im Fenster/Tray umgeschaltet werden (nicht in der config.toml).

Liegen als preferences.json neben der .exe. Neue Einstellung? Einfach prefs.get("name", standard)
bzw. prefs.set("name", wert) benutzen – fehlt die Datei oder ist sie kaputt, gelten die Standardwerte.
"""

import json
import logging
import os

from .config import APP_DIR

log = logging.getLogger(__name__)
PATH = APP_DIR / "preferences.json"


def _load() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get(name: str, default=None):
    return _load().get(name, default)


def set(name: str, value) -> None:   # noqa: A001 – prefs.set liest sich einfach gut
    data = _load()
    data[name] = value
    tmp = PATH.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, PATH)
    except OSError as exc:
        log.warning("Could not save preference %s: %s", name, exc)
