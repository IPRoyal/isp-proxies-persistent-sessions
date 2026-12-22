"""One requests.Session per profile, each on its own static IP, cookies kept between runs.

    python examples/requests_profiles.py shop-a shop-b

Run it twice. On the second run each profile goes out from the same IP as on
the first, and the cookie site sees the cookies from the first run: a run
counter and the IP that run used.

The cookie site is httpbin.org: /cookies/set?name=value sets cookies and
redirects to /cookies, which echoes them back. Change it with --site.
"""

from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from health_check import IP_CHECK_URL, parse_ip  # noqa: E402
from http_session import ProfileSession  # noqa: E402
from profiles import DEFAULT_PROFILES_FILE, DEFAULT_STATE_DIR, ProfileMap  # noqa: E402
from proxy_config import load_dotenv_if_present, proxies_from_env, using_proxy_url  # noqa: E402

COOKIE_SITE = "https://httpbin.org"


def visit(profile: str, proxy, *, state_dir: str, site: str, ip_url: str) -> dict:
    """One run for one profile: check the exit IP, update the cookies, save them."""
    with ProfileSession(profile, proxy, state_dir=state_dir) as session:
        ip = parse_ip(session.get(ip_url).text)
        jar = session.session.cookies
        runs = int(jar.get("runs") or 0) + 1
        last_ip = jar.get("last_ip")
        response = session.get(f"{site}/cookies/set", params={"runs": runs, "last_ip": ip})
        response.raise_for_status()
        seen = response.json()["cookies"]
    return {"profile": profile, "proxy": proxy.key, "ip": ip, "runs": seen.get("runs"), "last_ip": last_ip}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("profiles", nargs="*", help="profile names (default: every profile in profiles.json)")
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

    print(f"{'profile':<12} {'proxy':<22} {'exit IP':<16} {'run':<4} IP last run (from its cookie)")
    for name in sorted(assigned):
        row = visit(name, assigned[name], state_dir=state_dir, site=args.site, ip_url=args.ip_url)
        print(f"{row['profile']:<12} {row['proxy']:<22} {row['ip']:<16} {row['runs']:<4} {row['last_ip'] or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
