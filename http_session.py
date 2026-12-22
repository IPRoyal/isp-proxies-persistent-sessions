"""A requests.Session per profile: one static proxy, cookies saved to disk.

The cookie file records which proxy (host:port) the cookies were made on. When
a later run would load them through a different proxy, ProfileSession stops
with ProxyMismatchError, so a profile's cookies and its IP stay together.
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from http.cookiejar import Cookie
from typing import List

import requests

from profiles import DEFAULT_STATE_DIR, check_name, read_json, write_json
from proxy_config import StaticProxy

USER_AGENT = "isp-proxies-persistent-sessions (+https://github.com/IPRoyal/isp-proxies-persistent-sessions)"


class ProxyAuthError(RuntimeError):
    """The proxy answered 407: wrong username or password, or your IP isn't whitelisted."""


class ProxyMismatchError(RuntimeError):
    """Saved data was made on another proxy than the one the profile has now."""

    def __init__(self, profile: str, saved: str, current: str, what: str) -> None:
        super().__init__(
            f"profile {profile!r}: the saved {what} were made on {saved}, but the profile's "
            f"proxy is now {current}. Pass allow_new_proxy=True to use them on the new IP, "
            "or delete them to start the profile fresh."
        )
        self.profile = profile
        self.saved = saved
        self.current = current


def cookie_path(state_dir: str, profile: str) -> str:
    return os.path.join(state_dir, "cookies", f"{check_name(profile)}.json")


def _cookie_to_dict(cookie: Cookie) -> dict:
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "secure": cookie.secure,
        "expires": cookie.expires,
        "port": cookie.port,
        "discard": cookie.discard,
        "rest": dict(cookie._rest),  # HttpOnly, SameSite
        "version": cookie.version,
    }


def _cookie_from_dict(data: dict) -> Cookie:
    domain = data["domain"]
    return Cookie(
        version=data.get("version", 0),
        name=data["name"],
        value=data["value"],
        port=data.get("port"),
        port_specified=data.get("port") is not None,
        domain=domain,
        domain_specified=domain.startswith("."),
        domain_initial_dot=domain.startswith("."),
        path=data.get("path", "/"),
        path_specified=True,
        secure=data.get("secure", False),
        expires=data.get("expires"),
        discard=data.get("discard", False),
        comment=None,
        comment_url=None,
        rest=data.get("rest", {}),
    )


class ProfileSession:
    """requests.Session bound to one profile's proxy, with cookies kept on disk.

    Use it as a context manager so the cookies are saved at the end:

        with ProfileSession("shop-a", proxy) as session:
            session.get("https://example.com/")
    """

    def __init__(
        self,
        profile: str,
        proxy: StaticProxy,
        *,
        state_dir: str = DEFAULT_STATE_DIR,
        timeout: float = 30,
        allow_new_proxy: bool = False,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.profile = check_name(profile)
        self.proxy = proxy
        self.timeout = timeout
        self.path = cookie_path(state_dir, profile)
        self.session = requests.Session()
        # With trust_env on, HTTP(S)_PROXY and NO_PROXY from the environment
        # take priority over session.proxies. Off, the profile's proxy is used
        # for every request.
        self.session.trust_env = False
        self.session.proxies = proxy.for_requests()
        self.session.headers["User-Agent"] = user_agent
        self.loaded_cookies = self._load(allow_new_proxy)

    def _load(self, allow_new_proxy: bool) -> int:
        data = read_json(self.path, None)
        if not data:
            return 0
        saved = data.get("proxy")
        if saved and saved != self.proxy.key and not allow_new_proxy:
            raise ProxyMismatchError(self.profile, saved, self.proxy.key, "cookies")
        now = time.time()
        count = 0
        for item in data.get("cookies", []):
            cookie = _cookie_from_dict(item)
            if cookie.is_expired(now):
                continue
            self.session.cookies.set_cookie(cookie)
            count += 1
        return count

    def cookies(self) -> List[Cookie]:
        return list(self.session.cookies)

    def save(self) -> None:
        """Write the cookies, and the proxy they belong to, to state/cookies/<profile>.json.

        Cookies without an expiry date (session cookies) are kept too, so a
        login that relies on one carries over to the next run.
        """
        write_json(
            self.path,
            {
                "profile": self.profile,
                "proxy": self.proxy.key,
                "saved": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "cookies": [_cookie_to_dict(c) for c in self.session.cookies],
            },
        )

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        try:
            response = self.session.request(method, url, **kwargs)
        except requests.exceptions.ProxyError as exc:
            # For https:// URLs a 407 arrives as a failed CONNECT, not a response.
            if "407" in str(exc):
                raise ProxyAuthError(self._auth_message()) from exc
            raise
        if response.status_code == 407:
            raise ProxyAuthError(self._auth_message())
        return response

    def _auth_message(self) -> str:
        return (
            f"{self.proxy.key} answered 407 ({self.proxy.auth} auth): check the username and "
            "password, or that this machine's IP is on the proxy's whitelist"
        )

    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self.request("POST", url, **kwargs)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "ProfileSession":
        return self

    def __exit__(self, exc_type, *exc) -> None:
        try:
            if exc_type is None or not issubclass(exc_type, ProxyAuthError):
                self.save()
        finally:
            self.close()
