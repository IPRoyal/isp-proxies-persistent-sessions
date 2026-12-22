"""Run the command-line scripts twice, as separate processes, through the mock proxies."""

import os
import subprocess
import sys

import assign
from conftest import EXIT_IPS, IP_URL, ROOT
from local_site import BASE_URL


def env_for(tmp_path, proxy_list, **extra):
    env = {k: v for k, v in os.environ.items() if "PROXY" not in k.upper()}
    env.update(
        IPROYAL_ISP_PROXIES=",".join(f"{p.key}:{p.username}:{p.password}" for p in proxy_list),
        STATE_DIR=str(tmp_path / "state"),
        PROFILES_FILE=str(tmp_path / "profiles.json"),
        IP_CHECK_URL=IP_URL,
        COOKIE_SITE=BASE_URL,
    )
    env.update(extra)
    return env


def run_script(tmp_path, env, *args):
    result = subprocess.run(
        [sys.executable, *args], cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def rows(output):
    return [line.split() for line in output.strip().splitlines()[1:]]


def test_requests_example_two_runs(tmp_path, site, proxy_list):
    env = env_for(tmp_path, proxy_list)
    script = os.path.join(ROOT, "examples", "requests_profiles.py")

    first = rows(run_script(tmp_path, env, script, "shop-b", "shop-a"))
    assert first == [
        ["shop-a", proxy_list[0].key, EXIT_IPS[0], "1", "-"],
        ["shop-b", proxy_list[1].key, EXIT_IPS[1], "1", "-"],
    ]
    second = rows(run_script(tmp_path, env, script))  # no names: every profile in profiles.json
    assert second == [
        ["shop-a", proxy_list[0].key, EXIT_IPS[0], "2", EXIT_IPS[0]],
        ["shop-b", proxy_list[1].key, EXIT_IPS[1], "2", EXIT_IPS[1]],
    ]


def test_assign_command(tmp_path, monkeypatch, capsys, proxy_list):
    monkeypatch.chdir(tmp_path)
    for name, value in env_for(tmp_path, proxy_list).items():
        if name.startswith(("IPROYAL_", "PROFILES_")):
            monkeypatch.setenv(name, value)

    assert assign.main(["shop-a", "shop-b"]) == 0
    out = capsys.readouterr().out
    assert f"shop-a   {proxy_list[0].key}" in out
    assert "3 proxies in the list, 1 without a profile." in out

    assert assign.main(["--reassign", "shop-a"]) == 0
    assert f"shop-a -> {proxy_list[2].key}" in capsys.readouterr().out
    assert assign.main(["--release", "shop-b"]) == 0
    assert "shop-b" not in capsys.readouterr().out
    assert "shop-b" not in (tmp_path / "profiles.json").read_text(encoding="utf-8")

    monkeypatch.setenv("PROXY_URL", proxy_list[0].url)
    assert assign.main(["shop-x", "shop-y"]) == 0
    out = capsys.readouterr().out
    assert "every profile goes through that one proxy" in out


def test_live_check_script_runs_against_the_mock_proxies(tmp_path, site, proxy_list):
    """The live check's own logic, pointed at the local site instead of IPRoyal."""
    env = env_for(tmp_path, proxy_list)
    env.pop("IPROYAL_USERNAME", None)
    env.pop("IPROYAL_PASSWORD", None)
    out = run_script(tmp_path, env, os.path.join(ROOT, "scripts", "live_check.py"))
    assert "FAILED" not in out
    assert "All checks passed." in out
    assert out.count(": ok") == 3 + 1 + 6 + 2 + 1
