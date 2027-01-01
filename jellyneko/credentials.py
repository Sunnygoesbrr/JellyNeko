"""Zugangsdaten (Server, API-Keys, IDs) – verschlüsselt in credentials.dat statt im Klartext in der config.toml.

Verschlüsselt wird mit Windows DPAPI: nur DEIN Windows-Benutzer auf DIESEM PC kann die Datei lesen,
ganz ohne extra Passwort. Kopiert man sie auf einen anderen PC, ist sie dort unbrauchbar.

Neues Feld (z. B. für eine weitere API)? Einfach unten in FIELDS eine Zeile ergänzen –
„Einstellungen → API / Credentials“ im Fenster und das Übernehmen aus der config.toml passen sich automatisch an.
"""

import ctypes
import json
import logging
import re
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from . import config_names

log = logging.getLogger(__name__)

DISCORD_APPLICATION_ID = "1574899959445069964"   # JellyNeko's own Discord application (public, not a secret)
PLACEHOLDER_MARK = "HIER_"   # Beispielwerte aus config.example.toml zählen nicht als echte Daten


@dataclass(frozen=True)
class Field:
    group: str              # Überschrift im Tab
    section: str            # Abschnitt in der Config, z. B. "jellyfin"
    key: str                # Schlüssel darin, z. B. "api_key"
    label: str
    secret: bool = False    # im Fenster verdeckt (•••) anzeigen
    hint: str = ""
    required: bool = True

    @property
    def id(self) -> str:
        return f"{self.section}.{self.key}"


# Wofür ist der Dienst da? Steht im Fenster über den Feldern der Gruppe.
GROUP_INFO = {
    "Jellyfin": "Your media server tells JellyNeko what you are watching.",
    "Discord": "Works right away. Only needed if you want to use your own Discord application.",
    # Welche Quelle zuerst gefragt wird, steht rechts in der Zeile (umstellen: Einstellungen → Verhalten)
    "MyAnimeList": "Anime artwork, rating, episode count and links. Requires a client ID.",
    "AniList": "Anime artwork, rating, episode count and links. No key required.",
}

FIELDS = [
    Field("Jellyfin", "jellyfin", "url", "Server address", hint="For example, 192.168.1.10:8096 or https://example.com"),
    Field("Jellyfin", "jellyfin", "api_key", "API key", secret=True,
          hint="Filled in when you sign in during setup. Administrators can also create a key in Jellyfin under "
               "Dashboard → API Keys and copy it here."),
    Field("Jellyfin", "jellyfin", "benutzer", "Username", hint="The name you use to sign in to Jellyfin"),
    Field("Discord", "discord", "application_id", "Application ID", secret=True, required=False,
          hint="Optional. Leave empty to use JellyNeko's own. For yours, open discord.com/developers/applications and select New Application. Name it, for example, "
               "Jellyfin: Discord shows this name. Then copy its Application ID here."),
    Field("MyAnimeList", "mal", "client_id", "Client ID", secret=True, required=False,
          hint="Optional. Open myanimelist.net/apiconfig, select Create ID and copy the Client ID here. "
               "Without it, JellyNeko uses AniList."),
]


class CredentialStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._values: dict[str, str] = {}
        self._mtime: float | None = None

    # ---------- Lesen / Schreiben ----------

    def mtime(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except FileNotFoundError:
            return None

    def load(self) -> dict[str, str]:
        mtime = self.mtime()
        if mtime != self._mtime:
            self._mtime = mtime
            self._values = {}
            if mtime is not None:
                try:
                    self._values = json.loads(_unprotect(self.path.read_bytes()).decode("utf-8"))
                except (OSError, ValueError) as exc:
                    log.error("Could not read credentials.dat (%s) – re-enter them under Settings → Connections.", exc)
        return dict(self._values)

    def save(self, values: dict[str, str]) -> None:
        clean = {k: v.strip() for k, v in values.items() if v and v.strip()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(_protect(json.dumps(clean, ensure_ascii=False).encode("utf-8")))
        tmp.replace(self.path)
        log.info("Credentials saved (encrypted).")

    # ---------- Zusammenspiel mit der Config ----------

    def apply(self, data: dict) -> None:
        """Gespeicherte Zugangsdaten über die Config legen (sie haben Vorrang)."""
        stored = self.load()
        for f in FIELDS:
            if stored.get(f.id):
                data.setdefault(f.section, {})[f.key] = stored[f.id]
        discord = data.setdefault("discord", {})
        if not str(discord.get("application_id") or "").strip() or PLACEHOLDER_MARK in str(discord["application_id"]):
            discord["application_id"] = DISCORD_APPLICATION_ID

    def absorb(self, user_config: dict, config_path: Path) -> None:
        """Steht in der config.toml ein echter Wert, wandert er hierher und wird dort geleert."""
        found = {}
        for f in FIELDS:
            value = str((user_config.get(f.section) or {}).get(f.key) or "").strip()
            if value and PLACEHOLDER_MARK not in value:
                found[f.id] = value
        if not found:
            return
        self.save({**self.load(), **found})
        keys = {tuple(k.split(".", 1)) for k in found}   # names in the code, and as they stand in the file
        _blank_in_toml(config_path, keys | {config_names.to_file(section, key, "")[:2] for section, key in keys})
        log.info("Imported credentials from config.toml and removed them there: %s", ", ".join(found))


def _blank_in_toml(path: Path, keys: set[tuple[str, str]]) -> None:
    """Setzt die Werte in der config.toml auf "" (Kommentare und Rest bleiben, wie sie sind)."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    section = None
    for i, line in enumerate(lines):
        head = re.match(r"\s*\[\[?([^\[\]]+)\]", line)   # [abschnitt] und [[liste]]
        if head:
            section = head.group(1).strip()
            continue
        entry = re.match(r"(\s*)(\w+)(\s*=\s*)", line)
        if entry and (section, entry.group(2)) in keys:
            lines[i] = f'{entry.group(1)}{entry.group(2)}{entry.group(3)}""   # stored encrypted, see Settings → Connections\n'
    path.write_text("".join(lines), encoding="utf-8")


# ---------- Windows DPAPI ----------

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_ENTROPY = b"JellyNeko (=^.^=)"   # zusätzliches "Salz", damit andere Programme die Datei nicht so einfach entschlüsseln
_MAGIC = b"JNK1"


def _blob(data: bytes) -> tuple[_Blob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _call(func, data: bytes) -> bytes:
    blob_in, _keep1 = _blob(data)
    entropy, _keep2 = _blob(_ENTROPY)
    blob_out = _Blob()
    # 0x1 = CRYPTPROTECT_UI_FORBIDDEN (niemals ein Windows-Fenster aufpoppen lassen)
    if not func(ctypes.byref(blob_in), None, ctypes.byref(entropy), None, None, 0x1, ctypes.byref(blob_out)):
        raise OSError(f"Windows encryption failed (error {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _protect(data: bytes) -> bytes:
    return _MAGIC + _call(_crypt32.CryptProtectData, data)


def _unprotect(data: bytes) -> bytes:
    if not data.startswith(_MAGIC):
        raise ValueError("unknown format")
    return _call(_crypt32.CryptUnprotectData, data[len(_MAGIC):])
