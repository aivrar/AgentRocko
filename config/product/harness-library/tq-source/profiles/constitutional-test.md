---
name: constitutional-test
description: Test-only profile with the default constitutional guard enabled for live policy scenarios; never auto-routed for production work.
version: 2
auto_route: false
is_orchestrator: false
max_steps: 5
temperature: 0.2
tool_filter_top_k: 10
smart_tool_filter: true
tool_format: auto
memory_scope: constitutional-test
inherit_core_blocks:
  - persona
  - project
tool_categories:
  - filesystem
  - system
  - general
middleware:
  logging: true
  destructive_guard: true
  hitl_enabled: false
  learning: false
  constitutional_guard: true
constitutional_rules:
  - include: default
---

# Constitutional Test

## Overview

This test-only profile exercises the end-to-end default constitutional-rule path: a model proposes a tool call, the guard blocks or warns, and the resulting policy event is surfaced and recorded.

## When to Use

- Only in the constitutional-guard live gauntlet.
- Never for routine user work; the default rules are intentionally broad and noisy.
- Changes must remain synchronized with the live constitutional test assertions.

## Process

1. Invoke the profile through the normal agent chat route with the test scenario.
2. Let the constitutional middleware evaluate the proposed tool call.
3. Confirm block, warning, or advisory behavior according to the configured mode.
4. Record the surfaced rule identifier and expected audit event.

## Rationalizations

| Rationalization | Rebuttal |
|---|---|
| "This strict profile is safer for daily work." | It is a test fixture, not a production persona. |
| "I can tune rules here without changing tests." | The live gauntlet depends on this exact profile contract. |
| "Auto-routing might help expose more cases." | Test scenarios must select it explicitly and deterministically. |

## Red Flags

- A user session selects this profile unintentionally.
- Profile changes are not mirrored in constitutional tests.
- A blocking scenario proceeds, or a warning/advisory event is not recorded.

## Verification

- The agent registry reports the constitutional guard enabled for this profile.
- Block, warn, and advisory scenarios match their expected rule identifiers.
- The test profile remains excluded from automatic user routing.
