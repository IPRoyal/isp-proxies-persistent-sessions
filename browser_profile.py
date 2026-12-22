"""A persistent Playwright browser profile per profile, on that profile's proxy.

launch_persistent_context keeps cookies, localStorage and the rest of the
browser profile in a user-data folder (state/browser/<profile>/). This module
launches it with the profile's own proxy and writes a small marker file
(state/browser/<profile>.json) with the proxy's host:port. A later launch with
a different proxy stops with ProxyMismatchError, so the profile's browser data
and its IP stay together.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from http_session import ProxyMismatchError
from profiles import DEFAULT_STATE_DIR, check_name, read_json, write_json
from proxy_config import StaticProxy


def user_data_dir(state_dir: str, profile: str) -> str:
    return os.path.join(state_dir, "browser", check_name(profile))


def marker_path(state_dir: str, profile: str) -> str:
    return os.path.join(state_dir, "browser", f"{check_name(profile)}.json")


def check_marker(state_dir: str, profile: str, proxy: StaticProxy, allow_new_proxy: bool = False) -> None:
    marker = read_json(marker_path(state_dir, profile), None)
    if marker and marker.get("proxy") != proxy.key and not allow_new_proxy:
        raise ProxyMismatchError(profile, marker.get("proxy"), proxy.key, "browser data")


@contextmanager
def open_profile(
    playwright,
    profile: str,
    proxy: StaticProxy,
    *,
    state_dir: str = DEFAULT_STATE_DIR,
    browser: str = "chromium",
    headless: bool = True,
    allow_new_proxy: bool = False,
    **options,
) -> Iterator:
    """Launch the profile's persistent browser context and close it at the end.

    ``playwright`` is the object from ``sync_playwright()``. Extra keyword
    arguments go to ``launch_persistent_context`` (viewport, locale, args...).
    Only one browser can use a user-data folder at a time, so open each
    profile once.
    """
    check_marker(state_dir, profile, proxy, allow_new_proxy)
    folder = user_data_dir(state_dir, profile)
    os.makedirs(folder, exist_ok=True)
    browser_type = getattr(playwright, browser)
    context = browser_type.launch_persistent_context(
        folder, headless=headless, proxy=proxy.for_playwright(), **options
    )
    write_json(
        marker_path(state_dir, profile),
        {
            "profile": profile,
            "proxy": proxy.key,
            "browser": browser,
            "opened": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        },
    )
    try:
        yield context
    finally:
        context.close()
