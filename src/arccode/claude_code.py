"""Run tasks through the official Claude Code CLI (`claude -p`).

This is how arccode uses a Claude subscription without breaking Anthropic's
rules: arccode never signs in to a Claude account and never reads Claude
tokens. It runs the unmodified `claude` program you installed, which uses
whatever login *you* gave it (`claude` -> /login). Anthropic's terms allow an
end user to sign in to the unmodified Claude Code binary with their own
subscription; what they forbid is a third-party tool collecting or reusing
Claude.ai credentials.

Two uses:
  * agents with ``runtime: claude-code`` hand their whole task to Claude Code,
    which runs its own tools and agent loop (see agents/registry/claude.md);
  * ``ARCCODE_ADVISOR=claude-code:opus`` runs the advisor through Claude Code
    with every tool disabled, so it only reads and answers.

Settings:
  ARCCODE_CLAUDE_BIN               path to `claude` (default: found on PATH)
  ARCCODE_CLAUDE_CODE_USE_API_KEY  set to 1 to let `claude` see ANTHROPIC_API_KEY.
                                   By default it is removed from the child's
                                   environment so Claude Code uses your own login.
  ARCCODE_CLAUDE_CODE_TIMEOUT      seconds before a run is stopped (default 1800)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field

from .config import ModelSpec

PREFIX = "claude-code:"
_TIER_BY_ALIAS = {"haiku": "small", "sonnet": "mid", "opus": "frontier", "fable": "frontier"}
_MAX_ARG = 100_000  # longer prompts go through stdin


class ClaudeCodeMissing(RuntimeError):
    pass


@dataclass
class Result:
    text: str
    is_error: bool
    usage: dict = field(default_factory=lambda: {"in": 0, "out": 0})
    session_id: str | None = None
    cost_estimate: float = 0.0  # Claude Code's own client-side estimate, not a bill


def binary() -> str | None:
    return os.environ.get("ARCCODE_CLAUDE_BIN") or shutil.which("claude")


def install_hint() -> str:
    return ("Claude Code CLI not found. Install it (see code.claude.com/docs), run `claude` "
            "once and sign in with your Claude account, or set ARCCODE_CLAUDE_BIN.")


def tier_for(model: str | None) -> str:
    name = (model or "sonnet").lower()
    return next((t for alias, t in _TIER_BY_ALIAS.items() if alias in name), "mid")


def spec_for(model: str) -> ModelSpec:
    """A catalog-style entry for a Claude Code model (used by the advisor)."""
    return ModelSpec(f"{PREFIX}{model}", f"{PREFIX}{model}", "claude-code", tier_for(model),
                     0.0, 0.0, 200_000, frozenset({"reasoning", "code", "tools"}))


def _env() -> dict:
    env = dict(os.environ)
    if os.environ.get("ARCCODE_CLAUDE_CODE_USE_API_KEY") != "1":
        env.pop("ANTHROPIC_API_KEY", None)  # use the user's own Claude Code login
    return env


def run(prompt: str, *, cwd: str = ".", model: str | None = None,
        system: str | None = None, append_system: str | None = None,
        tools: str | None = None, allowed_tools: list[str] | None = None,
        permission_mode: str | None = None, max_turns: int | None = None,
        effort: str | None = None, timeout: int | None = None) -> Result:
    """Run one non-interactive Claude Code session and return its final answer.

    tools: value for --tools ("" disables every tool, "default", or "Read,Grep").
    """
    exe = binary()
    if not exe:
        raise ClaudeCodeMissing(install_hint())
    cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    if system is not None:
        cmd += ["--system-prompt", system]
    if append_system:
        cmd += ["--append-system-prompt", append_system]
    if tools is not None:
        cmd += ["--tools", tools]
    if allowed_tools:
        cmd += ["--allowedTools", ",".join(allowed_tools)]
    if permission_mode:
        cmd += ["--permission-mode", permission_mode]
    if max_turns:
        cmd += ["--max-turns", str(int(max_turns))]
    if effort and effort in ("low", "medium", "high", "xhigh", "max"):
        cmd += ["--effort", effort]

    stdin = None
    if len(prompt) > _MAX_ARG:
        stdin = prompt
        cmd.append("The full task is in the input provided on stdin. Follow it.")
    else:
        cmd.append(prompt)

    limit = timeout or int(os.environ.get("ARCCODE_CLAUDE_CODE_TIMEOUT", "1800"))
    try:
        # With no stdin payload, give claude an empty, closed stdin so it never
        # waits on arccode's own stdin (which may be a pipe that stays open).
        io = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                              timeout=limit, env=_env(), check=False, **io)
    except subprocess.TimeoutExpired:
        return Result(f"Claude Code did not finish within {limit}s and was stopped.", True)
    return parse(proc.stdout, proc.stderr, proc.returncode)


def parse(stdout: str, stderr: str, returncode: int) -> Result:
    """Read `--output-format json` output. Falls back to raw text on bad JSON."""
    data = None
    for chunk in (stdout.strip(), *reversed(stdout.strip().splitlines())):
        try:
            data = json.loads(chunk)
            break
        except (json.JSONDecodeError, ValueError):
            continue
    if not isinstance(data, dict):
        msg = (stdout.strip() or stderr.strip() or f"claude exited with code {returncode}")
        return Result(msg[:4000], True)
    usage = data.get("usage") or {}
    text = data.get("result")
    if not isinstance(text, str):
        text = ""
    is_error = bool(data.get("is_error")) or returncode != 0
    if is_error and not text:
        text = stderr.strip()[:4000] or f"Claude Code run failed ({data.get('subtype', 'error')})"
    return Result(
        text=text,
        is_error=is_error,
        usage={"in": int(usage.get("input_tokens") or 0),
               "out": int(usage.get("output_tokens") or 0)},
        session_id=data.get("session_id"),
        cost_estimate=float(data.get("total_cost_usd") or 0.0),
    )


def version() -> str | None:
    exe = binary()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True,
                             timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else None


def snapshot(cwd: str) -> dict[str, float] | None:
    """{path: mtime} for files git reports as changed or untracked.

    Comparing two snapshots shows what a run touched, including files that
    were already modified before it. None outside a git repo.
    """
    paths = changed_files(cwd)
    if paths is None:
        return None
    out = {}
    for p in paths:
        try:
            out[p] = os.path.getmtime(os.path.join(cwd, p))
        except OSError:
            out[p] = -1.0  # deleted
    return out


def touched_between(before: dict | None, after: dict | None, cwd: str) -> set[str]:
    if before is None or after is None:
        return set()
    return {os.path.join(cwd, p) for p, t in after.items() if before.get(p) != t} | \
           {os.path.join(cwd, p) for p in before if p not in after}


def changed_files(cwd: str) -> set[str] | None:
    """Paths git reports as changed or untracked, or None outside a git repo."""
    try:
        out = subprocess.run(["git", "-C", cwd, "status", "--porcelain", "-uall"],
                             capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return {line[3:].split(" -> ")[-1] for line in out.stdout.splitlines() if len(line) > 3}
