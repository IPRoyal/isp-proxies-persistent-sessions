"""Read a list of static proxies, one IP each, from a file or the environment.

The defaults follow IPRoyal ISP (static residential) proxies: the dashboard's
Formatted Proxy List gives each IP its own line with host, port, username and
password, on port 12323 for HTTP/HTTPS and 12324 for SOCKS5 by default. See
https://docs.iproyal.com/proxies/isp/using-proxy-strings

Set PROXY_URL to use one proxy from any provider instead; it overrides the list.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Union
from urllib.parse import quote, unquote, urlsplit

DEFAULT_HTTP_PORT = 12323
DEFAULT_SOCKS5_PORT = 12324
DEFAULT_PROXY_FILE = "proxies.txt"

AUTH_MODES = ("auto", "login", "whitelist")

# Characters that stay readable in the URL's username and password.
_SAFE_CHARS = "-_.~,"

_ENTRY_HELP = (
    "use host:port:user:pass, user:pass:host:port, user:pass@host:port, "
    "a full proxy URL, or host:port for a whitelisted IP"
)


class ProxyConfigError(ValueError):
    """Raised when the proxy settings are missing or invalid."""


@dataclass(frozen=True)
class StaticProxy:
    """One static proxy: a fixed IP with its port and optional credentials."""

    host: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None
    scheme: str = "http"

    @property
    def key(self) -> str:
        """``host:port``: how profiles.json and the health check name this proxy.

        Credentials are left out, so changing them in the dashboard doesn't
        move a profile to another proxy.
        """
        return f"{self.host}:{self.port}"

    @property
    def auth(self) -> str:
        """``login`` when the proxy has a username and password, else ``whitelist``."""
        return "login" if self.username else "whitelist"

    @property
    def server(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    @property
    def url(self) -> str:
        """The full proxy URL, credentials included. Don't print it: use ``redacted``."""
        if not self.username:
            return self.server
        user = quote(self.username, safe=_SAFE_CHARS)
        secret = quote(self.password or "", safe=_SAFE_CHARS)
        return f"{self.scheme}://{user}:{secret}@{self.host}:{self.port}"

    @property
    def redacted(self) -> str:
        if not self.username:
            return self.server
        return f"{self.scheme}://{self.username}:***@{self.host}:{self.port}"

    def for_requests(self) -> Dict[str, str]:
        """The ``proxies`` mapping Requests expects."""
        return {"http": self.url, "https": self.url}

    def for_playwright(self) -> Dict[str, str]:
        """The ``proxy`` option for Playwright's launch and launch_persistent_context.

        Playwright takes a username and password for HTTP proxies only: with a
        SOCKS5 proxy and credentials, launch fails with "Browser does not support
        socks5 proxy authentication". So that case is refused here, before the
        launch. Use the HTTP port, or IP whitelisting, for the browser.
        """
        if self.scheme != "http" and self.username:
            raise ProxyConfigError(
                f"{self.key}: Playwright takes proxy credentials for HTTP proxies. "
                f"Use the HTTP port (IPRoyal default {DEFAULT_HTTP_PORT}) or IP whitelisting."
            )
        settings = {"server": self.server}
        if self.username:
            settings["username"] = self.username
            settings["password"] = self.password or ""
        return settings

    def without_credentials(self) -> "StaticProxy":
        return StaticProxy(self.host, self.port, None, None, self.scheme)

    def with_credentials(self, username: str, password: str) -> "StaticProxy":
        return StaticProxy(self.host, self.port, username, password, self.scheme)


def _port(value: str, entry: str) -> int:
    if not value.isdigit() or not 1 <= int(value) <= 65535:
        raise ProxyConfigError(f"proxy {entry!r} has no valid port")
    return int(value)


def _looks_like_host(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9.-]+", value)) and ("." in value or value == "localhost")


def parse_proxy_entry(entry: str, scheme: str = "http") -> StaticProxy:
    """Turn one line of a proxy list into a StaticProxy.

    Accepted forms (the dashboard lets you pick the format you copy):

    - ``http://user:pass@203.0.113.10:12323`` or ``socks5://...``
    - ``user:pass@203.0.113.10:12323``
    - ``203.0.113.10:12323:user:pass`` (host, port, username, password)
    - ``user:pass:203.0.113.10:12323`` (username, password, host, port)
    - ``203.0.113.10:12323`` (no credentials: for IP whitelisting)
    """
    entry = entry.strip()
    if not entry:
        raise ProxyConfigError("empty proxy entry")
    if scheme not in ("http", "socks5"):
        raise ProxyConfigError("scheme must be 'http' or 'socks5'")

    if "://" in entry:
        parts = urlsplit(entry)
        if parts.scheme not in ("http", "socks5"):
            raise ProxyConfigError(f"proxy {entry!r}: scheme must be http:// or socks5://")
        try:
            port = parts.port
        except ValueError:
            port = None
        if not parts.hostname or not port:
            raise ProxyConfigError(f"proxy {entry!r} needs a host and port")
        username = unquote(parts.username) if parts.username else None
        password = unquote(parts.password) if parts.password is not None else None
        return StaticProxy(parts.hostname, port, username, password, parts.scheme)

    credentials, _, address = entry.rpartition("@")
    if credentials and re.fullmatch(r"[A-Za-z0-9.-]+:\d+", address):
        host, _, port = address.partition(":")
        username, _, password = credentials.partition(":")
        if not _looks_like_host(host) or not username:
            raise ProxyConfigError(f"can't read proxy {entry!r}: {_ENTRY_HELP}")
        return StaticProxy(host, _port(port, entry), username, password, scheme)

    fields = entry.split(":")
    if len(fields) == 2:
        host, port = fields
        if not _looks_like_host(host):
            raise ProxyConfigError(f"can't read proxy {entry!r}: {_ENTRY_HELP}")
        return StaticProxy(host, _port(port, entry), None, None, scheme)
    if len(fields) >= 4:
        if _looks_like_host(fields[0]) and fields[1].isdigit():
            host, port, username = fields[0], fields[1], fields[2]
            password = ":".join(fields[3:])
        elif _looks_like_host(fields[-2]) and fields[-1].isdigit():
            username, host, port = fields[0], fields[-2], fields[-1]
            password = ":".join(fields[1:-2])
        else:
            raise ProxyConfigError(f"can't read proxy {entry!r}: {_ENTRY_HELP}")
        return StaticProxy(host, _port(port, entry), username, password, scheme)
    raise ProxyConfigError(f"can't read proxy {entry!r}: {_ENTRY_HELP}")


def parse_proxy_list(value: Union[str, Iterable[str]], scheme: str = "http") -> List[StaticProxy]:
    """Parse a proxy list: newline- or comma-separated text, or a list of entries.

    Blank lines and lines starting with # are skipped. Two entries for the same
    host and port are an error, because each line should be its own IP.
    """
    if isinstance(value, str):
        entries = []
        for line in value.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                entries.extend(part for part in re.split(r"[,\s]+", line) if part)
    else:
        entries = [item.strip() for item in value if item.strip()]
    proxies: List[StaticProxy] = []
    seen = set()
    for entry in entries:
        proxy = parse_proxy_entry(entry, scheme)
        if proxy.key in seen:
            raise ProxyConfigError(f"proxy {proxy.key} is listed twice")
        seen.add(proxy.key)
        proxies.append(proxy)
    return proxies


def apply_auth(
    proxies: List[StaticProxy],
    mode: str = "auto",
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> List[StaticProxy]:
    """Set how the proxies authenticate.

    - ``auto``: keep each entry as it is; entries without credentials take
      ``username`` and ``password`` if given, else rely on IP whitelisting.
    - ``login``: every proxy must end up with a username and password.
    - ``whitelist``: drop the credentials and rely on your whitelisted IP.
    """
    if mode not in AUTH_MODES:
        raise ProxyConfigError(f"auth mode must be one of {', '.join(AUTH_MODES)}")
    if (username is None) != (password is None):
        raise ProxyConfigError("set both the proxy username and password, or neither")
    if mode == "whitelist":
        return [proxy.without_credentials() for proxy in proxies]
    result = []
    for proxy in proxies:
        if not proxy.username and username:
            proxy = proxy.with_credentials(username, password)
        if mode == "login" and not proxy.username:
            raise ProxyConfigError(
                f"{proxy.key} has no username and password. Add them to the list, set "
                "IPROYAL_ISP_USERNAME and IPROYAL_ISP_PASSWORD, or use IPROYAL_ISP_AUTH=whitelist."
            )
        result.append(proxy)
    return result


def _get(env: Mapping[str, str], key: str) -> Optional[str]:
    value = env.get(key, "").strip()
    return value or None


def using_proxy_url(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return _get(env, "PROXY_URL") is not None


def proxies_from_env(env: Optional[Mapping[str, str]] = None) -> List[StaticProxy]:
    """Read the proxies from the environment (and .env, if loaded).

    PROXY_URL wins if it's set: one proxy that every profile shares. Otherwise
    IPROYAL_ISP_PROXIES is a comma-separated list or a path to a file with one
    proxy per line; it defaults to proxies.txt.
    """
    env = os.environ if env is None else env
    proxy_url = _get(env, "PROXY_URL")
    if proxy_url:
        return [parse_proxy_entry(proxy_url)]

    value = _get(env, "IPROYAL_ISP_PROXIES") or DEFAULT_PROXY_FILE
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as handle:
            value = handle.read()
    elif value == DEFAULT_PROXY_FILE:
        raise ProxyConfigError(
            "No proxies configured. Copy proxies.example.txt to proxies.txt and paste your "
            "Formatted Proxy List, or set IPROYAL_ISP_PROXIES or PROXY_URL in .env."
        )
    scheme = _get(env, "IPROYAL_ISP_SCHEME") or "http"
    proxies = parse_proxy_list(value, scheme=scheme)
    if not proxies:
        raise ProxyConfigError("the proxy list is empty")
    return apply_auth(
        proxies,
        _get(env, "IPROYAL_ISP_AUTH") or "auto",
        _get(env, "IPROYAL_ISP_USERNAME"),
        _get(env, "IPROYAL_ISP_PASSWORD"),
    )


def load_dotenv_if_present() -> None:
    """Load a .env file from the current directory if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()
