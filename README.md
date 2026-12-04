<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-wordmark-on-dark.svg">
  <img src="docs/logo-wordmark-on-light.svg" alt="Thaum" height="48">
</picture>

**One CLI for every model: a main agent, a stronger advisor, and a swarm of cheap helpers.**

*Thaum*, from the Greek *thauma*, "wonder". Part of the [Arcane suite](#the-arcane-suite).
Formerly **arccode** ([moving from arccode](#moving-from-arccode)).

[![CI](https://github.com/acnologiaslayer/thaum/actions/workflows/ci.yml/badge.svg)](https://github.com/acnologiaslayer/thaum/actions/workflows/ci.yml)
[![Release](https://github.com/acnologiaslayer/thaum/actions/workflows/release.yml/badge.svg)](https://github.com/acnologiaslayer/thaum/actions/workflows/release.yml)
[![PyPI](https://img.shields.io/pypi/v/thaum)](https://pypi.org/project/thaum/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Website: https://acnologiaslayer.github.io/thaum/** (also at http://arcma.dev/thaum/)

📖 **[Usage Guide](USAGE.md)** — command-by-command walkthrough, workflows, and recipes.

Thaum is a multi-provider agent harness. It routes each task to the right
model based on **complexity, cost, performance, and intent**, keeps the main
agent on an affordable model while a **stronger advisor** weighs in at decision
points, sends lookups to **cheap helper agents**, and can **spawn specialists,
load skills, and build new agents and skills** at runtime. It works with any
mix of providers, including free tiers and local models, and with your Claude
subscription through the official Claude Code CLI.

Inspired by the architectures of Claude Code (file-based agents + skills),
jcode (model routing + swarm), and openclaw (clean provider/tool abstraction).

```mermaid
flowchart TB
    U[Task] --> R[Router]
    R -->|picks model| A[Agent Loop]
    A --> P[Provider Adapter]
    P --> M[(Model API)]
    M -->|tool calls| A
    A --> T[Tool Executor]
    A -->|decision points| V[Advisor]
    V -->|verdict + advice| A
    A -->|spawn| S[Helpers: scout / refs / auditor]
    A -->|load| K[Skills]
```

## Features

- **Multi-provider**: Anthropic, OpenAI, Ollama (local), OpenRouter behind one
  normalized interface. Models are hot-swappable.
- **Auth**: API keys, or **OAuth login** (PKCE + device flow, auto-refresh)
  for providers that allow it. Claude works through an API key or through your
  own Claude Code login (see [Claude](#claude-anthropic)).
- **Smart routing**: heuristic classifier scores each model by capability, cost,
  and latency for the task's intent and complexity. Explicit overrides win.
- **Agents as files**: Markdown + YAML frontmatter, auto-discovered. Each agent
  pins a model policy, tool allowlist, and skills.
- **Skills with progressive disclosure**: `SKILL.md` folders; descriptions are
  always indexed, bodies load on demand.
- **Orchestration**: coordinator spawns specialists and fans out subtasks.
- **Advisor**: the main agent stays on a cheaper model; a stronger one reads the
  whole transcript at decision points and answers `proceed`, `revise` or `stop`
  (`--advisor`). It never writes code. See [Advisor](#advisor-and-helper-agents).
- **Retry-or-stop guard**: the same failure three times and the agent stops and
  reports instead of looping.
- **Tiered helpers**: `scout`, `refs` and `auditor` run on the cheapest usable
  model (`model: tier:small`); the auditor checks work in an isolated git worktree.
- **Claude Code runtime**: the `claude` agent hands a task to your installed
  Claude Code, which uses its own login. Thaum never handles Claude credentials.
- **Full toolset**: read/write/edit/multiedit, ls/glob/grep, bash (+background),
  web fetch/search, todo, memory, MCP tools, and meta-tools that build agents
  and skills.
- **MCP client**: connect stdio MCP servers; their tools appear as
  `mcp__<server>__<tool>`.
- **Hooks + slash commands**: PreToolUse/PostToolUse shell hooks; `/command`
  prompt templates.
- **Everyday CLI**: live streaming, resumable sessions, profiles, `--dry-run`
  plans with cost estimates, `doctor`, and shell tab-completion.

## Install

From PyPI (recommended):

```bash
pipx install thaum      # isolated global CLI
pip install thaum       # into the current environment
```

Or one-line install (auto-detects pipx, else an isolated venv):

```bash
curl -fsSL https://acnologiaslayer.github.io/thaum/install.sh | sh
```

Bleeding edge, straight from the repo:

```bash
pipx install git+https://github.com/acnologiaslayer/thaum
```

Uninstall:

```bash
pipx uninstall thaum
# or, if installed via the script:
curl -fsSL https://acnologiaslayer.github.io/thaum/uninstall.sh | sh
```

From a clone (for development):

```bash
git clone https://github.com/acnologiaslayer/thaum && cd thaum
pip install -e .                 # provider SDKs (anthropic, openai) included
pip install -e '.[dev]'          # + pytest/ruff for development
```

> **Releasing:** tagging `v*` runs `.github/workflows/release.yml`, which builds
> the wheel/sdist, publishes to PyPI via trusted publishing, and attaches the
> artifacts to a GitHub Release. Trusted publishing needs a PyPI project named
> `thaum` with a trusted publisher for `acnologiaslayer/thaum` (workflow
> `release.yml`, environment `pypi`). Releases up to 0.5.0 were published as
> `arccode`.

## Free AI services (auto-connect)

thaum connects to **every free AI service it can find, automatically**. On
each run it probes:

- **Ollama** (local, no key) — discovers your installed models live.
- **Groq**, **Google Gemini**, **Cerebras**, **Mistral**, **OpenRouter**,
  **GitHub Models** — connected if their API key is in the environment. All have
  a free tier.
- **OpenAI**, **Anthropic** — connected if their (paid) key is set.

Detected models are added to the catalog, and the router uses them by fitness.
Zero config: if Ollama is running or **any** key is set, thaum works.

```bash
thaum providers        # see what's connected + how to enable the rest
```

Enable a free service by exporting its key (get one from the link `providers` prints):

```bash
export GROQ_API_KEY=...        # console.groq.com/keys
export GEMINI_API_KEY=...      # aistudio.google.com/apikey
export CEREBRAS_API_KEY=...    # cloud.cerebras.ai
export MISTRAL_API_KEY=...     # console.mistral.ai/api-keys
export OPENROUTER_API_KEY=...  # openrouter.ai/keys  (has :free models)
export GITHUB_MODELS_TOKEN=... # github.com/marketplace/models
```

Disable auto-detection with `THAUM_NO_AUTODETECT=1` (falls back to the static
catalog).

## Authentication

Beyond the auto-connect above, thaum accepts two credential types per
provider, checked in this order:

1. **API key** (env var, always wins) — the service key vars above.
2. **OAuth login** (OpenAI, GitHub and other providers that allow it):

```bash
thaum auth login openai          # opens a browser, PKCE + local callback
thaum auth login github --device # headless / SSH: device-code flow
thaum auth status                # show which providers are logged in
thaum auth logout openai
```

Tokens are stored in `~/.thaum/credentials.json` (mode 0600) and are
**refreshed automatically** when they expire. OAuth clients are issued by each
provider, so set your `client_id` (and any endpoint overrides) in
`~/.thaum/oauth.json`:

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

Supported flows: **Authorization Code + PKCE** (RFC 7636) with a loopback
callback, and the **Device Authorization Grant** (RFC 8628) for headless use.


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

## Usage

```bash
thaum run "Add a --json flag to the export command and test it"
thaum run "Design a rate limiter for 10k rps" --agent architect -v
thaum run "Summarize every file in src/" --agent researcher
thaum chat                       # interactive REPL
thaum spawn debugger "pytest fails in test_auth" -v

thaum agents                     # list agents
thaum skills                     # list skills
thaum models                     # model catalog + pricing
thaum whichmodel "refactor the distributed cache layer"   # explain routing
thaum mcp                        # list connected MCP servers
```

Use a stronger advisor, or hand a task to Claude Code:

```bash
thaum run "migrate auth to the new session store" -m workhorse --advisor auto
thaum run -a claude "add input validation to the signup form"
thaum run "..." --advisor auto --dry-run   # see the plan, model and advisor first
```

Force a model, auto-approve tools, run non-interactively:

```bash
thaum run "fix the failing build" -m workhorse -y
```

Resumable sessions (history persists to `~/.thaum/sessions/<id>.json`):

```bash
thaum run "Start reviewing the auth module" -s new     # prints a session id
thaum run "Now check the token refresh path" -s 20260809-...   # resumes
thaum sessions                                          # list saved sessions
```

Save settings you use often as a profile:

```bash
thaum profile set work --agent coordinator --env THAUM_ADVISOR=auto --activate
thaum doctor                     # checks keys, models, Claude Code, leftovers
```

## Advisor and helper agents

A mid-tier model does the work, a frontier model advises, and
cheap models do the searching.

| Role | Runs on | Does |
|---|---|---|
| Main agent | the routed model, or `-m` | plans, edits, runs tests |
| Advisor | `--advisor <model\|auto\|claude-code:opus>` | reads the transcript, replies `VERDICT: proceed\|revise\|stop` |
| `scout` | `tier:small` | maps the repo: where is X |
| `refs` | `tier:small` | every use of a symbol, before a rename |
| `auditor` | `tier:small` | tests, lint and a diff review in an isolated worktree |

The advisor is **off by default** and is consulted when the agent asks, when the
same error happens twice, and once before finishing a run that changed files.
At most 3 calls per run (`THAUM_ADVISOR_MAX`); an advisor weaker than the main
model is not attached. Full details: [USAGE](USAGE.md#advisor--tiered-agents).

## Configuration

- **Models**: edit `src/thaum/config.py`, or point `THAUM_CONFIG` at a YAML
  file with a `models:` map to add/override entries.
- **Agents**: drop a `.md` file in `src/thaum/agents/registry/` (or set
  `THAUM_AGENTS_DIR`). Format:

  ```markdown
  ---
  name: my-agent
  description: When to use this agent.
  model: workhorse        # catalog key, full id, "auto", or tier:<local|small|mid|frontier>
  effort: medium
  tools: [read_file, write_file, bash, grep]
  skills: [git-commit]
  advisor: true           # may consult the advisor (default true)
  isolation: worktree     # optional: run in a throwaway git worktree
  # runtime: claude-code  # optional: hand the task to the `claude` CLI
  ---
  System prompt body...
  ```

- **Skills**: create `skills/registry/<name>/SKILL.md` with `name` +
  `description` frontmatter and a body. Import external skills with the
  `import_skill` tool.
- **MCP**: `~/.thaum/mcp.json`:

  ```json
  { "servers": { "fs": { "command": ["npx", "-y", "@modelcontextprotocol/server-filesystem", "."] } } }
  ```

- **Hooks**: `~/.thaum/hooks.json` or `./.thaum/hooks.json`:

  ```json
  { "PreToolUse": [{ "match": "bash", "command": "grep -q 'rm -rf' && exit 2 || exit 0" }] }
  ```

- **Slash commands**: `./.thaum/commands/<name>.md`; body is a prompt template
  with `$ARGUMENTS`.

## Routing policy

| Intent | Model tier | Rationale |
|---|---|---|
| bulk read / summarize | small / cheap | high volume, low stakes |
| implement | mid workhorse | good tools + code, moderate cost |
| design / debug / review | frontier | needs strong reasoning |
| chat | small | latency matters |

Complexity nudges the choice up a tier; explicit `--model` always wins.
`tier:<name>` picks the best usable model in a tier, so an agent file works with
whatever providers you have connected.

## Architecture

```
src/thaum/
  config.py          model catalog + pricing + weights
  router.py          intent/complexity -> model, tier:<name>
  advisor.py         advisor calls, retry-or-stop tracking
  claude_code.py     claude-code runtime (drives your `claude` CLI)
  paths.py           ~/.thaum, and the one-time move from ~/.arccode
  providers/         base + anthropic + openai_compat (openai/ollama/openrouter)
  tools/             fs, shell, web, productivity, meta + registry
  agents/            loader + runtime loop + registry/*.md
  skills/            SkillRegistry + registry/<name>/SKILL.md
  orchestrator.py    spawn / fan-out
  mcp.py             stdio MCP client
  hooks.py           hooks + slash commands
  app.py             assembly
  cli.py             typer CLI
```

## Testing

```bash
pip install '.[dev]' && pytest -q
```

The suite includes real-path integration tests: a scripted fake provider drives
the **actual** agent loop, tool execution (files written/read on disk), the
orchestrator `spawn` path (a sub-agent really runs and writes a file), hook
blocking (a `PreToolUse` hook prevents a side effect), and graceful handling of
provider errors. Only the LLM HTTP call is substituted; everything else is real.

CI (`.github/workflows/ci.yml`) additionally verifies that a bare `pip install .`
bundles the provider SDKs and that the CLI runs, across Python 3.10-3.12.

## Scope vs jcode / Claude Code

thaum implements the core harness architecture those tools share, not their
full surface. **Present:** multi-provider routing, file-based agents + skills,
spawn/orchestration, the tool suite above, an MCP stdio client, hooks,
slash commands, and persistent resumable sessions. It is **resilient**: transient
provider errors (429/5xx/timeouts) are retried with backoff, and an unavailable
model fails over to the next usable one so a run still completes. **Not yet:**
a browser tool, sandboxed execution, tiered permission policies,
background-task supervision, and an LLM-based (vs heuristic) router.
Contributions welcome.

## Branding

The mark is an **orbit**: the main agent at the centre, the advisor on the red
arc above it, and three helpers below, which is how Thaum works. It shares the
Arcana suite's system (dark rounded tile, silver lines and dots, Space Grotesk
wordmark) with one accent colour, crimson `#E5121B`.

| Asset | File |
|---|---|
| Mark | [`docs/logo.svg`](docs/logo.svg) |
| Mark, monochrome | [`docs/logo-mono.svg`](docs/logo-mono.svg) |
| Favicon / small sizes | [`docs/favicon.svg`](docs/favicon.svg) |
| Wordmark | [`docs/logo-wordmark.svg`](docs/logo-wordmark.svg) (text uses `currentColor`) |
| Wordmark on dark / light | [`on-dark`](docs/logo-wordmark-on-dark.svg) · [`on-light`](docs/logo-wordmark-on-light.svg) |
| PNG, 512 px | [`docs/logo-512.png`](docs/logo-512.png) |
| Theme tokens | [`docs/theme.css`](docs/theme.css) |

Regenerate the files with `python scripts/build_logo.py <SpaceGrotesk-Bold.woff> docs`.

## Moving from arccode

Thaum was called **arccode** up to 0.5.0. The command, package and module are
now `thaum`, with no alias.

- `pip uninstall arccode && pipx install thaum` (or `pip install thaum`).
- `ARCCODE_*` environment variables are now `THAUM_*`.
- On first run, `~/.arccode` is **copied** to `~/.thaum` (never moved or
  deleted), and saved profiles get their `ARCCODE_*` keys renamed. Remove
  `~/.arccode` yourself when you're happy.
- Rename project folders `./.arccode/` to `./.thaum/` by hand.
  `thaum doctor` points out anything left over.
- Anthropic is now API-key only; use the `claude` agent for your subscription.

## License

MIT

<!-- arcane-suite:start -->

## The Arcane Suite

Local-first tools for building with generative AI. Every product runs on your own
hardware and shares a common design language.

| Product | |
|---|---|
| **Thaum** (this repository) | One CLI for every model: a main agent, an advisor, and cheap helpers. |
| [Arcane Dictate](https://github.com/acnologiaslayer/arcane-dictate) | Press to talk, get text anywhere, fully on-device. |
| [Arcane Canvas](https://github.com/acnologiaslayer/arcane-canvas) | Compose generative pipelines on an infinite node graph. |
| [Arcane Speech](https://github.com/acnologiaslayer/arcane-speech) | Zero-shot multilingual speech synthesis. |
| [Arcane Avatar](https://github.com/acnologiaslayer/arcane-avatar) | Turn one take of footage into a presenter who says anything. |

Full details at [arcma.dev/arcane](https://arcma.dev/arcane).

<!-- arcane-suite:end -->
