import json
import time

import pytest

from conftest import EXIT_IPS, IP_URL, PASSWORD, USERNAME
from http_session import USER_AGENT, ProfileSession, ProxyAuthError, ProxyMismatchError, cookie_path
from local_site import BASE_URL
from mock_proxy import MockProxy
from profiles import ProfileMap
from proxy_config import parse_proxy_entry, parse_proxy_list

PROFILES = ["shop-a", "shop-b", "shop-c"]


def run(profiles_file, proxies, state_dir, step):
    """One "run" of a script: load the mapping and cookies from disk, do ``step`` per profile."""
    mapping = ProfileMap(profiles_file)
    assigned = mapping.assign(PROFILES, proxies)
    mapping.save()
    results = {}
    for name in PROFILES:
        with ProfileSession(name, assigned[name], state_dir=state_dir) as session:
            results[name] = step(name, session)
    return results


def test_cookies_and_ip_carry_over_between_runs(tmp_path, site, mock_proxies, proxy_list, state_dir):
    profiles_file = str(tmp_path / "profiles.json")

    def first(name, session):
        session.get(f"{BASE_URL}/login", params={"user": name}).raise_for_status()
        return session.get(IP_URL).text.strip()

    def second(name, session):
        assert session.loaded_cookies == 1
        response = session.get(f"{BASE_URL}/account")
        return response.status_code, response.text.strip(), session.get(IP_URL).text.strip()

    ips = run(profiles_file, proxy_list, state_dir, first)
    assert ips == dict(zip(PROFILES, EXIT_IPS))

    later = run(profiles_file, proxy_list, state_dir, second)
    for name, ip in zip(PROFILES, EXIT_IPS):
        assert later[name] == (200, f"user {name} from {ip}", ip)

    # Each mock proxy only ever carried its own profile's requests.
    for proxy, name in zip(mock_proxies, PROFILES):
        sids = {v["cookies"].get("sid") for v in site.visits if v["ip"] == proxy.exit_ip and v["path"] == "/account"}
        assert len(sids) == 1
        assert all(r["username"] == USERNAME for r in proxy.allowed_requests())
        assert len(proxy.allowed_requests()) == 4


def test_cookie_file_records_the_proxy(site, proxy_list, state_dir):
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        session.get(f"{BASE_URL}/cookies/set", params={"runs": "1"})
    with open(cookie_path(state_dir, "shop-a"), encoding="utf-8") as handle:
        saved = json.load(handle)
    assert saved["proxy"] == proxy_list[0].key
    assert [c["name"] for c in saved["cookies"]] == ["runs"]
    assert PASSWORD not in json.dumps(saved)


def test_cookies_refuse_another_proxy(site, proxy_list, state_dir):
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        session.get(f"{BASE_URL}/login", params={"user": "shop-a"})
    with pytest.raises(ProxyMismatchError) as error:
        ProfileSession("shop-a", proxy_list[1], state_dir=state_dir)
    assert error.value.saved == proxy_list[0].key

    # Forced onto the new IP, the site sees the session come from another address.
    with ProfileSession("shop-a", proxy_list[1], state_dir=state_dir, allow_new_proxy=True) as session:
        response = session.get(f"{BASE_URL}/account")
    assert response.status_code == 403
    assert f"session started from {EXIT_IPS[0]}, now {EXIT_IPS[1]}" in response.text


def test_environment_proxy_does_not_take_over(site, proxy_list, mock_proxies, state_dir, monkeypatch):
    other = mock_proxies[2]
    monkeypatch.setenv("HTTP_PROXY", f"http://{USERNAME}:{PASSWORD}@127.0.0.1:{other.port}")
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        assert session.get(IP_URL).text.strip() == EXIT_IPS[0]
    assert other.seen == []


def test_session_cookies_are_kept_and_expired_ones_dropped(site, proxy_list, state_dir):
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        session.get(f"{BASE_URL}/cookies/set", params={"keep": "1"})
        session.session.cookies.set("old", "x", domain="site.test", path="/", expires=int(time.time()) - 60)
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        assert session.loaded_cookies == 1
        assert session.get(f"{BASE_URL}/cookies").json() == {"cookies": {"keep": "1"}}


def test_user_agent_names_the_tool(site, proxy_list, state_dir, mock_proxies):
    with ProfileSession("shop-a", proxy_list[0], state_dir=state_dir) as session:
        session.get(f"{BASE_URL}/")
        assert session.session.headers["User-Agent"] == USER_AGENT
    assert USER_AGENT.startswith("isp-proxies-persistent-sessions (+https://github.com/IPRoyal/")


def test_wrong_password_raises_and_saves_nothing(site, mock_proxies, state_dir):
    wrong = parse_proxy_entry(f"127.0.0.1:{mock_proxies[0].port}:{USERNAME}:wrong")
    with pytest.raises(ProxyAuthError, match="407"):
        with ProfileSession("shop-a", wrong, state_dir=state_dir) as session:
            session.get(IP_URL)
    import os

    assert not os.path.exists(cookie_path(state_dir, "shop-a"))


def test_ip_whitelisting_needs_no_credentials(site, state_dir):
    with MockProxy("198.51.100.21", site.route, whitelist=["127.0.0.1"]) as allowed:
        proxy = parse_proxy_list(allowed.entry())[0]
        assert proxy.auth == "whitelist"
        with ProfileSession("shop-w", proxy, state_dir=state_dir) as session:
            assert session.get(IP_URL).text.strip() == "198.51.100.21"
        assert allowed.allowed_requests()[0]["username"] is None


def test_ip_not_on_the_whitelist_gets_407(site, state_dir):
    with MockProxy("198.51.100.22", site.route, whitelist=["192.0.2.50"]) as elsewhere:
        proxy = parse_proxy_list(elsewhere.entry())[0]
        with pytest.raises(ProxyAuthError, match="whitelist"):
            with ProfileSession("shop-w", proxy, state_dir=state_dir) as session:
                session.get(IP_URL)


def test_https_tunnel_refused_with_407(site, mock_proxies, state_dir):
    wrong = parse_proxy_entry(f"127.0.0.1:{mock_proxies[0].port}:{USERNAME}:wrong")
    with pytest.raises(ProxyAuthError):
        with ProfileSession("shop-a", wrong, state_dir=state_dir) as session:
            session.get("https://site.test/ip")
    assert mock_proxies[0].seen[-1]["method"] == "CONNECT"
