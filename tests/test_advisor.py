"""Advisor, retry/stop escalation, tier routing, and worktree isolation.

The agent loop, tools, orchestrator and git are real; only the two models are
scripted. Calls are dispatched by model id so the executor and the advisor each
get their own script and their call counts can be checked separately.
"""
import pathlib
import subprocess

import pytest

from arccode import advisor as adv
from arccode import providers
from arccode.agents import Agent, AgentSpec
from arccode.config import resolve
from arccode.orchestrator import Orchestrator
from arccode.providers.base import Completion, Message, ToolCall
from arccode.router import route
from arccode.tools import Ctx

PKG = pathlib.Path(__file__).resolve().parent.parent / "src" / "arccode"
EXEC = "workhorse"
ADVISOR = "frontier-reason"
FAIL_CMD = "python -c \"import sys; print('AssertionError: login returned 500'); sys.exit(1)\""


class Scripted:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def complete(self, *, model, system, messages, tools, effort="medium", max_out=4096,
                 on_text=None):
        self.calls.append({"system": system, "messages": list(messages),
                           "tools": [t["name"] for t in tools]})
        return self.script.pop(0)


@pytest.fixture
def models(monkeypatch):
    """Install executor + advisor scripts; returns (executor, advisor) fakes."""
    def _install(exec_script, advisor_script=()):
        ex, ad = Scripted(exec_script), Scripted(advisor_script)
        advisor_id = resolve(ADVISOR).id

        def get(model_id):
            return ad if model_id == advisor_id else ex
        import arccode.agents.runtime as rt
        monkeypatch.setattr(providers, "get_provider", get)
        monkeypatch.setattr(rt, "get_provider", get)
        return ex, ad
    return _install


def _ctx(tmp_path):
    return Ctx(cwd=str(tmp_path), agents_dir=str(PKG / "agents" / "registry"),
               skills_dir=str(PKG / "skills" / "registry"), yes=True)


def _spec(**kw):
    base = {"name": "t", "system": "You are a test agent.", "model": EXEC,
            "tools": ["bash", "write_file", "read_file"]}
    base.update(kw)
    return AgentSpec(**base)


def _done(text="done"):
    return Completion(text, [], {"in": 10, "out": 5}, "end")


def _call(i, name, **args):
    return Completion("", [ToolCall(f"c{i}", name, args)], {"in": 10, "out": 5}, "tool_use")


# --- configuration ------------------------------------------------------------

def test_advisor_off_by_default(monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    assert adv.resolve_advisor(resolve(EXEC)) is None


def test_advisor_pairing_rejects_weaker_model(monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", "fast-cheap")
    assert adv.resolve_advisor(resolve(EXEC)) is None
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    assert adv.resolve_advisor(resolve(EXEC)).key == ADVISOR
    # same tier is allowed (a second opinion from an equal model)
    assert adv.resolve_advisor(resolve(ADVISOR)).key == ADVISOR


def test_advisor_auto_and_tier_pick_frontier(monkeypatch):
    for value in ("auto", "tier:frontier"):
        monkeypatch.setenv("ARCCODE_ADVISOR", value)
        assert adv.resolve_advisor(resolve(EXEC)).tier == "frontier"


def test_advisor_unknown_model_raises(monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", "no-such-model")
    with pytest.raises(KeyError):
        adv.resolve_advisor(resolve(EXEC))


def test_route_tier_small_picks_cheap_model():
    d = route("find the config loader", force="tier:small")
    assert d.model.tier == "small"
    with pytest.raises(KeyError):
        route("x", force="tier:huge")


def test_new_agents_load_with_tier_and_isolation():
    from arccode.agents import load_registry
    reg = load_registry(PKG / "agents" / "registry")
    assert reg["scout"].model == "tier:small" and reg["scout"].advisor is False
    assert reg["refs"].model == "tier:small"
    assert reg["auditor"].isolation == "worktree"
    assert reg["coordinator"].advisor is True


# --- helpers --------------------------------------------------------------------

def test_failure_signature():
    assert adv.failure_signature("bash", "(exit 0)\nok") is None
    a = adv.failure_signature("bash", "(exit 1)\nfoo\nError at line 12\n")
    b = adv.failure_signature("bash", "(exit 1)\nbar\nError at line 40\n")
    assert a and a == b  # numbers masked: same error, different line
    assert adv.failure_signature("read_file", "ERROR: no such file") is not None


def test_parse_verdict():
    assert adv.parse_verdict("VERDICT: Revise\nchange x") == "revise"
    assert adv.parse_verdict("no verdict here") == "unknown"


def test_render_transcript_keeps_task_and_recent_turns():
    msgs = [Message("user", "THE TASK")] + [
        Message("assistant", f"turn {i} " + "x" * 500) for i in range(200)]
    out = adv.render_transcript(msgs, max_chars=5_000)
    assert out.startswith("[user]\nTHE TASK")
    assert "turn 199" in out and "turn 0 " not in out
    assert "earlier turns omitted" in out
    assert len(out) < 6_000


# --- loop behavior --------------------------------------------------------------

def test_no_advisor_tool_when_off(models, tmp_path, monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    ex, ad = models([_done()])
    Agent(_spec(), _ctx(tmp_path)).run("hi")
    assert "consult_advisor" not in ex.calls[0]["tools"]
    assert "Advisor" not in ex.calls[0]["system"]
    assert ad.calls == []


def test_agent_can_opt_out_of_advisor(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    ex, _ = models([_done()])
    Agent(_spec(advisor=False), _ctx(tmp_path)).run("hi")
    assert "consult_advisor" not in ex.calls[0]["tools"]


def test_consult_advisor_tool_returns_advice(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    ex, ad = models(
        [_call(1, "consult_advisor", question="Should I split the module?"), _done("ok")],
        [Completion("VERDICT: proceed\nSplit by feature.", [], {"in": 100, "out": 20}, "end")])
    ctx = _ctx(tmp_path)
    agent = Agent(_spec(), ctx)
    assert agent.run("refactor") == "ok"
    assert "consult_advisor" in ex.calls[0]["tools"]
    assert "Advisor" in ex.calls[0]["system"]
    tool_msg = next(m for m in agent.messages if m.role == "tool")
    assert "Split by feature." in tool_msg.content
    # advisor saw the transcript, no tools, and was billed at its own rate
    assert ad.calls[0]["tools"] == []
    assert "Should I split the module?" in ad.calls[0]["messages"][0].content
    assert ctx.advice == [{"reason": "agent asked", "verdict": "proceed", "model": ADVISOR}]
    assert ctx.usage["usd"] > 0


def test_same_error_twice_asks_advisor_then_third_stops(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    _, ad = models(
        [_call(1, "bash", command=FAIL_CMD), _call(2, "bash", command=FAIL_CMD),
         _call(3, "bash", command=FAIL_CMD), _done("report: login keeps returning 500")],
        [Completion("VERDICT: revise\nCheck the session secret first.", [],
                    {"in": 100, "out": 20}, "end")])
    ctx = _ctx(tmp_path)
    agent = Agent(_spec(), ctx)
    out = agent.run("fix the login test")
    tools = [m.content for m in agent.messages if m.role == "tool"]
    assert "[advisor guidance" not in tools[0]
    assert "[advisor guidance, verdict: revise]" in tools[1]
    assert "session secret" in tools[1]
    assert "Stop retrying" in tools[2]
    assert out.startswith("report:")
    assert len(ad.calls) == 1
    # the advisor saw the failing result that triggered it
    assert "login returned 500" in ad.calls[0]["messages"][0].content


def test_retry_limit_applies_without_advisor(models, tmp_path, monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    models([_call(i, "bash", command=FAIL_CMD) for i in range(3)] + [_done("gave up")])
    agent = Agent(_spec(), _ctx(tmp_path))
    assert agent.run("fix it") == "gave up"
    assert "Stop retrying" in [m for m in agent.messages if m.role == "tool"][-1].content


def test_agent_that_ignores_stop_is_cut_off(models, tmp_path, monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    ex, _ = models([_call(i, "bash", command=FAIL_CMD) for i in range(10)])
    agent = Agent(_spec(), _ctx(tmp_path))
    out = agent.run("fix it")
    assert "stopped" in out
    assert len(ex.calls) == 5  # 3 failures, then 2 refused turns
    assert "STOPPED" in [m for m in agent.messages if m.role == "tool"][-1].content


def test_completion_check_sends_agent_back_once(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    _, ad = models(
        [_call(1, "write_file", path="a.py", content="x = 1\n"), _done("first done"),
         _call(2, "write_file", path="a.py", content="x = 2\n"), _done("second done")],
        [Completion("VERDICT: revise\nx must be 2.", [], {"in": 100, "out": 20}, "end")])
    ctx = _ctx(tmp_path)
    agent = Agent(_spec(), ctx)
    assert agent.run("write a.py") == "second done"
    assert (tmp_path / "a.py").read_text() == "x = 2\n"
    assert any(m.role == "user" and "[advisor review" in m.content for m in agent.messages)
    assert len(ad.calls) == 1  # checked once, not again
    assert ctx.advice[0]["reason"] == "completion check"


def test_completion_check_skipped_when_nothing_changed(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    _, ad = models([_done("just an answer")])
    assert Agent(_spec(), _ctx(tmp_path)).run("what is 2+2") == "just an answer"
    assert ad.calls == []


def test_advisor_budget_is_enforced(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)
    monkeypatch.setenv("ARCCODE_ADVISOR_MAX", "1")
    _, ad = models(
        [_call(1, "consult_advisor", question="a"), _call(2, "consult_advisor", question="b"),
         _done()],
        [Completion("VERDICT: proceed\nfine", [], {"in": 1, "out": 1}, "end")])
    agent = Agent(_spec(), _ctx(tmp_path))
    agent.run("x")
    tools = [m.content for m in agent.messages if m.role == "tool"]
    assert "fine" in tools[0] and "budget is used up" in tools[1]
    assert len(ad.calls) == 1


def test_advisor_failure_does_not_break_the_run(models, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCCODE_ADVISOR", ADVISOR)

    class Broken:
        def complete(self, **kw):
            raise ValueError("400 bad request")
    models([_call(1, "consult_advisor", question="a"), _done("carried on")])
    import arccode.providers as p
    advisor_id = resolve(ADVISOR).id
    orig = p.get_provider
    monkeypatch.setattr(p, "get_provider",
                        lambda mid: Broken() if mid == advisor_id else orig(mid))
    assert Agent(_spec(), _ctx(tmp_path)).run("x") == "carried on"


# --- worktree isolation --------------------------------------------------------

def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout


def test_worktree_isolation(models, tmp_path, monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
         "--allow-empty", "-m", "init")
    (repo / "committed.txt").write_text("hi")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "c")
    (repo / "dirty.txt").write_text("uncommitted")

    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "iso.md").write_text(
        "---\nname: iso\ndescription: x\nmodel: workhorse\nisolation: worktree\n"
        "tools: [bash, write_file]\n---\nYou audit.\n")
    ex, _ = models([_call(1, "bash", command="ls; pwd"),
                    _call(2, "write_file", path="scratch.txt", content="audit"),
                    _done("audited")])
    ctx = Ctx(cwd=str(repo), agents_dir=str(agents), yes=True)
    orch = Orchestrator(str(agents), ctx)
    assert orch.spawn("iso", "check it") == "audited"

    first_task = ex.calls[0]["messages"][0].content
    assert "isolated git worktree" in first_task
    listing = ex.calls[1]["messages"][2].content
    assert "committed.txt" in listing and "dirty.txt" not in listing
    assert not (repo / "scratch.txt").exists()  # isolated edits stay out
    assert ctx.touched == set()
    assert _git(repo, "worktree", "list").count("\n") == 1  # cleaned up
    assert ctx.cwd == str(repo)


def test_isolation_outside_git_runs_in_place(models, tmp_path, monkeypatch):
    monkeypatch.delenv("ARCCODE_ADVISOR", raising=False)
    agents = tmp_path / "agents"
    agents.mkdir()
    (agents / "iso.md").write_text(
        "---\nname: iso\ndescription: x\nmodel: workhorse\nisolation: worktree\n---\nx\n")
    ex, _ = models([_done("ok")])
    plain = tmp_path / "plain"
    plain.mkdir()
    orch = Orchestrator(str(agents), Ctx(cwd=str(plain), agents_dir=str(agents), yes=True))
    assert orch.spawn("iso", "t") == "ok"
    assert "NOT isolated" in ex.calls[0]["messages"][0].content
