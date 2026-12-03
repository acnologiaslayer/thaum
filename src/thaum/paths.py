"""Where Thaum keeps its files, and the one-time move from the old name.

Thaum was called arccode. Its data lived in ``~/.arccode`` and its settings in
``ARCCODE_*`` environment variables. On first use, if ``~/.thaum`` doesn't
exist yet and ``~/.arccode`` does, the old folder is **copied** (never moved
or deleted) to ``~/.thaum``, and saved profiles have their ``ARCCODE_*`` env
keys renamed to ``THAUM_*``. Delete ``~/.arccode`` yourself once you're happy.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil

OLD_HOME = ".arccode"
NEW_HOME = ".thaum"
_migrated = False


def home() -> pathlib.Path:
    """The Thaum home folder: ``$THAUM_HOME`` or ``~/.thaum``."""
    env = os.environ.get("THAUM_HOME")
    if env:
        return pathlib.Path(env).expanduser()
    target = pathlib.Path.home() / NEW_HOME
    migrate_legacy_home(target)
    return target


def migrate_legacy_home(target: pathlib.Path | None = None) -> bool:
    """Copy ~/.arccode to ~/.thaum once. Returns True if a copy happened."""
    global _migrated
    if _migrated:
        return False
    _migrated = True
    target = target or (pathlib.Path.home() / NEW_HOME)
    legacy = pathlib.Path.home() / OLD_HOME
    if target.exists() or not legacy.is_dir():
        return False
    try:
        # copy2 keeps file modes, so credentials stay 0600. Skip the old
        # installer's venv: its scripts point at the arccode package.
        shutil.copytree(legacy, target, symlinks=True,
                        ignore=shutil.ignore_patterns("venv"))
        _rename_profile_env(target / "profiles.json")
    except OSError:
        return False
    return True


def _rename_profile_env(path: pathlib.Path) -> None:
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    changed = False
    for prof in (data.get("profiles") or {}).values():
        env = prof.get("env") if isinstance(prof, dict) else None
        if not isinstance(env, dict):
            continue
        for key in [k for k in env if k.startswith("ARCCODE_")]:
            env["THAUM_" + key[len("ARCCODE_"):]] = env.pop(key)
            changed = True
    if changed:
        path.write_text(json.dumps(data, indent=2))


def legacy_leftovers(cwd: str = ".") -> list[str]:
    """Old-name settings still around, for `thaum doctor` to point out."""
    notes = [f"env var {k} is ignored now; rename it to THAUM_{k[len('ARCCODE_'):]}"
             for k in sorted(os.environ) if k.startswith("ARCCODE_")]
    project = pathlib.Path(cwd) / OLD_HOME
    if project.is_dir():
        notes.append(f"{project} is ignored now; rename it to {pathlib.Path(cwd) / NEW_HOME}")
    return notes
