import json
import os
import socket

import pytest

from conftest import EXIT_IPS, IP_URL, USERNAME, read_fixture
import health_check
from health_check import AUTH_FAILED, CHANGED, FAILED, NEW, OK, CheckError, parse_ip, run_health_check
from profiles import ProfileMap
from proxy_config import parse_proxy_entry


def statuses(results):
    return [(r.status, r.ip) for r in results]


def test_parse_ip_reads_the_captured_icanhazip_body():
    assert parse_ip(read_fixture("icanhazip_body.txt")) == "203.0.113.7"
    with pytest.raises(CheckError):
        parse_ip("<html>blocked</html>")


def test_first_run_records_second_run_confirms(site, proxy_list, state_dir):
    first = run_health_check(proxy_list, state_dir, url=IP_URL)
    assert statuses(first) == [(NEW, ip) for ip in EXIT_IPS]
    second = run_health_check(proxy_list, state_dir, url=IP_URL)
    assert statuses(second) == [(OK, ip) for ip in EXIT_IPS]
    with open(health_check.store_path(state_dir), encoding="utf-8") as handle:
        store = json.load(handle)
    assert {key: record["ip"] for key, record in store.items()} == {
        proxy.key: ip for proxy, ip in zip(proxy_list, EXIT_IPS)
    }


def test_changed_ip_is_flagged_and_not_recorded(site, mock_proxies, proxy_list, state_dir):
    run_health_check(proxy_list, state_dir, url=IP_URL)
    mock_proxies[1].exit_ip = "198.51.100.99"

    results = run_health_check(proxy_list, state_dir, url=IP_URL)
    assert results[1].status == CHANGED
    assert (results[1].previous, results[1].ip) == (EXIT_IPS[1], "198.51.100.99")
    assert [r.status for r in results] == [OK, CHANGED, OK]

    # Still flagged on the next run: the stored IP didn't move.
    assert run_health_check(proxy_list, state_dir, url=IP_URL)[1].status == CHANGED

    accepted = run_health_check(proxy_list, state_dir, url=IP_URL, accept_changes=True)
    assert accepted[1].status == CHANGED
    assert run_health_check(proxy_list, state_dir, url=IP_URL)[1].status == OK


def test_failing_and_unreachable_proxies(site, mock_proxies, proxy_list, state_dir):
    run_health_check(proxy_list, state_dir, url=IP_URL)
    mock_proxies[0].fail_with = 502
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
    dead = parse_proxy_entry(f"127.0.0.1:{dead_port}:u:p")

    results = run_health_check(proxy_list + [dead], state_dir, url=IP_URL)
    assert [r.status for r in results] == [FAILED, OK, OK, FAILED]
    assert results[0].detail == "HTTP 502"
    assert results[0].previous == EXIT_IPS[0]


def test_wrong_credentials(site, mock_proxies, state_dir):
    wrong = parse_proxy_entry(f"127.0.0.1:{mock_proxies[0].port}:{USERNAME}:wrong")
    [result] = run_health_check([wrong], state_dir, url=IP_URL)
    assert result.status == AUTH_FAILED
    assert "login" in result.detail


def test_not_an_ip(site, proxy_list, state_dir):
    [result] = run_health_check(proxy_list[:1], state_dir, url="http://site.test/")
    assert result.status == FAILED
    assert "didn't return an IP" in result.detail


def write_env(tmp_path, monkeypatch, proxy_list):
    monkeypatch.chdir(tmp_path)  # no .env from elsewhere
    (tmp_path / "proxies.txt").write_text(
        "\n".join(f"{p.key}:{p.username}:{p.password}" for p in proxy_list), encoding="utf-8"
    )
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PROFILES_FILE", str(tmp_path / "profiles.json"))
    monkeypatch.setenv("IP_CHECK_URL", IP_URL)


def test_command_line(tmp_path, monkeypatch, capsys, site, mock_proxies, proxy_list):
    write_env(tmp_path, monkeypatch, proxy_list)
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    profiles.assign(["shop-a", "shop-b"], proxy_list)
    profiles.save()

    assert health_check.main(["--profiles"]) == 0
    out = capsys.readouterr().out
    assert "shop-a" in out and "shop-b" in out and EXIT_IPS[2] not in out

    mock_proxies[0].exit_ip = "198.51.100.77"
    assert health_check.main([]) == 1
    out = capsys.readouterr().out
    assert "changed" in out and "1 of 3 proxies need a look" in out

    assert health_check.main(["--accept-changes"]) == 0
    assert health_check.main([]) == 0
    capsys.readouterr()

    # A profile whose proxy left the list is reported too.
    (tmp_path / "proxies.txt").write_text(
        "\n".join(f"{p.key}:{p.username}:{p.password}" for p in proxy_list[1:]), encoding="utf-8"
    )
    assert health_check.main(["--profiles"]) == 1
    assert "no longer in the proxy list" in capsys.readouterr().out
    assert os.path.exists(tmp_path / "state" / "exit_ips.json")
