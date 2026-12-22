import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))
sys.path.insert(0, TESTS)

from local_site import BASE_URL, LocalSite  # noqa: E402
from mock_proxy import MockProxy  # noqa: E402

from proxy_config import parse_proxy_list  # noqa: E402

FIXTURES = os.path.join(TESTS, "fixtures")

USERNAME = "user123"
PASSWORD = "pass321"
# Documentation addresses (RFC 5737): one "exit IP" per mock proxy.
EXIT_IPS = ["198.51.100.11", "198.51.100.12", "198.51.100.13"]
IP_URL = f"{BASE_URL}/ip"

# Keep proxy settings from the machine out of the tests.
for _name in ("PROXY_URL", "IPROYAL_ISP_PROXIES", "IPROYAL_ISP_AUTH", "IPROYAL_ISP_USERNAME",
              "IPROYAL_ISP_PASSWORD", "IPROYAL_ISP_SCHEME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
              "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_name, None)


def read_fixture(name: str) -> str:
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return handle.read()


@pytest.fixture
def site():
    with LocalSite() as running:
        yield running


@pytest.fixture
def mock_proxies(site):
    """Three mock static proxies that ask for a login, each with its own exit IP."""
    proxies = [MockProxy(ip, site.route, username=USERNAME, password=PASSWORD).start() for ip in EXIT_IPS]
    yield proxies
    for proxy in proxies:
        proxy.stop()


@pytest.fixture
def proxy_list(mock_proxies):
    """The mock proxies as parsed StaticProxy objects, from an IPRoyal-style list."""
    return parse_proxy_list("\n".join(proxy.entry() for proxy in mock_proxies))


@pytest.fixture
def state_dir(tmp_path):
    return str(tmp_path / "state")
