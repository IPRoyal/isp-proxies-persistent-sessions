"""The local test site answers like the real services the examples use (captured in fixtures/)."""

import json

import requests

from conftest import EXIT_IPS, IP_URL, read_fixture
from local_site import BASE_URL


def captured_headers():
    lines = read_fixture("httpbin_cookies_set_headers.txt").splitlines()
    status = int(lines[0].split()[1])
    headers = [line.split(": ", 1) for line in lines[1:]]
    return status, headers


def test_cookies_set_matches_httpbin(site, proxy_list):
    status, headers = captured_headers()
    proxies = proxy_list[0].for_requests()
    response = requests.get(
        f"{BASE_URL}/cookies/set", params={"runs": "1", "last_ip": "203.0.113.7"},
        proxies=proxies, allow_redirects=False, timeout=10,
    )
    assert response.status_code == status == 302
    assert response.headers["Location"] == dict(headers)["location"] == "/cookies"
    captured_cookies = [value.split(";")[0] for name, value in headers if name == "set-cookie"]
    assert [c.split(";")[0] for c in response.raw.headers.getlist("Set-Cookie")] == captured_cookies


def test_cookies_matches_httpbin(site, proxy_list):
    response = requests.get(
        f"{BASE_URL}/cookies", headers={"Cookie": "last_ip=203.0.113.7; runs=1"},
        proxies=proxy_list[0].for_requests(), timeout=10,
    )
    assert response.json() == json.loads(read_fixture("httpbin_cookies.json"))


def test_ip_matches_icanhazip_format(site, proxy_list):
    body = requests.get(IP_URL, proxies=proxy_list[0].for_requests(), timeout=10).text
    assert body == f"{EXIT_IPS[0]}\n"
    assert read_fixture("icanhazip_body.txt").endswith("\n")
    assert read_fixture("icanhazip_body.txt").count("\n") == 1
