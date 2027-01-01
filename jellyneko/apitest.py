"""„Testen“-Button unter Einstellungen → API / Credentials: prüft jeden Dienst mit den EINGETIPPTEN Werten.

Jeder Test bekommt alle Werte (Schlüssel wie in credentials.FIELDS, z. B. "jellyfin.url")
und gibt (Status, Text) zurück. Status: True = klappt, False = Fehler, None = nicht eingerichtet.
Neuer Dienst? Funktion schreiben und unten in TESTS eintragen (Name = Gruppe im Fenster).
"""

import time

import requests

from .anime import ANILIST_API, MAL_API
from .credentials import DISCORD_APPLICATION_ID
from .server_url import normalize_server_url
from .updates import VERSION

TIMEOUT = 8


def test_jellyfin(v: dict) -> tuple[bool | None, str]:
    raw_url, key, user = v.get("jellyfin.url", ""), v.get("jellyfin.api_key", ""), v.get("jellyfin.benutzer", "")
    if not (raw_url and key and user):
        return False, "Run setup, or enter server address, API key and username"
    try:
        url = normalize_server_url(raw_url)
    except ValueError as exc:
        return False, str(exc)
    headers = {"Authorization": f'MediaBrowser Client="JellyNeko", Device="JellyNeko", DeviceId="jellyneko-test", Version="{VERSION}", Token="{key}"'}
    try:
        resp = requests.get(f"{url}/System/Info", headers=headers, timeout=TIMEOUT)
        if resp.status_code == 403:   # not allowed for this account; the public part is enough
            resp = requests.get(f"{url}/System/Info/Public", headers=headers, timeout=TIMEOUT)
        if resp.status_code == 401:
            return False, "Jellyfin rejected the sign-in or API key. Run setup again."
        resp.raise_for_status()
        info = resp.json()
        me = requests.get(f"{url}/Users/Me", headers=headers, timeout=TIMEOUT)   # fails for API keys, they have no account
        users = [me.json()] if me.ok else requests.get(f"{url}/Users", headers=headers, timeout=TIMEOUT).json()
    except requests.ConnectionError:
        return False, "Cannot reach server. Check the address and server."
    except requests.Timeout:
        return False, "Server timed out"
    except (requests.RequestException, ValueError) as exc:
        return False, f"Error: {exc}"
    server = f"{info.get('ServerName', '?')} (Jellyfin {info.get('Version', '?')})"
    if not any(u.get("Name", "").casefold() == user.casefold() for u in users):
        return False, f"Reached {server}, but username '{user}' was not found"
    return True, f"Reached {server}; username '{user}' found"


def test_discord(v: dict) -> tuple[bool | None, str]:
    app_id = v.get("discord.application_id", "") or DISCORD_APPLICATION_ID
    if not app_id.isdigit():
        return False, "Enter a numeric application ID"
    try:
        resp = requests.get(f"https://discord.com/api/v10/applications/{app_id}/rpc", timeout=TIMEOUT)
    except requests.RequestException as exc:
        return False, f"Discord unavailable: {exc}"
    if resp.status_code == 404:
        return False, "No Discord application has this ID"
    if not resp.ok:
        return False, f"Discord returned error {resp.status_code}"
    return True, f"Application '{resp.json().get('name', '?')}' found"


def test_anilist(v: dict) -> tuple[bool | None, str]:
    start = time.time()
    try:
        resp = requests.post(ANILIST_API, json={"query": "{ Media(id: 1) { id } }"}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        return False, f"Unavailable: {exc}"
    if resp.status_code == 429:
        return False, "Rate limited. Try again in a minute."
    if not resp.ok:
        return False, f"Returned error {resp.status_code}"
    return True, f"Available ({(time.time() - start) * 1000:.0f} ms); no key needed"


def test_mal(v: dict) -> tuple[bool | None, str]:
    client_id = v.get("mal.client_id", "")
    if not client_id:
        return None, "No client ID; AniList will be used"
    try:
        resp = requests.get(f"{MAL_API}/anime", params={"q": "Frieren", "limit": 1},
                            headers={"X-MAL-CLIENT-ID": client_id}, timeout=TIMEOUT)
    except requests.RequestException as exc:
        return False, f"Unavailable: {exc}"
    if resp.status_code in (400, 401, 403):
        return False, "Client ID was rejected. Check that you copied the ID, not the secret."
    if not resp.ok:
        return False, f"Returned error {resp.status_code}"
    return True, "Client ID works"


TESTS = {
    "Jellyfin": test_jellyfin,
    "Discord": test_discord,
    "AniList": test_anilist,
    "MyAnimeList": test_mal,
}


def run_all(values: dict) -> dict[str, tuple[bool | None, str]]:
    """Alle Tests nacheinander. Läuft im Hintergrund-Thread, damit das Fenster nicht hängt."""
    results = {}
    for name, test in TESTS.items():
        try:
            results[name] = test(values)
        except Exception as exc:   # ein kaputter Test soll die anderen nicht stoppen
            results[name] = (False, f"Test failed: {exc}")
    return results
