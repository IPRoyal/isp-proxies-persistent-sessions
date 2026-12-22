"""Check that each static proxy still answers, from the same exit IP as last run.

Each proxy's exit IP is stored in state/exit_ips.json, keyed by host:port. On
every run each proxy gets one request to an IP echo service
(https://ipv4.icanhazip.com by default), and the result is one of:

    new          first check: the IP is recorded
    ok           same exit IP as the last run
    changed      a different exit IP: flagged, the stored IP is kept
    auth_failed  the proxy answered 407: credentials or whitelist
    failed       no answer, an error status, or not an IP in the body

A changed IP is recorded only with --accept-changes, after you've checked it
(for example after a renewal with fresh IPs).

    python health_check.py                 # every proxy in the list
    python health_check.py --profiles      # only proxies that have profiles
    python health_check.py --accept-changes

Exits with 1 if any proxy changed or failed.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

import requests

from http_session import USER_AGENT
from profiles import DEFAULT_PROFILES_FILE, DEFAULT_STATE_DIR, ProfileMap, read_json, write_json
from proxy_config import ProxyConfigError, StaticProxy, load_dotenv_if_present, proxies_from_env

IP_CHECK_URL = "https://ipv4.icanhazip.com"

NEW, OK, CHANGED, AUTH_FAILED, FAILED = "new", "ok", "changed", "auth_failed", "failed"
FLAGGED = (CHANGED, AUTH_FAILED, FAILED)


class CheckError(RuntimeError):
    pass


@dataclass
class Result:
    proxy: str
    status: str
    ip: Optional[str] = None
    previous: Optional[str] = None
    detail: str = ""


def store_path(state_dir: str) -> str:
    return os.path.join(state_dir, "exit_ips.json")


def parse_ip(body: str) -> str:
    """Read an IP echo service's answer: the address, maybe with a newline."""
    text = body.strip()
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        raise CheckError(f"the IP check didn't return an IP address: {text[:60]!r}") from None


def fetch_exit_ip(proxy: StaticProxy, url: str = IP_CHECK_URL, timeout: float = 20) -> str:
    """One request through the proxy, on a new connection, and the exit IP it reports."""
    with requests.Session() as session:
        session.trust_env = False
        try:
            response = session.get(
                url, proxies=proxy.for_requests(), timeout=timeout, headers={"User-Agent": USER_AGENT}
            )
        except requests.exceptions.ProxyError as exc:
            if "407" in str(exc):
                raise PermissionError("proxy answered 407") from exc
            raise CheckError(f"proxy error: {exc.__class__.__name__}") from exc
        except requests.RequestException as exc:
            raise CheckError(f"{exc.__class__.__name__}: {str(exc)[:120]}") from exc
    if response.status_code == 407:
        raise PermissionError("proxy answered 407")
    if response.status_code != 200:
        raise CheckError(f"HTTP {response.status_code}")
    return parse_ip(response.text)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def run_health_check(
    proxies: List[StaticProxy],
    state_dir: str = DEFAULT_STATE_DIR,
    *,
    url: str = IP_CHECK_URL,
    accept_changes: bool = False,
    fetch: Callable[[StaticProxy, str], str] = fetch_exit_ip,
) -> List[Result]:
    """Check each proxy, compare with the stored exit IP, and update the store."""
    path = store_path(state_dir)
    store: Dict[str, dict] = read_json(path, {})
    results = []
    for proxy in proxies:
        record = store.get(proxy.key)
        previous = record["ip"] if record else None
        try:
            ip = fetch(proxy, url)
        except PermissionError:
            results.append(Result(proxy.key, AUTH_FAILED, None, previous, f"407 ({proxy.auth} auth)"))
            continue
        except CheckError as exc:
            results.append(Result(proxy.key, FAILED, None, previous, str(exc)))
            continue
        now = _now()
        if previous is None:
            store[proxy.key] = {"ip": ip, "first_seen": now, "last_seen": now}
            results.append(Result(proxy.key, NEW, ip))
        elif ip == previous:
            record["last_seen"] = now
            results.append(Result(proxy.key, OK, ip, previous))
        elif accept_changes:
            history = record.get("history", []) + [previous]
            store[proxy.key] = {"ip": ip, "first_seen": now, "last_seen": now, "history": history}
            results.append(Result(proxy.key, CHANGED, ip, previous, "accepted: new IP recorded"))
        else:
            results.append(Result(proxy.key, CHANGED, ip, previous, "not recorded; check it, then --accept-changes"))
    write_json(path, store)
    return results


def format_table(results: List[Result], profiles: Optional[ProfileMap] = None) -> str:
    rows = [("proxy", "profiles", "status", "exit IP", "last run", "detail")]
    for result in results:
        names = ",".join(profiles.profiles_on(result.proxy)) if profiles else ""
        rows.append(
            (result.proxy, names or "-", result.status, result.ip or "-", result.previous or "-", result.detail)
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check each static proxy's exit IP against the last run")
    parser.add_argument("--profiles", action="store_true", help="only check proxies that have a profile")
    parser.add_argument("--accept-changes", action="store_true", help="record changed IPs as the new baseline")
    parser.add_argument("--url", default=os.environ.get("IP_CHECK_URL") or IP_CHECK_URL, help="IP echo URL")
    args = parser.parse_args(argv)

    load_dotenv_if_present()
    state_dir = os.environ.get("STATE_DIR") or DEFAULT_STATE_DIR
    profiles = ProfileMap(os.environ.get("PROFILES_FILE") or DEFAULT_PROFILES_FILE)
    try:
        proxies = proxies_from_env()
    except ProxyConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    bound = {profiles.key_for(name) for name in profiles.names()}
    if args.profiles:
        proxies = [proxy for proxy in proxies if proxy.key in bound]

    results = run_health_check(proxies, state_dir, url=args.url, accept_changes=args.accept_changes)
    listed = {proxy.key for proxy in proxies}
    for key in sorted(bound - listed):
        results.append(Result(key, FAILED, detail="has a profile but is no longer in the proxy list"))
    print(format_table(results, profiles))
    flagged = [r for r in results if r.status in FLAGGED and not (r.status == CHANGED and args.accept_changes)]
    if flagged:
        print(f"\n{len(flagged)} of {len(results)} proxies need a look.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
