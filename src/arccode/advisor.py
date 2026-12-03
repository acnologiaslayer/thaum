"""Advisor: a stronger model the working agent consults at decision points.

The executor (the agent doing the work) stays on a cheaper model. At a few
moments - before committing to a plan, when the same error keeps coming back,
and before declaring the task done - it asks a stronger model that reads the
whole transcript and returns a verdict plus short guidance. The advisor never
calls tools and never writes code; the executor applies its advice.

Configuration (all optional, advisor is OFF by default):
  ARCCODE_ADVISOR        catalog key / model id, ``auto`` (best usable model in
                         the frontier tier), ``tier:<name>``, or ``off``
  ARCCODE_ADVISOR_MAX    max advisor calls per agent run (default 3)
  ARCCODE_MAX_SAME_FAILURE  identical failures before the agent is told to stop
                         (default 3; the advisor is consulted at 2)

Pairing rule: an advisor must sit in the same tier as the executor or a higher
one. A weaker advisor is not attached (the same rule Claude Code applies).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import config
from .config import ModelSpec

TIER_RANK = {"local": 0, "small": 1, "mid": 2, "frontier": 3}
_OFF = {"", "off", "none", "no", "0", "false"}

ADVISOR_SYSTEM = """You are the advisor to a coding agent. You see its full
transcript: the task, its messages, every tool call and every tool result.
You do not call tools and you never write code. The agent will apply your advice.

Answer the agent's question in this exact shape:
VERDICT: proceed | revise | stop
<at most 12 short lines: the plan, the correction, or why it should stop>

proceed = the approach (or the finished work) is sound; say what to watch for.
revise  = something is wrong or missing; say exactly what to change and where.
stop    = further attempts are unlikely to work; say what the user must decide.
Base every claim on the transcript. If the evidence is not there, say so."""

ADVISOR_RULES = """
## Advisor
A stronger advisor model is available through the `consult_advisor` tool. It
reads this whole conversation and returns a verdict with short guidance. It is
slower and costs more, so use it only at decision points:
- before committing to a plan for a change that spans several files,
- when the same error has appeared twice,
- before declaring a non-trivial task done.
Skip it for small, obvious, single-file changes. If its advice conflicts with
evidence you can see (a file's real contents, a test result), trust the
evidence and say so."""


@dataclass
class Advice:
    verdict: str  # proceed | revise | stop | unknown
    text: str
    model_key: str
    reason: str


def setting() -> str | None:
    val = os.environ.get("ARCCODE_ADVISOR", "").strip()
    return None if val.lower() in _OFF else val


def max_calls() -> int:
    try:
        return max(0, int(os.environ.get("ARCCODE_ADVISOR_MAX", "3")))
    except ValueError:
        return 3


def max_same_failure() -> int:
    try:
        return max(2, int(os.environ.get("ARCCODE_MAX_SAME_FAILURE", "3")))
    except ValueError:
        return 3


def resolve_advisor(main: ModelSpec, value: str | None = None) -> ModelSpec | None:
    """Pick the advisor model for an executor, or None if off/unpaired.

    Raises KeyError for an unknown explicit model so the CLI can report it.
    """
    value = setting() if value is None else value
    if not value or value.lower() in _OFF:
        return None
    if value.startswith("claude-code:"):
        from .claude_code import spec_for
        spec = spec_for(value.split(":", 1)[1] or "opus")
    elif value == "auto":
        from .router import pick_tier
        spec = pick_tier("frontier", "advise on a plan", strict=True)
    elif value.startswith("tier:"):
        from .router import pick_tier
        spec = pick_tier(value.split(":", 1)[1], "advise on a plan", strict=True)
    else:
        spec = config.resolve(value)
    if spec is None:
        return None
    if TIER_RANK.get(spec.tier, 0) < TIER_RANK.get(main.tier, 0):
        return None  # advisor weaker than the executor: not attached
    return spec


def _short(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f" ...[{len(text) - limit} chars cut]"


def render_transcript(messages, max_chars: int = 60_000) -> str:
    """Flatten the conversation for the advisor, keeping the start and the tail.

    The first message (the task) is always kept; older middle turns are dropped
    first when the transcript is over budget, because recent turns matter most.
    """
    lines = []
    for m in messages:
        if m.role == "tool":
            lines.append(f"[tool result]\n{_short(m.content, 2_000)}")
        elif m.role == "assistant":
            calls = "".join(f"\n  -> {c.name}({_short(str(c.args), 400)})" for c in m.tool_calls)
            lines.append(f"[agent]\n{_short(m.content, 3_000)}{calls}")
        else:
            lines.append(f"[{m.role}]\n{_short(m.content, 6_000)}")
    if not lines:
        return ""
    head, tail = lines[0], lines[1:]
    budget = max_chars - len(head)
    kept: list[str] = []
    for chunk in reversed(tail):
        if budget - len(chunk) < 0:
            kept.append(f"[... {len(tail) - len(kept)} earlier turns omitted ...]")
            break
        kept.append(chunk)
        budget -= len(chunk)
    return "\n\n".join([head, *reversed(kept)])


_VERDICT = re.compile(r"verdict\s*:\s*(proceed|revise|stop)", re.IGNORECASE)


def parse_verdict(text: str) -> str:
    m = _VERDICT.search(text or "")
    return m.group(1).lower() if m else "unknown"


def consult(spec: ModelSpec, *, question: str, messages, ctx, reason: str,
            effort: str = "high") -> Advice:
    """Ask the advisor model once. Usage is added to ctx.usage."""
    from . import providers
    from .providers.base import Message
    from .resilience import RetryPolicy, complete_resilient

    prompt = (f"Why you are being consulted: {reason}\n\n"
              f"The agent asks: {question}\n\n"
              f"=== transcript ===\n{render_transcript(messages)}")
    if spec.provider == "claude-code":
        return _consult_claude_code(spec, prompt, ctx, reason, effort)
    comp, used = complete_resilient(
        providers_and_models=[(providers.get_provider(spec.id), spec)],
        system=ADVISOR_SYSTEM, messages=[Message("user", prompt)], tools=[],
        effort=effort, policy=RetryPolicy())
    usage = comp.usage or {}
    ctx.usage["in"] += usage.get("in", 0)
    ctx.usage["out"] += usage.get("out", 0)
    ctx.usage["usd"] += (usage.get("in", 0) / 1e6 * used.in_cost
                         + usage.get("out", 0) / 1e6 * used.out_cost)
    advice = Advice(parse_verdict(comp.text), (comp.text or "").strip(), used.key, reason)
    ctx.advice.append({"reason": reason, "verdict": advice.verdict, "model": used.key})
    return advice


def _consult_claude_code(spec: ModelSpec, prompt: str, ctx, reason: str,
                         effort: str) -> Advice:
    """Advisor through the user's own `claude` CLI, with every tool disabled."""
    from . import claude_code as cc
    res = cc.run(prompt, cwd=ctx.cwd, model=spec.id[len(cc.PREFIX):],
                 system=ADVISOR_SYSTEM, tools="", permission_mode="dontAsk",
                 max_turns=1, effort=effort)
    if res.is_error:
        raise RuntimeError(res.text)
    ctx.usage["in"] += res.usage["in"]
    ctx.usage["out"] += res.usage["out"]
    advice = Advice(parse_verdict(res.text), res.text.strip(), spec.key, reason)
    ctx.advice.append({"reason": reason, "verdict": advice.verdict, "model": spec.key})
    return advice


# --- failure tracking (the deterministic part of escalation) -----------------

_EXIT = re.compile(r"^\(exit (\d+)")
_ERRLINE = re.compile(r"(error|failed|traceback|exception|cannot|not found)", re.IGNORECASE)


def failure_signature(tool_name: str, result: str) -> str | None:
    """A stable key for a failed tool result, or None if it did not fail.

    Numbers are masked so the same error with a different line number or
    timing still counts as a repeat.
    """
    r = result or ""
    failed = r.startswith(("ERROR", "BLOCKED"))
    m = _EXIT.match(r)
    if m and m.group(1) != "0":
        failed = True
    if not failed:
        return None
    body = [ln.strip() for ln in r.splitlines()[1 if m else 0:] if ln.strip()]
    key = next((ln for ln in body if _ERRLINE.search(ln)), body[-1] if body else r[:200])
    return f"{tool_name}:{re.sub(r'[0-9]+', '#', key)[:200]}"
