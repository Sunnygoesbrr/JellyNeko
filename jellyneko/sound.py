"""Ton für Zuordnungs-Meldungen – nur Windows-Bordmittel (winsound), keine Zusatzpakete.

[meldungen] ton in der config.toml:
    "aus"        kein Ton
    "ping"       kurzes Ping (Windows „Sofortnachricht“)
    "standard"   Windows-Benachrichtigung
    "hinweis"    Windows „Hinweis“
    oder eine eigene .wav-Datei:   ton = 'C:\\Sounds\\nyan.wav'
Weiterer Windows-Ton? Unten in SOUNDS eintragen (Namen: Systemsteuerung → Sound → Sounds bzw.
Registry HKCU\\AppEvents\\Schemes\\Apps\\.Default).
"""

import logging
import winsound
from pathlib import Path

log = logging.getLogger(__name__)

# Wert in der Config -> (Name im Fenster, Windows-Sound)
SOUNDS = {
    "ping": ("Ping (instant message)", "Notification.IM"),
    "standard": ("Windows notification", "Notification.Default"),
    "hinweis": ("Windows alert", "SystemAsterisk"),
}


def choices(cfg: dict) -> dict[str, str]:
    """Auswahl für „Einstellungen → Verhalten“. Eine eigene .wav aus der Config steht mit drin."""
    names = {"aus": "Off", **{key: name for key, (name, _) in SOUNDS.items()}}
    current = str((cfg.get("meldungen") or {}).get("ton") or "")
    if current and current.casefold() not in names:
        names[current] = f"Custom: {Path(current).name}"
    return names


def play(setting) -> None:
    """Spielt den Ton im Hintergrund (blockiert nicht)."""
    setting = str(setting or "").strip()
    if not setting or setting.casefold() == "aus":
        return
    try:
        if setting.casefold() in SOUNDS:
            winsound.PlaySound(SOUNDS[setting.casefold()][1], winsound.SND_ALIAS | winsound.SND_ASYNC)
        elif Path(setting).is_file():
            winsound.PlaySound(setting, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        else:
            log.warning("Sound not found: %s – playing the Windows default.", setting)
            winsound.MessageBeep()
    except RuntimeError as exc:
        log.warning("Could not play sound: %s", exc)
