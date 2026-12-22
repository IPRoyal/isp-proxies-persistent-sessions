import pytest

from conftest import read_fixture
from proxy_config import (
    ProxyConfigError,
    StaticProxy,
    apply_auth,
    parse_proxy_entry,
    parse_proxy_list,
    proxies_from_env,
    using_proxy_url,
)


def test_every_list_format():
    proxies = parse_proxy_list(read_fixture("proxy_list_formats.txt"))
    assert [p.key for p in proxies] == [f"203.0.113.{n}:{12324 if n == 15 else 12323}" for n in range(10, 17)]
    assert [(p.username, p.password) for p in proxies] == [
        ("user10", "pass10"),
        ("user11", "pass11"),
        ("user12", "pass12"),
        ("user13", "pass13"),
        (None, None),
        ("user15", "pass15"),
        ("user16", "pa:ss16"),
    ]
    assert proxies[5].scheme == "socks5"
    assert [p.auth for p in proxies] == ["login"] * 4 + ["whitelist"] + ["login"] * 2


def test_comma_separated_and_scheme():
    proxies = parse_proxy_list("203.0.113.10:12324:u:p, 203.0.113.11:12324:u:p", scheme="socks5")
    assert [p.url for p in proxies] == [
        "socks5://u:p@203.0.113.10:12324",
        "socks5://u:p@203.0.113.11:12324",
    ]


def test_same_ip_twice_is_an_error():
    with pytest.raises(ProxyConfigError, match="listed twice"):
        parse_proxy_list("203.0.113.10:12323:a:b\n203.0.113.10:12323:c:d")


@pytest.mark.parametrize("entry", ["203.0.113.10", "203.0.113.10:port", "a:b:c", "ftp://203.0.113.10:21", ""])
def test_bad_entries(entry):
    with pytest.raises(ProxyConfigError):
        parse_proxy_entry(entry)


def test_url_quotes_credentials_and_redacts():
    proxy = parse_proxy_entry("203.0.113.10:12323:user:p@ss/word")
    assert proxy.url == "http://user:p%40ss%2Fword@203.0.113.10:12323"
    assert parse_proxy_entry(proxy.url) == proxy
    assert proxy.redacted == "http://user:***@203.0.113.10:12323"
    assert "p@ss" not in proxy.redacted
    assert proxy.for_requests() == {"http": proxy.url, "https": proxy.url}


def test_playwright_settings():
    assert parse_proxy_entry("203.0.113.10:12323:user:pass").for_playwright() == {
        "server": "http://203.0.113.10:12323",
        "username": "user",
        "password": "pass",
    }
    assert parse_proxy_entry("203.0.113.10:12323").for_playwright() == {"server": "http://203.0.113.10:12323"}
    assert parse_proxy_entry("socks5://203.0.113.10:12324").for_playwright() == {
        "server": "socks5://203.0.113.10:12324"
    }
    with pytest.raises(ProxyConfigError, match="HTTP port"):
        parse_proxy_entry("socks5://u:p@203.0.113.10:12324").for_playwright()


def test_auth_modes():
    listed = parse_proxy_list("203.0.113.10:12323:u:p\n203.0.113.11:12323")
    auto = apply_auth(listed, "auto")
    assert [p.auth for p in auto] == ["login", "whitelist"]

    shared = apply_auth(listed, "auto", "shared-user", "shared-pass")
    assert [(p.username, p.password) for p in shared] == [("u", "p"), ("shared-user", "shared-pass")]

    with pytest.raises(ProxyConfigError, match="203.0.113.11:12323 has no username"):
        apply_auth(listed, "login")
    assert [p.auth for p in apply_auth(listed, "login", "a", "b")] == ["login", "login"]

    whitelisted = apply_auth(listed, "whitelist")
    assert [p.auth for p in whitelisted] == ["whitelist", "whitelist"]
    assert [p.key for p in whitelisted] == [p.key for p in listed]

    with pytest.raises(ProxyConfigError):
        apply_auth(listed, "oauth")
    with pytest.raises(ProxyConfigError, match="both"):
        apply_auth(listed, "auto", "only-user", None)


def test_env_list_file_and_shared_credentials(tmp_path):
    path = tmp_path / "list.txt"
    path.write_text("203.0.113.10:12323\n203.0.113.11:12323\n", encoding="utf-8")
    env = {
        "IPROYAL_ISP_PROXIES": str(path),
        "IPROYAL_ISP_AUTH": "login",
        "IPROYAL_ISP_USERNAME": "u",
        "IPROYAL_ISP_PASSWORD": "p",
    }
    proxies = proxies_from_env(env)
    assert [p.url for p in proxies] == ["http://u:p@203.0.113.10:12323", "http://u:p@203.0.113.11:12323"]


def test_env_comma_list_and_socks():
    env = {"IPROYAL_ISP_PROXIES": "203.0.113.10:12324:u:p,203.0.113.11:12324:u:p", "IPROYAL_ISP_SCHEME": "socks5"}
    assert [p.scheme for p in proxies_from_env(env)] == ["socks5", "socks5"]


def test_proxy_url_overrides_the_list():
    env = {"PROXY_URL": "http://a:b@proxy.example.com:8080", "IPROYAL_ISP_PROXIES": "203.0.113.10:12323:u:p"}
    assert using_proxy_url(env)
    assert proxies_from_env(env) == [StaticProxy("proxy.example.com", 8080, "a", "b")]


def test_missing_list_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ProxyConfigError, match="proxies.example.txt"):
        proxies_from_env({})


def test_example_list_parses():
    import os

    from conftest import ROOT

    with open(os.path.join(ROOT, "proxies.example.txt"), encoding="utf-8") as handle:
        proxies = parse_proxy_list(handle.read())
    assert len(proxies) == 3
    assert all(p.host.startswith("203.0.113.") for p in proxies)
