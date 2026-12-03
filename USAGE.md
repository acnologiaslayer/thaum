# thaum Usage Guide

A practical, task-oriented guide to using thaum. For install and a high-level
overview see the [README](README.md); this document goes command by command and
covers real workflows.

- [Install & first run](#install--first-run)
- [Authentication](#authentication)
- [Choosing a model (the router)](#choosing-a-model-the-router)
- [Running tasks](#running-tasks)
- [Interactive chat](#interactive-chat)
- [Agents](#agents)
- [Skills](#skills)
- [Sessions](#sessions)
- [Spawning & orchestration](#spawning--orchestration)
- [MCP servers](#mcp-servers)
- [Hooks](#hooks)
- [Slash commands](#slash-commands)
- [Configuration reference](#configuration-reference)
- [Recipes](#recipes)
- [Troubleshooting](#troubleshooting)

---

## Install & first run

```bash
pipx install thaum          # isolated global CLI (recommended)
# or: pip install thaum

thaum version               # confirm it works
thaum --help                # list all commands
```

Point it at a provider (any one is enough):

```bash
export ANTHROPIC_API_KEY=...   # or OPENAI_API_KEY / OPENROUTER_API_KEY
# or run fully local with Ollama at http://localhost:11434 (no key)
# or log in with OAuth: thaum auth login openai
```

First task:

```bash
thaum run "List the Python files in this repo and summarize what each does"
```

thaum classifies the task, picks a model, runs a tool loop (reading files,
running commands), and prints the result plus token/cost accounting.

---

## Authentication

thaum resolves credentials **per provider**, in this order:

1. **API key** from the environment (always wins):
   `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`. Ollama needs none.
2. **OAuth login** (OpenAI, GitHub and other providers that allow it):

```bash
thaum auth login openai          # PKCE browser flow + local callback
thaum auth login github --device # headless / SSH: device-code flow
thaum auth status                # who am I logged in as
thaum auth logout openai
```

Tokens live in `~/.thaum/credentials.json` (mode 0600) and refresh
automatically. OAuth clients are issued by each provider, so set your
`client_id` and any endpoint overrides in `~/.thaum/oauth.json`:

```json
{
  "providers": {
    "openai": {
      "auth_url": "https://auth.openai.com/authorize",
      "token_url": "https://auth.openai.com/oauth/token",
      "client_id": "YOUR_CLIENT_ID",
      "scopes": ["openid", "profile", "offline_access"]
    }
  }
}
```


### Claude (Anthropic)

thaum doesn't sign in to Claude accounts: Anthropic doesn't allow third-party
tools to use Claude.ai logins or tokens. Use either:

- **An API key**: `export ANTHROPIC_API_KEY=...` (billed per token).
- **Your Claude subscription, through Claude Code.** Install the official
  `claude` CLI and sign in there once. thaum then runs that unmodified CLI
  and never sees your login:

```bash
thaum run -a claude "add input validation to the signup form"   # Claude Code does the task
thaum run "..." --advisor claude-code:opus                        # Opus advisor via Claude Code
thaum doctor                                                      # checks that `claude` is found
```

The `claude` agent runs Claude Code's own tools and loop, so it acts like a
specialist you hand a task to, not a model inside thaum's loop. It starts in
`dontAsk` mode (anything needing approval is denied); pass `-y` for
`acceptEdits`. By default thaum hides `ANTHROPIC_API_KEY` from Claude Code so
your subscription login is used; set `THAUM_CLAUDE_CODE_USE_API_KEY=1` to
pass it through. Subscription limits assume ordinary individual use, so heavy
automated loops can hit them.

---

## Choosing a model (the router)

By default thaum picks the model for you from the task's **intent** and
**complexity**, balanced against **capability, cost, and latency**.

See the decision without running anything:

```bash
thaum whichmodel "summarize every file in src/"
# -> bulk-read (cheap/fast): intent=bulk_read ...

thaum whichmodel "design a fault-tolerant migration for the cache layer"
# -> frontier: intent=design complexity=high ...
```

Inspect and price the catalog:

```bash
thaum models
```

Routing policy (tunable in `config.py`):

| Intent | Model tier | Why |
|---|---|---|
| bulk read / summarize | small / cheap | high volume, low stakes |
| implement | mid workhorse | good tools + code, moderate cost |
| design / debug / review | frontier | needs strong reasoning |
| chat | small | latency matters |

Override the router for any run with `-m`:

```bash
thaum run "fix the failing test" -m workhorse      # a catalog key
thaum run "quick question" -m openai:gpt-5-mini    # or a full provider id
```

Add or change models with a YAML override:

```yaml
# my-models.yaml
models:
  fast:
    id: "openai:gpt-5-mini"
    provider: openai
    tier: small
    in_cost: 0.15
    out_cost: 0.6
    ctx: 128000
    strengths: [speed, cheap, tools]
```

```bash
THAUM_CONFIG=my-models.yaml thaum run "..." -m fast
```

---

## Running tasks

```bash
thaum run "<task>" [options]
```

| Flag | Meaning |
|---|---|
| `-a, --agent <name>` | Agent to use (default `coordinator`). |
| `-m, --model <key/id>` | Force a model, bypassing the router. |
| `-p, --profile <name>` | Apply a saved profile's defaults (overrides the active one). |
| `-y, --yes` | Auto-approve "danger" tools (writes, bash). Use in CI/non-interactive. |
| `-v, --verbose` | Show the routing decision and each tool call. |
| `-s, --session <id>` | Persist/resume a session (`new` starts one). |
| `--cwd <dir>` | Working directory for file/shell tools. |
| `--no-mcp` | Skip connecting MCP servers this run. |
| `--max-steps <n>` | Cap the tool loop (default 40). |
| `-q, --quiet` | Print only the final result (no summary/spinner). Good for pipes. |
| `--json` | Emit a JSON object: `result`, `agent`, `files_changed`, `usage`, `session`. |
| `--dry-run` | Plan only: show routing, agent, model, tools, and cost estimate. No LLM call, no writes. |

Examples:

```bash
# implement + verify, auto-approving tool use
thaum run "Add a --json flag to the export command and add a test" -a implementer -y

# see exactly what it is doing
thaum run "Why does the build fail?" -a debugger -v

# keep it read-only and cheap
thaum run "Summarize the architecture" -a researcher

# scripting: capture just the answer, or parse structured output
answer=$(thaum run "Return the current version string" -q)
thaum run "List the top 3 risks" --json | jq -r '.result'

# preview the plan (routing, model, tools, cost) without spending anything
thaum run "Refactor the auth module and add tests" -a implementer --dry-run
thaum run "Design a rate limiter" -m workhorse --dry-run --json | jq .cost_estimate_usd
```

Each run prints token counts and estimated USD at the end. On a terminal the
reply also **streams in live** as it is generated (disabled by `-q`, `--json`,
or when output is piped).

### Dry run (plan without spending)

`--dry-run` resolves everything a real run would (the routed or pinned model,
the agent's tool set, and a cost estimate) but makes **no model call and writes
nothing**. It mirrors runtime fallback, so if a pinned model's provider is not
usable it shows the model you would actually get. Pair with `--json` for CI
budgeting or pre-flight checks.

---

## Interactive chat

A REPL that keeps context across turns:

```bash
thaum chat                     # coordinator by default
thaum chat -a architect -v
```

Type `/exit` (or `/quit`) to leave. Every message routes and runs like `run`.
Replies **stream in live** (token by token) when your terminal supports it, and
each turn shows running token/cost totals. In-chat commands: `/agent`, `/model`,
`/agents`, `/models`, `/cost`, `/clear`, `/help`.

---

## Agents

Agents are Markdown files with frontmatter. List what ships:

```bash
thaum agents
```

Built-ins: `coordinator` (default entry), `implementer`, `architect`,
`debugger`, `researcher`, `reviewer`, each pinned to a sensible model tier.

Create your own by dropping a file in the agents registry (or set
`THAUM_AGENTS_DIR` to your own folder):

```markdown
---
name: sql-tuner
description: Use for slow queries, indexes, and query plans.
model: frontier-reason      # a catalog key, a full id, or "auto"
effort: high
tools: [read_file, bash, grep, web_search]
skills: [git-commit]
---
You are a Postgres performance expert. Reproduce the slow query, read the plan,
propose an index or rewrite, and verify the improvement with EXPLAIN ANALYZE.
```

Then:

```bash
thaum run "The orders report takes 8s" -a sql-tuner -v
```

An agent can also build another agent at runtime via the `build_agent` tool.

---

## Skills

Skills are reusable instruction packs with **progressive disclosure**: their
one-line descriptions are always in context; the full body loads only when the
agent calls `load_skill`.

```bash
thaum skills                   # list available skills
```

Add one at `skills/registry/<name>/SKILL.md` (or `THAUM_SKILLS_DIR`):

```markdown
---
name: api-review
description: Use when reviewing REST API changes. Triggers on endpoint, route, OpenAPI.
---
# API Review
Check: versioning, auth on every route, pagination, error shapes, idempotency,
and that the OpenAPI spec matches the handlers.
```

Import an external skill folder with the `import_skill` tool, or have an agent
author one with `build_skill`.

---

## Sessions

Sessions persist an agent's full message history so you can resume later.

```bash
thaum run "Start reviewing the auth module" -s new
# prints: session 20260809-...    (note the id)

thaum run "Now check the token refresh path" -s 20260809-...
thaum sessions                 # list saved sessions with turn counts + cost
```

History is stored at `~/.thaum/sessions/<id>.json`. Resuming feeds the prior
turns back to the model, so it remembers the earlier context.

---

## Spawning & orchestration

The coordinator can decompose work and delegate to specialists, each routed to
its own model. You can also invoke a specialist directly:

```bash
thaum spawn debugger "pytest fails in test_auth with a KeyError" -v
thaum spawn researcher "Summarize how sessions are stored"
```

Inside a run, the coordinator uses the `spawn_agent` tool to fan out subtasks
(e.g. researcher to gather context, implementer to change code, reviewer to
check it). Spawns are depth-limited to avoid runaway trees.

---

## Advisor & tiered agents

Run the main agent on a mid-tier model, keep lookups on a cheap tier, and let a
stronger **advisor** model weigh in only at decision points. The advisor reads
the whole transcript (every tool call and result), replies with
`VERDICT: proceed | revise | stop` plus short guidance, and never writes code.

```bash
thaum run "migrate auth to the new session store" -m workhorse --advisor frontier-reason
thaum run "..." --advisor auto            # best usable frontier-tier model
thaum run "..." --advisor claude-code:opus  # via your own Claude Code login
thaum run "..." --advisor off             # turn it off for one run
thaum run "..." --advisor frontier-reason --dry-run   # see what would be attached
```

The advisor is **off by default**. To make it your default, put it in a profile:

```bash
thaum profile set work --env THAUM_ADVISOR=auto --activate
```

When the advisor is consulted:

| Moment | Who decides |
|---|---|
| Before a multi-file plan, or any time it is unsure | The agent, through the `consult_advisor` tool |
| The **same failure twice** (same error, numbers ignored) | thaum, automatically; the advice is attached to the failing tool result |
| Before finishing, if the run changed files | thaum, once; `revise` sends the agent back to fix it |

Guard rails, with or without an advisor:

- **Same failure 3 times → stop.** The agent is told to stop retrying and report
  what it tried. If it keeps calling tools, the run ends after two more turns.
  Change the limit with `THAUM_MAX_SAME_FAILURE`.
- **Budget:** at most `THAUM_ADVISOR_MAX` (default 3) advisor calls per agent run.
- **Pairing:** the advisor must be in the same tier as the main model or a higher
  one. A weaker advisor is not attached (`--dry-run` shows this).
- **Failures are soft:** if the advisor call errors, the run continues without it.
- Advisor tokens are billed at the advisor model's rates and are included in the
  run's cost summary (`advisor consulted Nx`, and `advisor_calls` in `--json`).

Tiered agents that ship with thaum:

| Agent | Model | Job |
|---|---|---|
| `scout` | `tier:small` | Read-only repo mapping: where is X, how is it laid out |
| `refs` | `tier:small` | Every definition, call site and string use of a symbol |
| `auditor` | `tier:small` | Runs tests/lint and reviews the diff in an isolated git worktree; reports, never fixes |

`model: tier:<local|small|mid|frontier>` picks the best usable model in that
tier, so one agent file works whatever providers you have connected. Agents can
also set `advisor: false` (cheap scouts do) and `isolation: worktree`.

> The auditor's worktree is a checkout of `HEAD`: **commit before spawning it**,
> or it will not see your changes. Outside a git repo it runs in place and says so.

---

## MCP servers

thaum is an MCP client. Declare servers in `~/.thaum/mcp.json`:

```json
{
  "servers": {
    "fs": {
      "command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", "."]
    }
  }
}
```

```bash
thaum mcp                      # list connected servers and their tools
```

Each MCP tool is exposed to agents as `mcp__<server>__<tool>`. Disable for a run
with `--no-mcp`.

---

## Hooks

Shell commands that fire on tool lifecycle events. Config in
`~/.thaum/hooks.json` or `./.thaum/hooks.json`:

```json
{
  "PreToolUse": [
    { "match": "bash", "command": "case \"$0\" in *'rm -rf'*) exit 2;; esac" }
  ],
  "PostToolUse": [
    { "match": "write_file", "command": "echo 'file written' >> ~/.thaum/audit.log" }
  ]
}
```

A non-zero exit on `PreToolUse` **blocks** the tool. Use it for guardrails,
auditing, or formatting after writes.

---

## Slash commands

Reusable prompt templates. Create `./.thaum/commands/<name>.md`:

```markdown
Review $ARGUMENTS for security issues, then list blocking findings only.
```

Then in a run or chat, `/review the login flow` expands to the template with
`$ARGUMENTS` replaced.

---

## Shell completion

Tab-complete commands, flags, agent names, and model keys in your shell.

```bash
# one-shot install (auto-detects your shell from $SHELL)
thaum completion --install

# or target a shell explicitly
thaum completion bash --install
thaum completion zsh  --install
thaum completion fish --install
```

Restart your shell (or `source ~/.bashrc`) and press `<Tab>`:

```bash
thaum run --agent <Tab>       # -> architect coordinator debugger implementer ...
thaum run -m ollama/<Tab>     # -> model keys from the live catalog
thaum <Tab>                   # -> run chat agents skills models doctor ...
```

Agent and model suggestions are **dynamic**: they reflect your current agents
directory and the connected-provider catalog. To inspect or redirect the raw
script instead of installing, run `thaum completion bash` (prints to stdout).

---

## Profiles

Profiles are named bundles of run defaults, so you can switch whole setups with
one flag instead of repeating `--agent`, `--model`, `--cwd`, `-y`, and env vars.
One profile can be **active** (applied automatically); explicit CLI flags always
win over it.

```bash
# create profiles (only the flags you pass are stored)
thaum profile set local -a researcher -m ollama/qwen2.5-3b --activate
thaum profile set work  -a implementer --yes -e THAUM_CONFIG=~/work/thaum.yaml

thaum profile list         # show all; the active one is marked ●
thaum profile show work    # print one profile as JSON
thaum profile use local    # make 'local' the active default
thaum profile clear        # no active profile (built-in defaults)
thaum profile delete work
```

Use them on a run or chat:

```bash
thaum run "triage this failure"           # uses the active profile
thaum run "triage this failure" -p work   # force a specific profile
thaum run "triage this failure" -a debugger  # CLI flag still overrides
```

Precedence (highest first): **explicit CLI flag → `-p <name>` → active profile →
built-in default**. The env override `THAUM_PROFILE=<name>` selects the active
profile for a single invocation. A profile's `env` values are exported only when
not already set, and setting `THAUM_CONFIG` in a profile reloads the catalog so
its models are available immediately.

Stored at `$THAUM_HOME/profiles.json` (default `~/.thaum/profiles.json`).

---

## Configuration reference

| Path / var | Purpose |
|---|---|
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY` | Provider API keys. |
| `THAUM_CONFIG` | YAML file adding/overriding models. |
| `THAUM_AGENTS_DIR` | Extra agents directory. |
| `THAUM_SKILLS_DIR` | Extra skills directory. |
| `THAUM_HOME` | Base dir (default `~/.thaum`). |
| `THAUM_PROFILE` | Select the active profile for one invocation. |
| `THAUM_ADVISOR` | Advisor model: catalog key/id, `auto`, `tier:<name>`, `claude-code:<model>`, or `off` (default). |
| `THAUM_ADVISOR_MAX` | Max advisor calls per agent run (default 3). |
| `THAUM_MAX_SAME_FAILURE` | Identical failures before the agent is told to stop (default 3). |
| `THAUM_CLAUDE_BIN` | Path to the `claude` CLI (default: found on `PATH`). |
| `THAUM_CLAUDE_CODE_USE_API_KEY` | `1` passes `ANTHROPIC_API_KEY` to Claude Code (default: hidden, so your own login is used). |
| `THAUM_CLAUDE_CODE_TIMEOUT` | Seconds before a Claude Code run is stopped (default 1800). |
| `~/.thaum/profiles.json` | Saved profiles + active pointer. |
| `~/.thaum/credentials.json` | OAuth tokens (0600). |
| `~/.thaum/oauth.json` | OAuth client config per provider. |
| `~/.thaum/mcp.json` | MCP servers. |
| `~/.thaum/hooks.json` | Global hooks. |
| `./.thaum/hooks.json` | Project hooks. |
| `./.thaum/commands/*.md` | Slash commands. |
| `~/.thaum/sessions/*.json` | Saved sessions. |

---

## Recipes

**Fully local, private, no keys:**
```bash
ollama pull qwen2.5-coder
THAUM_CONFIG=examples/ollama-local.yaml thaum run "refactor utils.py" -m qwen-small -y
```

**CI check (non-interactive, auto-approve, fail loudly):**
```bash
thaum run "Run the test suite and report failures" -a debugger -y --no-mcp
```

**Cheap bulk digest of a big repo:**
```bash
thaum run "Summarize each module under src/ in one line" -a researcher
```

**Design then implement in one session:**
```bash
thaum run "Design a rate limiter for 10k rps" -a architect -s new
thaum run "Now implement the design you proposed" -a implementer -s <id> -y
```

---

## Troubleshooting

**"No credentials for <provider>"** — set the API key env var or
`thaum auth login <provider>`. For local use, start Ollama.

**"provider call failed (... 4xx/410)"** — the model id is wrong or retired.
Check `thaum models` and your `THAUM_CONFIG`; override with `-m`.

**A tool is blocked** — a hook or the built-in destructive-command guard
stopped it. Check `~/.thaum/hooks.json`. Danger tools also need `-y` (or an
interactive `y`) to run.

**Nothing happens / loops to max steps** — raise `--max-steps`, or use `-v` to
see where the loop stalls. A weak local model may not emit tool calls reliably;
try a stronger model with `-m`.

**Cost surprise** — every run prints tokens and USD. Route bulk work to cheap
models (`-a researcher` or `-m <small>`), and check `thaum whichmodel`.
