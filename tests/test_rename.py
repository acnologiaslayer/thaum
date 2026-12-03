"""Moving from arccode to Thaum: old data is copied once, never deleted."""
import json
import os
import stat

import pytest

from thaum import paths


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(paths.pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("THAUM_HOME", raising=False)
    monkeypatch.setattr(paths, "_migrated", False)
    return tmp_path


def _legacy(home):
    old = home / ".arccode"
    (old / "sessions").mkdir(parents=True)
    (old / "sessions" / "s1.json").write_text("{}")
    (old / "venv" / "bin").mkdir(parents=True)
    cred = old / "credentials.json"
    cred.write_text('{"openai": {"access_token": "t"}}')
    cred.chmod(0o600)
    (old / "profiles.json").write_text(json.dumps({
        "active": "work",
        "profiles": {"work": {"agent": "coordinator",
                              "env": {"ARCCODE_ADVISOR": "auto", "OPENAI_API_KEY": "k"}}}}))
    return old


def test_old_home_is_copied_once(fresh):
    old = _legacy(fresh)
    new = paths.home()
    assert new == fresh / ".thaum"
    assert (new / "sessions" / "s1.json").exists()
    assert not (new / "venv").exists()  # old installer venv is not carried over
    assert stat.S_IMODE(os.stat(new / "credentials.json").st_mode) == 0o600
    env = json.loads((new / "profiles.json").read_text())["profiles"]["work"]["env"]
    assert env == {"THAUM_ADVISOR": "auto", "OPENAI_API_KEY": "k"}
    assert old.exists() and (old / "credentials.json").exists()  # never deleted


def test_existing_thaum_home_is_left_alone(fresh):
    _legacy(fresh)
    (fresh / ".thaum").mkdir()
    paths.home()
    assert list((fresh / ".thaum").iterdir()) == []


def test_thaum_home_env_wins_and_skips_migration(fresh, monkeypatch):
    _legacy(fresh)
    monkeypatch.setenv("THAUM_HOME", str(fresh / "elsewhere"))
    assert paths.home() == fresh / "elsewhere"
    assert not (fresh / ".thaum").exists()


def test_legacy_leftovers_are_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", "auto")
    (tmp_path / ".arccode").mkdir()
    notes = paths.legacy_leftovers(str(tmp_path))
    assert any("THAUM_ADVISOR" in n for n in notes)
    assert any(".thaum" in n for n in notes)
