"""Bind each profile (an account, a browser profile) to one static proxy.

The mapping lives in a small JSON file, profiles.json by default:

    {
      "profiles": {
        "shop-a": {"proxy": "203.0.113.10:12323", "assigned": "2026-12-18T10:00:00+00:00"},
        "shop-b": {"proxy": "203.0.113.11:12323", "assigned": "2026-12-18T10:00:00+00:00"}
      }
    }

A proxy is named by ``host:port``, so the file holds no credentials. Assignment
is deterministic: profiles that already have a proxy keep it, and new profiles,
in name order, take the first free proxy in list order. A profile never moves to
another proxy on its own: if its proxy leaves the list, ``assign`` stops with
ProxyGoneError until you call ``reassign`` for that profile.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

from proxy_config import StaticProxy

DEFAULT_PROFILES_FILE = "profiles.json"
DEFAULT_STATE_DIR = "state"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ProfileError(ValueError):
    """Raised for an invalid profile name or an unassigned profile."""


class NoFreeProxyError(ProfileError):
    """Raised when every proxy already has its profiles."""


class ProxyGoneError(ProfileError):
    """Raised when a profile's proxy is no longer in the proxy list."""

    def __init__(self, profile: str, key: str) -> None:
        super().__init__(
            f"profile {profile!r} is bound to {key}, which is no longer in the proxy list. "
            f"Run `python assign.py --reassign {profile}` to move it to a new IP on purpose."
        )
        self.profile = profile
        self.key = key


def check_name(name: str) -> str:
    """Profile names become file names, so keep them to letters, digits, '.', '_' and '-'."""
    if not _NAME_RE.match(name):
        raise ProfileError(
            f"profile name {name!r}: use 1-64 letters, digits, '.', '_' or '-', starting with a letter or digit"
        )
    return name


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def write_json(path: str, data) -> None:
    """Write JSON through a temporary file, so a crash never leaves half a file."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True)
            out.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def read_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


class ProfileMap:
    """The profile → proxy mapping, stored in a JSON file."""

    def __init__(self, path: str = DEFAULT_PROFILES_FILE) -> None:
        self.path = path
        data = read_json(path, {"profiles": {}})
        self.profiles: Dict[str, dict] = dict(data.get("profiles", {}))

    def save(self) -> None:
        write_json(self.path, {"profiles": self.profiles})

    def names(self) -> List[str]:
        return sorted(self.profiles)

    def key_for(self, name: str) -> Optional[str]:
        entry = self.profiles.get(name)
        return entry["proxy"] if entry else None

    def profiles_on(self, key: str) -> List[str]:
        return sorted(name for name, entry in self.profiles.items() if entry["proxy"] == key)

    def _load(self, proxies: List[StaticProxy]) -> Dict[str, int]:
        counts = {proxy.key: 0 for proxy in proxies}
        for entry in self.profiles.values():
            if entry["proxy"] in counts:
                counts[entry["proxy"]] += 1
        return counts

    def _first_free(self, proxies: List[StaticProxy], per_proxy: Optional[int], exclude=()) -> StaticProxy:
        counts = self._load(proxies)
        for proxy in proxies:
            if proxy.key in exclude:
                continue
            if per_proxy is None or counts[proxy.key] < per_proxy:
                return proxy
        raise NoFreeProxyError(
            f"no free proxy: {len(proxies)} proxies, {per_proxy} profile(s) each, all taken. "
            "Add IPs to the list or release a profile."
        )

    def assign(
        self, names: Iterable[str], proxies: List[StaticProxy], *, per_proxy: Optional[int] = 1
    ) -> Dict[str, StaticProxy]:
        """Give each profile a proxy and return name → StaticProxy.

        Profiles that already have a proxy keep it. New ones, sorted by name,
        take the first proxy in list order that has fewer than ``per_proxy``
        profiles (None means no limit, e.g. one PROXY_URL for every profile).
        Call ``save()`` afterwards to keep the result.
        """
        names = sorted({check_name(name) for name in names})
        by_key = {proxy.key: proxy for proxy in proxies}
        result: Dict[str, StaticProxy] = {}
        for name in names:
            key = self.key_for(name)
            if key is None:
                continue
            if key not in by_key:
                raise ProxyGoneError(name, key)
            result[name] = by_key[key]
        for name in names:
            if name in result:
                continue
            proxy = self._first_free(proxies, per_proxy)
            self.profiles[name] = {"proxy": proxy.key, "assigned": _now()}
            result[name] = proxy
        return result

    def proxy_for(self, name: str, proxies: List[StaticProxy]) -> StaticProxy:
        """The profile's proxy from the list. Doesn't assign anything."""
        key = self.key_for(check_name(name))
        if key is None:
            raise ProfileError(f"profile {name!r} has no proxy yet: run `python assign.py {name}`")
        for proxy in proxies:
            if proxy.key == key:
                return proxy
        raise ProxyGoneError(name, key)

    def reassign(
        self,
        name: str,
        proxies: List[StaticProxy],
        *,
        to: Optional[str] = None,
        per_proxy: Optional[int] = 1,
    ) -> StaticProxy:
        """Move a profile to another proxy on purpose and keep the old one in its history.

        ``to`` picks the proxy by ``host:port``; without it the profile takes the
        first free proxy that isn't its current one. The profile's saved cookies
        and browser data were made on the old IP: the session and browser helpers
        refuse to load them on the new one unless you pass ``allow_new_proxy=True``.
        """
        check_name(name)
        old = self.key_for(name)
        if to is not None:
            matches = [proxy for proxy in proxies if proxy.key == to]
            if not matches:
                raise ProfileError(f"{to} is not in the proxy list")
            proxy = matches[0]
            if per_proxy is not None and len(
                [n for n in self.profiles_on(proxy.key) if n != name]
            ) >= per_proxy:
                raise NoFreeProxyError(f"{to} already has {per_proxy} profile(s)")
        else:
            proxy = self._first_free(proxies, per_proxy, exclude={old} if old else ())
        entry = {"proxy": proxy.key, "assigned": _now()}
        history = list(self.profiles.get(name, {}).get("history", []))
        if old:
            history.append(old)
        if history:
            entry["history"] = history
        self.profiles[name] = entry
        return proxy

    def release(self, name: str) -> None:
        """Remove a profile, freeing its proxy for another profile."""
        self.profiles.pop(check_name(name), None)
