"""The claude-code runtime: arccode drives the user's own `claude` CLI.

A fake `claude` executable stands in for Claude Code. It records exactly how it
was called (argv, cwd, stdin, environment) and prints the JSON that
`claude -p --output-format json` returns, so the real subprocess path, flag
building, parsing, file-change detection and accounting are all exercised.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

from arccode import advisor as adv
from arccode import claude_code as cc
from arccode.agents import Agent, load_registry
from arccode.config import resolve
from arccode.tools import Ctx

PKG = pathlib.Path(__file__).resolve().parent.parent / "src" / "arccode"

FAKE = r'''#!{python}
import json, os, sys
log = os.environ["FAKE_CLAUDE_LOG"]
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(log, "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": stdin,
                        "has_api_key": "ANTHROPIC_API_KEY" in os.environ}}) + "\n")
if os.environ.get("FAKE_CLAUDE_WRITE"):
    open(os.environ["FAKE_CLAUDE_WRITE"], "w").write("made by claude\n")
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if mode == "garbage":
    print("not json at all"); sys.exit(1)
out = {{"type": "result", "subtype": "success", "is_error": mode == "error",
       "result": os.environ.get("FAKE_CLAUDE_RESULT", "All done. Changed hello.txt."),
       "session_id": "s-1", "total_cost_usd": 0.42,
       "usage": {{"input_tokens": 1200, "output_tokens": 300}}}}
print(json.dumps(out))
sys.exit(1 if mode == "error" else 0)
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("ARCCODE_CLAUDE_BIN", str(exe))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    monkeypatch.delenv("ARCCODE_CLAUDE_CODE_USE_API_KEY", raising=False)

    def calls():
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    return calls


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def _claude_agent():
    return load_registry(PKG / "agents" / "registry")["claude"]


def test_claude_agent_definition_loads():
    spec = _claude_agent()
    assert spec.runtime == "claude-code" and spec.model == "sonnet"
    assert spec.claude_code["max_turns"] == 60


def test_claude_agent_runs_cli_with_own_login(fake_claude, tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    monkeypatch.setenv("FAKE_CLAUDE_WRITE", str(repo / "hello.txt"))
    ctx = Ctx(cwd=str(repo), yes=False)
    out = Agent(_claude_agent(), ctx).run("add a hello file")

    assert out == "All done. Changed hello.txt."
    (call,) = fake_claude()
    argv = call["argv"]
    assert argv[:5] == ["-p", "--output-format", "json", "--no-session-persistence", "--model"]
    assert _flag(argv, "--model") == "sonnet"
    assert _flag(argv, "--permission-mode") == "dontAsk"  # nobody to approve prompts
    assert _flag(argv, "--max-turns") == "60"
    assert "arccode handed you this task" in _flag(argv, "--append-system-prompt")
    assert "--bare" not in argv  # bare mode would skip the user's own login
    assert argv[-1] == "add a hello file"
    assert call["cwd"] == str(repo)
    assert call["has_api_key"] is False  # claude uses its own login, not our key
    # file change detected through git, tokens counted, no fake dollar figure
    assert str(repo / "hello.txt") in ctx.touched
    assert ctx.usage == {"in": 1200, "out": 300, "usd": 0.0}


def test_yes_flag_allows_edits(fake_claude, tmp_path):
    Agent(_claude_agent(), Ctx(cwd=str(tmp_path), yes=True)).run("x")
    assert _flag(fake_claude()[0]["argv"], "--permission-mode") == "acceptEdits"


def test_api_key_passthrough_is_opt_in(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_CLAUDE_CODE_USE_API_KEY", "1")
    Agent(_claude_agent(), Ctx(cwd=str(tmp_path))).run("x")
    assert fake_claude()[0]["has_api_key"] is True


def test_error_result_is_reported(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    monkeypatch.setenv("FAKE_CLAUDE_RESULT", "Not logged in. Run /login")
    out = Agent(_claude_agent(), Ctx(cwd=str(tmp_path))).run("x")
    assert out == "Claude Code reported an error: Not logged in. Run /login"


def test_garbage_output_falls_back_to_text():
    res = cc.parse("not json at all\n", "", 1)
    assert res.is_error and res.text == "not json at all"


def test_missing_binary_gives_install_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_CLAUDE_BIN", "")
    monkeypatch.setenv("PATH", str(tmp_path))
    out = Agent(_claude_agent(), Ctx(cwd=str(tmp_path))).run("x")
    assert "Claude Code CLI not found" in out


def test_long_prompt_goes_through_stdin(fake_claude, tmp_path):
    big = "y" * (cc._MAX_ARG + 10)
    cc.run(big, cwd=str(tmp_path))
    call = fake_claude()[0]
    assert call["stdin"] == big and big not in call["argv"]


def test_advisor_through_claude_code(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_RESULT", "VERDICT: revise\nCheck the migration order.")
    spec = adv.resolve_advisor(resolve("workhorse"), "claude-code:opus")
    assert spec.provider == "claude-code" and spec.tier == "frontier"
    ctx = Ctx(cwd=str(tmp_path))
    from arccode.providers.base import Message
    advice = adv.consult(spec, question="ok?", messages=[Message("user", "migrate db")],
                         ctx=ctx, reason="agent asked")
    assert advice.verdict == "revise" and "migration order" in advice.text
    argv = fake_claude()[0]["argv"]
    assert _flag(argv, "--tools") == ""  # advisor can't touch anything
    assert _flag(argv, "--system-prompt") == adv.ADVISOR_SYSTEM
    assert _flag(argv, "--max-turns") == "1"
    assert _flag(argv, "--model") == "opus"
    assert "migrate db" in argv[-1]
    assert ctx.usage["usd"] == 0.0 and ctx.usage["in"] == 1200


def test_claude_code_advisor_pairing():
    main = resolve("workhorse")  # mid tier
    assert adv.resolve_advisor(main, "claude-code:haiku") is None  # weaker: not attached
    assert adv.resolve_advisor(main, "claude-code:sonnet").tier == "mid"


def test_cli_dry_run_for_claude_agent(fake_claude):
    env = dict(os.environ, ARCCODE_NO_AUTODETECT="1")
    out = subprocess.run([sys.executable, "-m", "arccode.cli", "run", "do it", "-a", "claude",
                          "--dry-run", "--json"], capture_output=True, text=True, env=env,
                         check=False)
    plan = json.loads(out.stdout)
    assert plan["runtime"] == "claude-code" and plan["model"] == "sonnet"
    assert plan["claude_bin"].endswith("claude")
    assert fake_claude() == []  # dry run never starts Claude Code
