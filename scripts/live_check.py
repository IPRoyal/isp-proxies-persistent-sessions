"""Live check through IPRoyal ISP proxies.

Run it before publishing and after any change:

    python scripts/live_check.py              # requests and the health check
    python scripts/live_check.py --browser    # plus persistent Playwright profiles

Needs IPROYAL_ISP_PROXIES: the Formatted Proxy List of an ISP order, with
credentials (comma-separated, or a file path). The first three proxies are
used. If IPROYAL_USERNAME and IPROYAL_PASSWORD (residential) are set too, it
also runs one residential sticky session for comparison. PROXY_URL is ignored;
IP_CHECK_URL and COOKIE_SITE are read from the environment if set.

It makes about 30 small requests to ipv4.icanhazip.com and httpbin.org, keeps
its state in a temporary folder, and exits with 1 if any check fails.
"""

import argparse
import os
import sys
import tempfile

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))

import requests_profiles  # noqa: E402
from health_check import NEW, OK, fetch_exit_ip, run_health_check  # noqa: E402
from http_session import ProfileSession, ProxyAuthError  # noqa: E402
from profiles import ProfileMap  # noqa: E402
from proxy_config import load_dotenv_if_present, proxies_from_env  # noqa: E402

RESIDENTIAL = "geo.iproyal.com:12321"
IP_CHECK_URL = "https://ipv4.icanhazip.com"
COOKIE_SITE = "https://httpbin.org"


def residential_sticky_ip(username: str, password: str, session_id: str = "lvchk001") -> list:
    """Three requests on one residential sticky session (10 minutes), for comparison."""
    url = f"http://{username}:{password}_session-{session_id}_lifetime-10m@{RESIDENTIAL}"
    ips = []
    for _ in range(3):
        with requests.Session() as session:
            session.trust_env = False
            ips.append(session.get(IP_CHECK_URL, proxies={"http": url, "https": url}, timeout=30).text.strip())
    return ips


def main() -> int:
    parser = argparse.ArgumentParser(description="Live check through IPRoyal ISP proxies")
    parser.add_argument("--browser", action="store_true", help="also run persistent Playwright profiles")
    args = parser.parse_args()

    load_dotenv_if_present()
    global IP_CHECK_URL, COOKIE_SITE
    IP_CHECK_URL = os.environ.get("IP_CHECK_URL") or IP_CHECK_URL
    COOKIE_SITE = os.environ.get("COOKIE_SITE") or COOKIE_SITE
    env = {k: v for k, v in os.environ.items() if k != "PROXY_URL"}
    if not env.get("IPROYAL_ISP_PROXIES"):
        print("Set IPROYAL_ISP_PROXIES to your ISP order's Formatted Proxy List.", file=sys.stderr)
        return 2
    proxies = proxies_from_env(env)[:3]
    failures = []

    def check(name, ok, detail=""):
        print(f"{name}: {'ok' if ok else 'FAILED'} {detail}".rstrip())
        if not ok:
            failures.append(name)

    with tempfile.TemporaryDirectory() as folder:
        state_dir = os.path.join(folder, "state")
        mapping = ProfileMap(os.path.join(folder, "profiles.json"))
        names = [f"live-{n + 1}" for n in range(len(proxies))]
        assigned = mapping.assign(names, proxies)

        # 1. Each static proxy answers from one IP, on new connections.
        exit_ips = {}
        for proxy in proxies:
            try:
                ips = [fetch_exit_ip(proxy, IP_CHECK_URL) for _ in range(3)]
            except Exception as exc:  # report every check, then fail
                check(f"{proxy.key} exit IP", False, f"{exc.__class__.__name__}: {exc}")
                continue
            exit_ips[proxy.key] = ips[0]
            check(f"{proxy.key} same exit IP on 3 new connections", len(set(ips)) == 1, ", ".join(ips))
            # For information only: is the exit IP the proxy's own host address?
            print(f"  {proxy.key} exit IP equals the proxy host: {'yes' if ips[0] == proxy.host else 'no'}")
        if len(exit_ips) > 1:
            check("each proxy has its own exit IP", len(set(exit_ips.values())) == len(exit_ips))

        # 2. Cookies and IP carry over between two runs, per profile.
        for run in (1, 2):
            for name in names:
                row = requests_profiles.visit(
                    name, assigned[name], state_dir=state_dir, site=COOKIE_SITE, ip_url=IP_CHECK_URL
                )
                expected_ip = exit_ips.get(assigned[name].key)
                good = row["ip"] == expected_ip and row["runs"] == str(run)
                if run == 2:
                    good = good and row["last_ip"] == expected_ip
                check(f"run {run}, {name}: cookie counter and IP", good, f"{row['ip']} run={row['runs']}")

        # 3. The health check: new, then ok.
        first = run_health_check(proxies, state_dir, url=IP_CHECK_URL)
        second = run_health_check(proxies, state_dir, url=IP_CHECK_URL)
        check("health check, first run", all(r.status == NEW for r in first), str([r.status for r in first]))
        check("health check, second run", all(r.status == OK for r in second), str([r.status for r in second]))

        # 4. A wrong password raises ProxyAuthError.
        login = [p for p in proxies if p.auth == "login"]
        if login:
            wrong = login[0].with_credentials(login[0].username, login[0].password + "-wrong")
            try:
                with ProfileSession("wrong-pass", wrong, state_dir=state_dir) as session:
                    session.get(IP_CHECK_URL)
                check("wrong password raises ProxyAuthError", False, "no error")
            except ProxyAuthError:
                check("wrong password raises ProxyAuthError", True)

        # 5. Persistent browser profiles: same IP as requests, storage kept across launches.
        if args.browser:
            from playwright.sync_api import sync_playwright

            import playwright_profiles

            with sync_playwright() as playwright:
                for run in (1, 2):
                    for name in names:
                        row = playwright_profiles.visit(
                            playwright, name, assigned[name], state_dir=state_dir,
                            site=COOKIE_SITE, ip_url=IP_CHECK_URL,
                        )
                        good = row["ip"] == exit_ips.get(assigned[name].key) and row["runs"] == run
                        check(f"browser run {run}, {name}: localStorage and IP", good, f"{row['ip']} run={row['runs']}")

    # 6. For comparison: a residential sticky session (optional).
    username, password = os.environ.get("IPROYAL_USERNAME"), os.environ.get("IPROYAL_PASSWORD")
    if username and password:
        ips = residential_sticky_ip(username, password)
        check("residential sticky session keeps one IP over 3 requests", len(set(ips)) == 1, ", ".join(ips))
    else:
        print("residential comparison: skipped (IPROYAL_USERNAME and IPROYAL_PASSWORD not set)")

    if failures:
        print(f"\n{len(failures)} check(s) failed.")
        return 1
    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
