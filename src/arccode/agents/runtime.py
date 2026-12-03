"""The agent runtime loop (ReAct): call model, run tools, repeat until done."""
from __future__ import annotations

from rich.console import Console

from .. import advisor as adv
from ..config import MODELS, MODELS_BY_ID
from ..providers import Message, get_provider
from ..resilience import RetryPolicy, complete_resilient
from ..router import route
from ..tools import DEFAULT_TOOLS, REGISTRY, tool_schemas
from .loader import AgentSpec

console = Console(stderr=True)


def _fallback_models(primary):
    """Ordered candidate models: primary first, then other usable providers,
    cheapest tiers first, so a rate-limited primary can fail over gracefully."""
    from ..router import _usable_provider
    seen = {primary.id}
    ordered = [primary]
    tier_rank = {"small": 0, "local": 1, "mid": 2, "frontier": 3}
    for spec in sorted(MODELS.values(), key=lambda s: tier_rank.get(s.tier, 9)):
        if spec.id in seen:
            continue
        if _usable_provider(spec.provider):
            ordered.append(spec)
            seen.add(spec.id)
    return ordered


def _friendly_error(model_id: str, err: Exception, msg: str) -> str:
    """Turn a raw provider error into an actionable message for the user."""
    low = (str(err) + " " + msg).lower()
    provider = model_id.split(":", 1)[0] if ":" in model_id else model_id
    if "429" in low or "rate_limit" in low or "rate limit" in low:
        return (f"Rate limited by {provider} (all fallbacks busy too). "
                f"Wait a moment and retry, or connect another service: arccode providers")
    if "401" in low or "invalid" in low and "key" in low or "unauthorized" in low:
        return (f"Authentication failed for {provider}. Check the API key, "
                f"or run: arccode auth login {provider}")
    if "no credentials" in low:
        return msg  # already actionable from the provider adapter
    if "insufficient" in low or "quota" in low or "billing" in low:
        return (f"{provider} quota/billing issue. Check your account, or switch "
                f"to a free service: arccode providers")
    if "timeout" in low or "timed out" in low or "connection" in low:
        return (f"Network problem reaching {provider}. Check your connection, "
                f"or use a local model (run `ollama serve`).")
    return f"Couldn't reach {provider} ({msg}). Run `arccode doctor` to check your setup."


def _friendly_tool(call) -> str:
    """Turn a tool call into a short human-readable status line."""
    a = call.args or {}
    name = call.name
    path = a.get("path") or a.get("file") or ""
    short = path.split("/")[-1] if path else ""
    mapping = {
        "read_file": f"reading {short}" if short else "reading a file",
        "write_file": f"writing {short}" if short else "writing a file",
        "edit_file": f"editing {short}" if short else "editing a file",
        "multi_edit": f"editing {short}" if short else "editing a file",
        "list_dir": "listing files",
        "glob": "searching for files",
        "grep": f"searching for '{a.get('pattern', '')}'",
        "bash": f"running: {str(a.get('command', ''))[:40]}",
        "web_fetch": "fetching a web page",
        "web_search": f"searching the web for '{a.get('query', '')}'",
        "spawn_agent": f"delegating to {a.get('agent', 'an agent')}",
        "load_skill": f"loading skill {a.get('name', '')}",
    }
    return mapping.get(name, f"running {name}")


class Agent:
    def __init__(self, spec: AgentSpec, ctx, verbose: bool = False,
                 history: list[Message] | None = None, on_status=None, on_text=None):
        self.spec = spec
        self.ctx = ctx
        self.verbose = verbose
        self.messages: list[Message] = list(history) if history else []
        # on_status(text): optional callback for live step feedback (spinner).
        self.on_status = on_status or getattr(ctx, "on_status", None)
        # on_text(delta): optional callback to stream assistant text live.
        self.on_text = on_text or getattr(ctx, "on_text", None)
        # Advisor state, set up per run() once the executor model is known.
        self.advisor_spec = None
        self._advice_left = 0
        self._fail: dict[str, int] = {}
        self._stop_forced = False

    def _status(self, text: str) -> None:
        if self.on_status:
            try:
                self.on_status(text)
            except Exception:  # noqa: BLE001
                pass

    def _system(self) -> str:
        parts = [self.spec.system]
        if self.ctx.skills:
            idx = self.ctx.skills.index()
            if idx:
                parts.append("\n## Available skills (call load_skill to use)\n" + idx)
        if self.advisor_spec:
            parts.append(adv.ADVISOR_RULES)
        return "\n".join(parts)

    def _consult(self, question: str, reason: str, extra=None):
        """One advisor call within this run's budget. None if unavailable."""
        if not self.advisor_spec or self._advice_left <= 0:
            return None
        self._advice_left -= 1
        self._status(f"consulting advisor ({self.advisor_spec.key})...")
        try:
            advice = adv.consult(self.advisor_spec, question=question,
                                 messages=self.messages + list(extra or []),
                                 ctx=self.ctx, reason=reason)
        except Exception as e:  # noqa: BLE001
            if self.verbose:
                console.print(f"[yellow]advisor unavailable: {e}[/yellow]")
            return None
        if self.verbose:
            console.print(f"[cyan]advisor {advice.model_key} ({reason}): "
                          f"{advice.verdict}[/cyan]")
        return advice

    def _escalate(self, call, result: str) -> str:
        """Retry-or-stop policy for repeated identical failures.

        2nd identical failure: ask the advisor (if configured) and attach its
        guidance to the tool result. Limit reached (default 3): tell the agent
        to stop retrying and report. Guidance rides on the tool result rather
        than a new user turn, so message roles keep alternating.
        """
        if call.name == "consult_advisor":
            return result
        sig = adv.failure_signature(call.name, result)
        if not sig:
            return result
        n = self._fail[sig] = self._fail.get(sig, 0) + 1
        if n >= adv.max_same_failure():
            self._stop_forced = True
            return (result + f"\n\n[arccode] This same failure has now happened {n} times. "
                    "Stop retrying. Do not call more tools. Reply with a short report: "
                    "what you tried, what failed, and what you suspect.")
        if n == 2:
            advice = self._consult(
                f"This failure has happened twice:\n{sig}\nWhat should I do differently?",
                "same error twice",
                extra=[Message("tool", result, tool_call_id=call.id)])
            if advice:
                note = f"\n\n[advisor guidance, verdict: {advice.verdict}]\n{advice.text}"
                if advice.verdict == "stop":
                    self._stop_forced = True
                    note += ("\n[arccode] The advisor says stop. Do not call more tools; "
                             "report to the user.")
                return result + note
        return result

    def _run_claude_code(self, task: str, max_steps: int) -> str:
        """Hand the whole task to the user's own `claude` CLI (runtime: claude-code)."""
        from .. import claude_code as cc
        opts = self.spec.claude_code or {}
        model = self.spec.model or opts.get("model") or "sonnet"
        mode = opts.get("permission_mode") or ("acceptEdits" if self.ctx.yes else "dontAsk")
        self._status(f"Claude Code ({model}) is working...")
        if self.verbose:
            console.print(f"[dim]agent={self.spec.name} runtime=claude-code model={model} "
                          f"permission_mode={mode}[/dim]")
        if self.ctx.hooks:
            allowed, msg = self.ctx.hooks.fire("PreToolUse", "claude_code", task[:2000])
            if not allowed:
                return f"BLOCKED by hook: {msg}"
        self.messages.append(Message("user", task))
        before = cc.snapshot(self.ctx.cwd)
        try:
            res = cc.run(task, cwd=self.ctx.cwd, model=model, append_system=self.spec.system,
                         tools=opts.get("tools"), allowed_tools=opts.get("allowed_tools"),
                         permission_mode=mode,
                         max_turns=opts.get("max_turns") or max_steps,
                         effort=self.spec.effort)
        except cc.ClaudeCodeMissing as e:
            return str(e)
        self.ctx.touched |= cc.touched_between(before, cc.snapshot(self.ctx.cwd), self.ctx.cwd)
        # Tokens count toward the run; dollars don't, since a subscription isn't billed
        # per token (Claude Code's own estimate is shown with -v).
        self.ctx.usage["in"] += res.usage["in"]
        self.ctx.usage["out"] += res.usage["out"]
        if self.verbose:
            console.print(f"[dim]claude-code finished: error={res.is_error} "
                          f"tokens={res.usage} est=${res.cost_estimate:.4f}[/dim]")
        if self.ctx.hooks:
            self.ctx.hooks.fire("PostToolUse", "claude_code", res.text[:2000])
        text = res.text if not res.is_error else f"Claude Code reported an error: {res.text}"
        self.messages.append(Message("assistant", text))
        return text

    def run(self, task: str, max_steps: int = 40) -> str:
        if self.spec.runtime == "claude-code":
            return self._run_claude_code(task, max_steps)
        decision = route(task, force=self.spec.model)
        # If the agent pins a model whose provider isn't usable right now, fall
        # back to credential-aware auto-routing so zero-config runs still work.
        if self.spec.model:
            from ..router import _usable_provider
            if not _usable_provider(decision.model.provider):
                alt = route(task, force=None)
                if _usable_provider(alt.model.provider):
                    if self.verbose:
                        console.print(f"[dim]pinned {decision.model.key} unusable "
                                      f"(no creds); falling back to {alt.model.key}[/dim]")
                    decision = alt
        model_id = decision.model.id
        tool_names = list(self.spec.tools or DEFAULT_TOOLS)

        # Advisor: attach only if configured, allowed for this agent, and at
        # least as strong as the executor.
        self.advisor_spec = None
        if self.spec.advisor:
            try:
                self.advisor_spec = adv.resolve_advisor(decision.model)
            except KeyError:
                self.advisor_spec = None
        self._advice_left = adv.max_calls() if self.advisor_spec else 0
        self._fail = {}
        self._stop_forced = False
        done_checked = False
        stop_turns = 0
        touched_before = len(self.ctx.touched)
        self.ctx.agent = self
        if self.advisor_spec and "consult_advisor" not in tool_names:
            tool_names.append("consult_advisor")
        schemas = tool_schemas(tool_names)

        if self.verbose:
            console.print(f"[dim]agent={self.spec.name} model={decision.model.key} "
                          f"({model_id}) :: {decision.reason}[/dim]")
            if self.advisor_spec:
                console.print(f"[dim]advisor={self.advisor_spec.key} "
                              f"({self.advisor_spec.id}) max_calls={self._advice_left}[/dim]")

        self.messages.append(Message("user", task))
        final = ""
        candidates = [(get_provider(s.id), s) for s in _fallback_models(decision.model)]
        active_id = model_id

        def _log(kind, detail):
            if kind == "retry":
                self._status(f"rate limited, retrying {decision.model.key}...")
            elif kind == "fallback":
                self._status("trying a backup model...")
            if self.verbose:
                color = "yellow" if kind == "retry" else "magenta"
                console.print(f"[{color}]{detail}[/{color}]")

        for step in range(max_steps):
            self._status(f"thinking with {MODELS_BY_ID.get(active_id).key if MODELS_BY_ID.get(active_id) else active_id}...")
            # Stream assistant text live when a sink is attached. Wrap it so the
            # first delta clears the spinner status line before text prints.
            stream_cb = None
            if self.on_text:
                started = {"v": False}

                def stream_cb(delta, _started=started):
                    if not _started["v"]:
                        _started["v"] = True
                        self._status("")
                    try:
                        self.on_text(delta)
                    except Exception:  # noqa: BLE001, S110
                        pass
            try:
                comp, used = complete_resilient(
                    providers_and_models=candidates,
                    system=self._system(), messages=self.messages,
                    tools=schemas, effort=self.spec.effort,
                    policy=RetryPolicy(), on_event=_log, on_text=stream_cb)
            except Exception as e:  # noqa: BLE001
                msg = str(e).splitlines()[0] if str(e) else e.__class__.__name__
                if self.verbose:
                    console.print(f"[red]provider error: {msg}[/red]")
                return _friendly_error(active_id, e, msg)

            # If we failed over to a different model, keep using it first next turn.
            if used.id != active_id:
                active_id = used.id
                candidates = [(get_provider(s.id), s) for s in _fallback_models(used)]
                self._status(f"switched to {used.key}")
                if self.verbose:
                    console.print(f"[magenta]failed over to {used.key} ({used.id})[/magenta]")

            self._account(used.id, comp.usage)

            if comp.text:
                final = comp.text
            self.messages.append(Message("assistant", comp.text, comp.tool_calls))

            if not comp.tool_calls:
                # Completion check: when this run changed files, let the advisor
                # review once before finishing. "revise" sends the agent back.
                changed = len(self.ctx.touched) > touched_before
                if (self.advisor_spec and changed and not done_checked
                        and not self._stop_forced):
                    done_checked = True
                    advice = self._consult(
                        "I believe the task is done. Is it complete and correct?",
                        "completion check")
                    if advice and advice.verdict == "revise":
                        self.messages.append(Message(
                            "user", f"[advisor review before finishing]\n{advice.text}\n\n"
                                    "Address this, verify, then finish."))
                        continue
                return final

            for call in comp.tool_calls:
                if self._stop_forced and call.name != "consult_advisor":
                    result = ("STOPPED: retry limit reached. Do not call tools; "
                              "write your report to the user now.")
                else:
                    result = self._escalate(call, str(self._run_tool(call)))
                self.messages.append(
                    Message("tool", str(result), tool_call_id=call.id))
            if self._stop_forced:
                stop_turns += 1
                if stop_turns > 2:  # it keeps calling tools after being told to stop
                    return final or "(stopped: the same failure kept repeating)"
        return final or "(max steps reached)"

    def _run_tool(self, call) -> str:
        tool = REGISTRY.get(call.name)
        if not tool:
            return f"ERROR: unknown tool {call.name}"
        self._status(_friendly_tool(call))
        if self.verbose:
            console.print(f"[dim]  -> {call.name}({call.args})[/dim]")
        if self.ctx.hooks:
            allowed, msg = self.ctx.hooks.fire("PreToolUse", call.name, str(call.args))
            if not allowed:
                return f"BLOCKED by hook: {msg}"
        if tool.danger and not self.ctx.confirm(call.name, call.args):
            return "DENIED by user/policy"
        try:
            result = tool.handler(call.args, self.ctx)
        except Exception as e:  # noqa: BLE001
            result = f"ERROR in {call.name}: {e}"
        if self.ctx.hooks:
            self.ctx.hooks.fire("PostToolUse", call.name, str(result)[:2000])
        return result

    def _account(self, model_id: str, usage: dict) -> None:
        spec = MODELS_BY_ID.get(model_id)
        self.ctx.usage["in"] += usage.get("in", 0)
        self.ctx.usage["out"] += usage.get("out", 0)
        if spec:
            self.ctx.usage["usd"] += (
                usage.get("in", 0) / 1e6 * spec.in_cost
                + usage.get("out", 0) / 1e6 * spec.out_cost)
