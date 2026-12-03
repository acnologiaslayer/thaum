"""Orchestrator: spawn agents, fan out subtasks, join results (a swarm)."""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import subprocess
import tempfile

from .agents import Agent, load_registry
from .agents.loader import AgentSpec


class Orchestrator:
    def __init__(self, agents_dir: str, ctx, verbose: bool = False):
        self.agents_dir = agents_dir
        self.ctx = ctx
        self.verbose = verbose
        self.registry: dict[str, AgentSpec] = load_registry(agents_dir)

    def reload_agents(self) -> None:
        self.registry = load_registry(self.agents_dir)

    def get(self, name: str) -> AgentSpec | None:
        return self.registry.get(name)

    def spawn(self, agent_name: str, task: str, model: str | None = None,
              parent_ctx=None) -> str:
        spec = self.registry.get(agent_name)
        if not spec:
            return f"ERROR: no agent named {agent_name!r}. Available: {list(self.registry)}"
        if model:
            spec = spec.with_model(model)
        base = parent_ctx or self.ctx
        child = base.child()
        child.orchestrator = self
        child.skills = base.skills
        child.memory = base.memory
        with _isolated(spec, child) as note:
            result = Agent(spec, child, self.verbose).run(note + task if note else task)
        # bubble usage up to parent
        for k in ("in", "out", "usd"):
            base.usage[k] += child.usage[k]
        return result

    def fan_out(self, jobs: list[tuple[str, str]], max_workers: int = 4) -> dict:
        results: dict[str, str] = {}
        with cf.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = {ex.submit(self.spawn, a, t): (a, t) for a, t in jobs}
            for fut in cf.as_completed(futs):
                a, t = futs[fut]
                try:
                    results[f"{a}: {t[:40]}"] = fut.result()
                except Exception as e:  # noqa: BLE001
                    results[f"{a}: {t[:40]}"] = f"ERROR: {e}"
        return results


@contextlib.contextmanager
def _isolated(spec: AgentSpec, ctx):
    """Run an agent with `isolation: worktree` in a throwaway git worktree.

    The worktree is a detached checkout of HEAD, so it holds committed work
    only: commit (or stash-commit) before spawning an isolated auditor. Its
    edits never touch your checkout and the worktree is removed afterwards.
    Outside a git repo the agent simply runs in place.
    """
    if spec.isolation != "worktree":
        yield ""
        return
    top = subprocess.run(["git", "-C", ctx.cwd, "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=False)
    if top.returncode != 0:
        yield "[note: not a git repo, so this run is NOT isolated]\n\n"
        return
    root = top.stdout.strip()
    path = tempfile.mkdtemp(prefix="arccode-wt-")
    add = subprocess.run(["git", "-C", root, "worktree", "add", "--detach", path, "HEAD"],
                         capture_output=True, text=True, check=False)
    if add.returncode != 0:
        yield f"[note: could not create a worktree ({add.stderr.strip()}); NOT isolated]\n\n"
        return
    old_cwd, old_touched = ctx.cwd, ctx.touched
    ctx.cwd, ctx.touched = path, set()
    try:
        yield (f"[you are in an isolated git worktree at {path}, a checkout of HEAD; "
               "uncommitted changes in the main checkout are not here]\n\n")
    finally:
        ctx.cwd, ctx.touched = old_cwd, old_touched
        subprocess.run(["git", "-C", root, "worktree", "remove", "--force", path],
                       capture_output=True, text=True, check=False)
