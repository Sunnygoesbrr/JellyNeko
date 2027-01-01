"""Find a Jellyfin server and sign in to it. Used by the guided setup (setup_wizard.py).

Every normal Jellyfin account can sign in here; administrator rights are not needed. JellyNeko then only sees
the playback and libraries of that account. Error messages never contain addresses with secrets in them.
"""

import ipaddress
import json
import logging
import re
import select
import socket
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from .server_url import normalize_server_url
from .updates import VERSION

log = logging.getLogger(__name__)
DISCOVERY_PORT = 7359
REPEAT = 0.5   # seconds until the network is asked again
TIMEOUT = (4, 8)   # seconds to connect, to answer
INFO_PATH = "/System/Info/Public"
_SHARED = ipaddress.ip_network("100.64.0.0/10")   # used by VPNs such as Tailscale


class ConnectError(Exception):
    """Something the user can read and act on."""


class CodeExpired(ConnectError):
    pass


@dataclass(frozen=True)
class Server:
    name: str
    url: str


@dataclass(frozen=True)
class SignIn:
    user: str
    token: str


def new_device_id() -> str:
    """One per sign-in: Jellyfin ends the older sign-in when the same device signs in again."""
    return f"jellyneko-{uuid.uuid4().hex[:12]}"


def auth_header(token: str = "", device_id: str = "jellyneko") -> dict:
    value = f'MediaBrowser Client="JellyNeko", Device="JellyNeko", DeviceId="{device_id}", Version="{VERSION}"'
    return {"Authorization": value + (f', Token="{token}"' if token else "")}


# ---------- Server ----------

def find_servers(wait: float = 3.0, port: int = DISCOVERY_PORT, target: str = "255.255.255.255") -> list[Server]:
    """Ask the home network for Jellyfin servers, as Jellyfin's own apps do. Returns only servers that answer.
    The first attempt can fail, for example while Windows is still checking a program that was just downloaded."""
    for attempt in (1, 2):
        found = _search(wait, port, target)
        if found:
            break
    log.info("Server search: %d found (attempt %d).", len(found), attempt)
    return found


def _ask_network(wait: float, port: int, target: str) -> dict[str, tuple[str, str]]:
    """{server ID: (announced address, sender)}. Broadcasts can get lost, so the question is repeated."""
    try:
        own = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        own = set()
    sockets, answers = [], {}
    for address in {*own, "0.0.0.0"}:   # every network adapter, otherwise Windows uses only one of them
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind((address, 0))
            sockets.append(sock)
        except OSError:
            sock.close()
    end, ask_again = time.monotonic() + wait, 0.0
    while sockets and (now := time.monotonic()) < end:
        if now >= ask_again:
            ask_again = now + REPEAT
            for sock in sockets:
                try:
                    sock.sendto(b"Who is JellyfinServer?", (target, port))
                except OSError:
                    continue   # this adapter has no network
        for sock in select.select(sockets, [], [], max(0.0, min(end, ask_again) - now))[0]:
            try:
                data, sender = sock.recvfrom(4096)
                answer = json.loads(data)
                server = str(answer["Id"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not answers:
                end = min(end, time.monotonic() + 2 * REPEAT)   # enough time for other servers to answer as well
            answers.setdefault(server, (str(answer.get("Address") or ""), sender[0]))
    for sock in sockets:
        sock.close()
    return answers


def _search(wait: float, port: int, target: str) -> list[Server]:
    answers = _ask_network(wait, port, target)
    found = {}
    for address, sender in answers.values():
        for url in (address, f"http://{sender}:8096"):   # the announced address can be wrong, for example in Docker
            try:
                server = _server_at(normalize_server_url(url))
            except (ConnectError, ValueError):
                continue
            found[server.url] = server
            break
    if not found:
        try:
            server = _server_at("http://127.0.0.1:8096")   # Jellyfin on this PC with discovery turned off
            found[server.url] = server
        except ConnectError:
            pass
    return sorted(found.values(), key=lambda s: s.name.casefold())


def _server_at(url: str) -> Server:
    try:
        resp = requests.get(url + INFO_PATH, headers=auth_header(), timeout=TIMEOUT)
        resp.raise_for_status()
        info = resp.json()
        name, _ = info.get("ServerName") or "Jellyfin", info["Id"]
    except requests.exceptions.SSLError as exc:
        raise ConnectError("The security certificate of this address is not valid.") from exc
    except requests.RequestException as exc:
        raise ConnectError("No Jellyfin server answered at this address. Check it in your browser.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ConnectError("There is a website at this address, but it is not a Jellyfin server.") from exc
    final = resp.url.split("?")[0]   # follows http -> https
    return Server(str(name), final[:-len(INFO_PATH)] if final.endswith(INFO_PATH) else url)


def check_server(text: str, at_home: bool) -> Server:
    """Server at an address as people type or copy it: with or without http, port or the rest of the browser link."""
    raw = re.split(r"/web(?=/|$|[?#])|[?#]", text.strip(), maxsplit=1)[0].rstrip("/")
    if "://" in raw or not raw:
        urls = [raw]
    else:
        urls = [f"http://{raw}", f"https://{raw}"] if at_home else [f"https://{raw}", f"http://{raw}"]
        if not re.search(r":\d+(/|$)", raw):
            urls.append(f"http://{raw}:8096")
    error = None
    for url in urls:
        try:
            return _server_at(normalize_server_url(url))
        except ValueError as exc:
            raise ConnectError(str(exc)) from exc
        except ConnectError as exc:
            error = error or exc
    raise error


def is_unprotected(url: str) -> bool:
    """True for http over the internet: a password could be read on the way."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme == "https":
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." in host and not host.endswith((".local", ".lan", ".home", ".internal", ".home.arpa", ".fritz.box"))
    return not (address.is_private or address.is_loopback or (address.version == 4 and address in _SHARED))


# ---------- Sign in ----------

def _call(method: str, url: str, path: str, device_id: str = "jellyneko", token: str = "", **kwargs) -> requests.Response:
    try:
        return requests.request(method, url + path, headers=auth_header(token, device_id), timeout=TIMEOUT,
                                allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        raise ConnectError("The server does not answer. Check your connection and try again.") from exc


def _sign_in(resp: requests.Response) -> SignIn:
    try:
        data = resp.json()
        return SignIn(str(data["User"]["Name"]), str(data["AccessToken"]))
    except (ValueError, KeyError, TypeError) as exc:
        raise ConnectError("The server sent an unexpected answer. Try again.") from exc


def quick_connect_start(url: str, device_id: str) -> tuple[str, str] | None:
    """(secret, code to show) or None if the server has Quick Connect turned off."""
    enabled = _call("GET", url, "/QuickConnect/Enabled")
    if enabled.status_code != 200 or enabled.text.strip().casefold() != "true":
        return None
    resp = _call("POST", url, "/QuickConnect/Initiate", device_id)
    if resp.status_code == 405:   # Jellyfin 10.8 and older
        resp = _call("GET", url, "/QuickConnect/Initiate", device_id)
    try:
        data = resp.json()
        return str(data["Secret"]), str(data["Code"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ConnectError("The server could not create a code. Try again.") from exc


def quick_connect_poll(url: str, device_id: str, secret: str) -> SignIn | None:
    """SignIn once the code was entered in Jellyfin, None while waiting."""
    resp = _call("GET", url, "/QuickConnect/Connect", device_id, params={"secret": secret})
    if resp.status_code in (400, 404):
        raise CodeExpired("This code has expired.")
    try:
        if not (resp.ok and resp.json().get("Authenticated")):
            return None
    except (ValueError, AttributeError):
        return None
    return _sign_in(_call("POST", url, "/Users/AuthenticateWithQuickConnect", device_id, json={"Secret": secret}))


def password_sign_in(url: str, device_id: str, name: str, password: str) -> SignIn:
    """The password is only sent to the server once. JellyNeko keeps the sign-in it gets back, not the password."""
    resp = _call("POST", url, "/Users/AuthenticateByName", device_id, json={"Username": name, "Pw": password})
    if resp.status_code in (400, 401, 403):
        raise ConnectError("Name or password is wrong, or this account may not sign in from here.")
    return _sign_in(resp)


def api_key_users(url: str, key: str) -> list[str]:
    """Accounts on the server. An API key belongs to no account, so the user has to choose one."""
    resp = _call("GET", url, "/Users", token=key)
    if resp.status_code in (401, 403):
        raise ConnectError("Jellyfin rejected this API key. Copy it again from Dashboard → API Keys.")
    try:
        names = [str(user["Name"]) for user in resp.json()]
    except (ValueError, KeyError, TypeError) as exc:
        raise ConnectError("The server sent an unexpected answer. Try again.") from exc
    return sorted(names, key=str.casefold)


def sign_out(url: str, token: str) -> None:
    """End a sign-in that is not going to be used."""
    try:
        _call("POST", url, "/Sessions/Logout", token=token)
    except ConnectError:
        pass
