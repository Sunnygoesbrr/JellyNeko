"""One Jellyfin server address format for the form, API test and worker."""

import re
from urllib.parse import urlsplit, urlunsplit


def normalize_server_url(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("Enter a Jellyfin server address.")
    if "://" in raw and not re.match(r"^https?://", raw, re.IGNORECASE):
        raise ValueError("Only http:// and https:// server addresses are supported.")
    if "://" not in raw:
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:/", raw):
            raise ValueError("The server address has an incomplete protocol.")
        raw = "http://" + raw
    try:
        parsed = urlsplit(raw)
        host, port = parsed.hostname, parsed.port
    except ValueError as exc:
        raise ValueError("Check the server address and port.") from exc
    if (parsed.scheme.lower() not in ("http", "https") or not host or
            parsed.username or parsed.password or parsed.query or parsed.fragment or
            any(char.isspace() for char in raw) or "\\" in raw):
        raise ValueError("Enter a valid server address, for example 192.168.1.10:8096.")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path.rstrip("/"), "", ""))
