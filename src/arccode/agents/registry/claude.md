---
name: claude
description: Hands the whole task to Claude Code (your installed `claude` CLI, signed in with your own Claude account). Use for substantial coding work you want Claude Code's own tools and agent loop to do. Needs Claude Code installed and logged in.
runtime: claude-code
model: sonnet
effort: high
advisor: false
claude_code:
  max_turns: 60
---

arccode handed you this task. Do the work in the current directory, verify it
(run the relevant tests or checks), and end with a short summary: what changed,
which files, and how you verified it. If something blocks you, stop and say
exactly what is needed.
