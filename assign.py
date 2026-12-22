"""Give profiles their static proxies and show the mapping.

    python assign.py shop-a shop-b shop-c   # assign (existing profiles keep theirs)
    python assign.py                        # show the mapping
    python assign.py --reassign shop-b      # move shop-b to the next free IP, on purpose
    python assign.py --reassign shop-b --to 203.0.113.12:12323
    python assign.py --release shop-c       # free shop-c's proxy

The mapping is saved to profiles.json (PROFILES_FILE in .env). With PROXY_URL
set, every profile shares that one proxy.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from profiles import DEFAULT_PROFILES_FILE, ProfileError, ProfileMap
from proxy_config import ProxyConfigError, load_dotenv_if_present, proxies_from_env, using_proxy_url


def show(profiles: ProfileMap, proxies) -> str:
    by_key = {proxy.key: proxy for proxy in proxies}
    rows = [("profile", "proxy", "auth", "assigned")]
    for name in profiles.names():
        key = profiles.key_for(name)
        proxy = by_key.get(key)
        auth = proxy.auth if proxy else "NOT IN LIST"
        rows.append((name, key, auth, profiles.profiles[name].get("assigned", "")))
    if len(rows) == 1:
        return "No profiles yet: python assign.py <name> [<name> ...]"
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]
    free = [key for key in by_key if not profiles.profiles_on(key)]
    lines.append(f"\n{len(by_key)} proxies in the list, {len(free)} without a profile.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Bind profiles to static proxies")
    parser.add_argument("names", nargs="*", help="profiles to assign")
    parser.add_argument("--reassign", metavar="PROFILE", help="move a profile to another proxy")
    parser.add_argument("--to", metavar="HOST:PORT", help="with --reassign: the proxy to move to")
    parser.add_argument("--release", metavar="PROFILE", help="remove a profile from the mapping")
    args = parser.parse_args(argv)

    load_dotenv_if_present()
    profiles = ProfileMap(os.environ.get("PROFILES_FILE") or DEFAULT_PROFILES_FILE)
    try:
        proxies = proxies_from_env()
    except ProxyConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    shared = using_proxy_url()
    per_proxy = None if shared else 1
    if shared:
        print("PROXY_URL is set: every profile goes through that one proxy.\n")

    try:
        if args.release:
            profiles.release(args.release)
        if args.reassign:
            proxy = profiles.reassign(args.reassign, proxies, to=args.to, per_proxy=per_proxy)
            print(f"{args.reassign} -> {proxy.key}. Its saved cookies and browser data belong to the old IP.\n")
        if args.names:
            profiles.assign(args.names, proxies, per_proxy=per_proxy)
    except ProfileError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.release or args.reassign or args.names:
        profiles.save()
    print(show(profiles, proxies))
    return 0


if __name__ == "__main__":
    sys.exit(main())
