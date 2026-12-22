import json
import random

import pytest

from profiles import NoFreeProxyError, ProfileError, ProfileMap, ProxyGoneError
from proxy_config import parse_proxy_list

LIST = parse_proxy_list(
    "203.0.113.10:12323:u:secret-a\n203.0.113.11:12323:u:secret-b\n203.0.113.12:12323:u:secret-c"
)


def keys(mapping):
    return {name: proxy.key for name, proxy in mapping.items()}


def test_new_profiles_take_free_proxies_in_list_order(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    result = profiles.assign(["shop-b", "shop-a"], LIST)
    assert keys(result) == {"shop-a": "203.0.113.10:12323", "shop-b": "203.0.113.11:12323"}


def test_assignment_is_deterministic(tmp_path):
    names = ["c", "a", "b"]
    results = []
    for seed in range(5):
        random.Random(seed).shuffle(names)
        profiles = ProfileMap(str(tmp_path / f"p{seed}.json"))
        results.append(keys(profiles.assign(list(names), LIST)))
    assert all(result == results[0] for result in results)


def test_saved_mapping_survives_a_reload_and_a_reordered_list(tmp_path):
    path = str(tmp_path / "profiles.json")
    first = ProfileMap(path)
    before = keys(first.assign(["shop-a", "shop-b"], LIST))
    first.save()

    second = ProfileMap(path)
    after = keys(second.assign(["shop-a", "shop-b", "shop-c"], list(reversed(LIST))))
    assert {k: after[k] for k in before} == before
    assert after["shop-c"] == "203.0.113.12:12323"


def test_file_has_no_credentials(tmp_path):
    path = tmp_path / "profiles.json"
    profiles = ProfileMap(str(path))
    profiles.assign(["shop-a", "shop-b", "shop-c"], LIST)
    profiles.save()
    text = path.read_text(encoding="utf-8")
    assert "secret" not in text
    assert json.loads(text)["profiles"]["shop-a"]["proxy"] == "203.0.113.10:12323"


def test_no_free_proxy(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    profiles.assign(["a", "b", "c"], LIST)
    with pytest.raises(NoFreeProxyError):
        profiles.assign(["d"], LIST)


def test_sharing_when_allowed(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    result = profiles.assign(["a", "b", "c", "d"], LIST[:1], per_proxy=None)
    assert set(keys(result).values()) == {"203.0.113.10:12323"}
    two_each = ProfileMap(str(tmp_path / "two.json")).assign(["a", "b", "c", "d"], LIST, per_proxy=2)
    assert list(keys(two_each).values()) == ["203.0.113.10:12323"] * 2 + ["203.0.113.11:12323"] * 2


def test_a_profile_never_moves_on_its_own(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    profiles.assign(["a", "b"], LIST)
    renewed = [LIST[1], LIST[2]]  # 203.0.113.10 left the list, e.g. fresh IPs at renewal
    with pytest.raises(ProxyGoneError) as error:
        profiles.assign(["a", "b"], renewed)
    assert error.value.profile == "a"
    with pytest.raises(ProxyGoneError):
        profiles.proxy_for("a", renewed)
    assert profiles.proxy_for("b", renewed).key == "203.0.113.11:12323"


def test_reassign_on_purpose(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    profiles.assign(["a", "b"], LIST)
    moved = profiles.reassign("a", LIST)
    assert moved.key == "203.0.113.12:12323"
    assert profiles.profiles["a"]["history"] == ["203.0.113.10:12323"]

    back = profiles.reassign("a", LIST, to="203.0.113.10:12323")
    assert back.key == "203.0.113.10:12323"
    assert profiles.profiles["a"]["history"] == ["203.0.113.10:12323", "203.0.113.12:12323"]

    with pytest.raises(NoFreeProxyError):
        profiles.reassign("a", LIST, to="203.0.113.11:12323")
    with pytest.raises(ProfileError):
        profiles.reassign("a", LIST, to="203.0.113.99:12323")


def test_release_frees_the_proxy(tmp_path):
    profiles = ProfileMap(str(tmp_path / "profiles.json"))
    profiles.assign(["a", "b", "c"], LIST)
    profiles.release("b")
    assert keys(profiles.assign(["d"], LIST)) == {"d": "203.0.113.11:12323"}


@pytest.mark.parametrize("name", ["", "../x", "a/b", "a b", "-a", "x" * 65])
def test_bad_names(tmp_path, name):
    with pytest.raises(ProfileError):
        ProfileMap(str(tmp_path / "p.json")).assign([name], LIST)


def test_unassigned_profile(tmp_path):
    with pytest.raises(ProfileError, match="assign.py"):
        ProfileMap(str(tmp_path / "p.json")).proxy_for("nobody", LIST)
