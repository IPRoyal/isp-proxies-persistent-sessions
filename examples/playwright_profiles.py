"""A persistent Playwright browser profile per profile, each on its own static IP.

    python examples/playwright_profiles.py shop-a shop-b
    python examples/playwright_profiles.py shop-a --headed

Run it twice. Each profile's browser opens with the same user-data folder
(state/browser/<profile>/) and the same proxy as last time, so its cookies,
its localStorage and its exit IP carry over together.
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright  # noqa: E402

from browser_profile import open_profile  # noqa: E402
from health_check import IP_CHECK_URL, parse_ip  # noqa: E402
from profiles import DEFAULT_PROFILES_FILE, DEFAULT_STATE_DIR, ProfileMap  # noqa: E402
from proxy_config import load_dotenv_if_present, proxies_from_env, using_proxy_url  # noqa: E402

COOKIE_SITE = "https://httpbin.org"

COUNT_RUNS = """() => {
  const runs = Number(localStorage.getItem('runs') || 0) + 1;
  localStorage.setItem('runs', String(runs));
  return runs;
}"""


def visit(playwright, profile: str, proxy, *, state_dir: str, site: str, ip_url: str, headless: bool = True,
          **options) -> dict:
    """One run for one profile's browser: exit IP, a localStorage counter and a cookie."""
    with open_profile(playwright, profile, proxy, state_dir=state_dir, headless=headless, **options) as context:
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(ip_url)
        ip = parse_ip(page.inner_text("body"))
        page.goto(f"{site}/cookies")
        last_ip = page.evaluate("() => localStorage.getItem('last_ip')")
        runs = page.evaluate(COUNT_RUNS)
        page.evaluate("ip => localStorage.setItem('last_ip', ip)", ip)
        page.goto(f"{site}/cookies/set?browser_runs={runs}")
        cookies = {c["name"]: c["value"] for c in context.cookies(site)}
    return {
        "profile": profile,
        "proxy": proxy.key,
        "ip": ip,
        "runs": runs,
        "cookie_runs": cookies.get("browser_runs"),
        "last_ip": last_ip,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("profiles", nargs="*", help="profile names (default: every profile in profiles.json)")
    parser.add_argument("--headed", action="store_true", help="show the browser windows")
    parser.add_argument("--site", default=os.environ.get("COOKIE_SITE") or COOKIE_SITE)
    parser.add_argument("--ip-url", default=os.environ.get("IP_CHECK_URL") or IP_CHECK_URL)
    args = parser.parse_args(argv)

    load_dotenv_if_present()
    state_dir = os.environ.get("STATE_DIR") or DEFAULT_STATE_DIR
    profiles = ProfileMap(os.environ.get("PROFILES_FILE") or DEFAULT_PROFILES_FILE)
    proxies = proxies_from_env()
    names = args.profiles or profiles.names() or ["profile-1", "profile-2"]
    assigned = profiles.assign(names, proxies, per_proxy=None if using_proxy_url() else 1)
    profiles.save()

    print(f"{'profile':<12} {'proxy':<22} {'exit IP':<16} {'run':<4} {'cookie':<7} IP last run (localStorage)")
    with sync_playwright() as playwright:
        for name in sorted(assigned):
            row = visit(playwright, name, assigned[name], state_dir=state_dir, site=args.site,
                        ip_url=args.ip_url, headless=not args.headed)
            print(f"{row['profile']:<12} {row['proxy']:<22} {row['ip']:<16} {row['runs']:<4} "
                  f"{row['cookie_runs'] or '-':<7} {row['last_ip'] or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
