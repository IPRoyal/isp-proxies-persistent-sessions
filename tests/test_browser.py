"""Persistent Playwright contexts through the mock proxies, in headless Chromium.

Needs Chromium for Playwright (``python -m playwright install chromium``). If it
can't start, the tests are skipped, unless REQUIRE_BROWSERS=1 is set, as it is
in CI, where a missing browser fails the run.
"""

import os

import pytest

from conftest import EXIT_IPS, IP_URL
from local_site import BASE_URL

REQUIRED = os.environ.get("REQUIRE_BROWSERS") == "1"

if not REQUIRED:
    pytest.importorskip("playwright")

from playwright.sync_api import Error, sync_playwright  # noqa: E402

from browser_profile import marker_path, open_profile, user_data_dir  # noqa: E402
from http_session import ProxyMismatchError  # noqa: E402
import playwright_profiles  # noqa: E402


@pytest.fixture(scope="module")
def playwright():
    with sync_playwright() as running:
        try:
            running.chromium.launch().close()
        except Error as exc:
            if REQUIRED:
                raise
            pytest.skip(f"Chromium not available: {str(exc).splitlines()[0]}")
        yield running


def test_two_launches_keep_storage_cookies_and_ip(playwright, site, mock_proxies, proxy_list, state_dir):
    runs = [
        playwright_profiles.visit(playwright, "shop-a", proxy_list[0], state_dir=state_dir, site=BASE_URL, ip_url=IP_URL)
        for _ in range(2)
    ]
    assert runs[0] == {
        "profile": "shop-a", "proxy": proxy_list[0].key, "ip": EXIT_IPS[0],
        "runs": 1, "cookie_runs": "1", "last_ip": None,
    }
    assert runs[1] == {
        "profile": "shop-a", "proxy": proxy_list[0].key, "ip": EXIT_IPS[0],
        "runs": 2, "cookie_runs": "2", "last_ip": EXIT_IPS[0],
    }
    # Chromium asked without credentials first, got the 407, then sent them.
    assert mock_proxies[0].challenges >= 1
    assert all(r["username"] == "user123" for r in mock_proxies[0].allowed_requests())
    assert os.path.isdir(user_data_dir(state_dir, "shop-a"))


def test_each_profile_stays_on_its_own_proxy(playwright, site, mock_proxies, proxy_list, state_dir):
    for _ in range(2):
        for name, proxy, ip in (("shop-a", proxy_list[0], EXIT_IPS[0]), ("shop-b", proxy_list[1], EXIT_IPS[1])):
            with open_profile(playwright, name, proxy, state_dir=state_dir) as context:
                page = context.new_page()
                if not context.cookies(BASE_URL):
                    page.goto(f"{BASE_URL}/login?user={name}")
                page.goto(f"{BASE_URL}/account")
                assert page.inner_text("body").strip() == f"user {name} from {ip}"
    logins = [v for v in site.visits if v["path"] == "/login"]
    assert sorted(v["ip"] for v in logins) == EXIT_IPS[:2]
    accounts = [v for v in site.visits if v["path"] == "/account"]
    assert len(accounts) == 4
    assert all(v["cookies"].get("sid") for v in accounts)
    assert mock_proxies[2].seen == []


def test_browser_data_refuses_another_proxy(playwright, site, proxy_list, state_dir):
    with open_profile(playwright, "shop-a", proxy_list[0], state_dir=state_dir) as context:
        context.new_page().goto(f"{BASE_URL}/login?user=shop-a")
    assert os.path.exists(marker_path(state_dir, "shop-a"))

    with pytest.raises(ProxyMismatchError):
        with open_profile(playwright, "shop-a", proxy_list[1], state_dir=state_dir):
            pass

    with open_profile(playwright, "shop-a", proxy_list[1], state_dir=state_dir, allow_new_proxy=True) as context:
        page = context.new_page()
        response = page.goto(f"{BASE_URL}/account")
        assert response.status == 403
        assert f"session started from {EXIT_IPS[0]}, now {EXIT_IPS[1]}" in page.inner_text("body")


def test_live_check_browser_part_against_the_mock_proxies(playwright, tmp_path, site, proxy_list):
    import subprocess
    import sys

    from conftest import ROOT
    from test_examples import env_for

    env = env_for(tmp_path, proxy_list)
    env.pop("IPROYAL_USERNAME", None)
    env.pop("IPROYAL_PASSWORD", None)
    result = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "live_check.py"), "--browser"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("browser run") == 6
    assert "FAILED" not in result.stdout
