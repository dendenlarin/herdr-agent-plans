<div align="center">

<img src=".github/logo.svg" alt="" width="80">

# Agent Plans for Herdr

**Your coding agent's plan, right beside it.**

[![Herdr mod](https://img.shields.io/badge/Herdr-mod-5b7cfa)](https://herdr.dev/mods)
[![Claude Code](https://img.shields.io/badge/Claude_Code-plan_mode-d97757)](https://docs.claude.com/en/docs/claude-code)
[![Codex](https://img.shields.io/badge/Codex-Plan_Mode-10a37f)](https://developers.openai.com/codex)
[![MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

<img src="preview.png" alt="Agent Plans panel" width="343">

</div>

A mod for [Herdr](https://herdr.dev), the desktop app for running coding agents side by side. Approve a plan in **Claude Code** plan mode or **Codex** Plan Mode, and its stages show up in a **Plan** panel next to Files and Changes: what's done, what the agent is on now, what each stage contains. The panel shows the plan of the agents in the open tab; each space keeps its own panel open or closed.

No daemon, no plan files in your repos — two small hooks and a panel.

## How it works

| | Plan comes from | Progress |
| --- | --- | --- |
| **Claude Code** | the plan you approve in plan mode (also `TodoWrite`, `TaskCreate` / `TaskUpdate`) | Claude marks each stage done with `plan.py next` |
| **Codex** | the `<proposed_plan>` of Plan Mode (also `update_plan`) | Codex marks stages with its `update_plan` tool |

The hooks send the agent the parsed stages and instructions for updating them. Click a stage’s circle to change its status yourself. The last stage stays open until you or the agent mark it complete. Use the trash icon or **Clear** to delete a plan.

## Install

Checked on Herdr 0.1.21 with herdr-core 0.1.23. Requires `python3` on PATH and Claude Code or Codex with hook support. Connecting, updating, or disconnecting Codex hooks requires Python 3.11 or later.

**1. Add the mod.** Ask the agent running in Herdr:

```text
Read ~/.config/herdr-app/AGENTS.md, then add this mod: https://github.com/dendenlarin/herdr-agent-plans
```

It copies the mod and adds the Plan button: to your own layout if you use one, otherwise as the included `main-plans` layout (Herdr's own layouts are read-only).

<details>
<summary>By hand</summary>

Copy `mods/agent-plans/` to `~/.config/herdr-app/mods/`. On a running app, copy `mod.json` first to prevent automatic docking. Back up any existing layout with the same name before installing the example.

```sh
cp examples/main-plans.json ~/.config/herdr-app/layouts/
herdr-app do layout.switch '{"name":"main-plans"}'
```

Alternatively, in a layout of your own, wrap the existing tab block in a row with the button. Keep the rest of your layout as it is.

```json
{ "id": "tab-bar", "type": "row", "size": { "px": 46 }, "resizable": false, "children": [
  { "id": "tabs", "type": "block", "window_drag": true, "content": { "mod": "sheet-tabs" } },
  { "id": "plans-button", "type": "block", "size": { "px": 72 }, "window_drag": true,
    "content": { "mod": "agent-plans", "props": { "button": true } } } ] }
```

Add the Plan block to the `panel-body` stack alongside the existing panels.

```json
{ "id": "plans", "type": "block", "content": { "mod": "agent-plans" } }
```
</details>

**2. Connect your agents.** Open the Plan panel and click **Claude Code** or **Codex** under *Connect*. That adds the hooks and saves the original config alongside it as `<config>.bak-agent-plans` on the first change. Click again to remove the mod’s commands. If a chip shows ↻, click once to update the hooks. In Codex, approve the new hooks once with `/hooks`. The ⚙ in the panel header brings the buttons back later.

<details>
<summary>What Connect adds</summary>

The same command for every hook; it does nothing if the mod is removed:

```sh
P="${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/agent-plans/hook/plan.py"; [ -f "$P" ] && python3 "$P" claude || true   # codex for Codex
```

- `~/.claude/settings.json`: `PostToolUse` (matcher `ExitPlanMode|TodoWrite|TaskCreate|TaskUpdate`), `TaskCreated`, `TaskCompleted`.
- `$CODEX_HOME/config.toml` (defaults to `~/.codex/config.toml`): `Stop`, `UserPromptSubmit`, `PostToolUse` (matcher `^update_plan$`), between `# >>> agent-plans` and `# <<< agent-plans`.

From a terminal: `python3 ~/.config/herdr-app/mods/agent-plans/hook/plan.py connect claude` (or `disconnect`, `status`).
</details>

## What it touches

- **Writes** one file per agent terminal: `~/.config/herdr-app/data/agent-plans/<terminal>.json`, pruned on the next plan save after a week without updates.
- **Changes your agent configs** when you connect, update, or disconnect. Other hooks stay in place. If a Codex edit cannot be verified against the original TOML, the panel reports the error and the file stays as it was.
- **Reads** the hook input from Claude Code and Codex, and asks `hc` which terminal a Codex session runs in.
- **Tells the agent**, once per plan, the stages it shows and how to mark or correct them.
- Debug logging is off by default. Setting `AGENT_PLANS_DEBUG=1` for the agent or Codex server keeps up to 200 raw hook events in `data/agent-plans/.log/events.jsonl` under the Herdr app home. They can contain prompts, replies, tool payloads, and local paths. Unset the variable and delete that file to stop logging and remove the saved events.

## Uninstall

Disconnect each agent in the panel or run `python3 hook/plan.py disconnect claude` or `python3 hook/plan.py disconnect codex` from the installed mod directory. If a chip shows ↻, update first or use the CLI directly. Remove the Plan blocks from your layout (or delete the example layout), then delete `mods/agent-plans/` and `data/agent-plans/`, which includes the debug log. Remove the `.bak-agent-plans` files next to your agent configs when you no longer need the backups.

## Good to know

- Only this computer's agents are shown.
- A stage stays open until the agent marks it complete or you click its circle. The end of an agent turn leaves progress as it is.
- The Codex hook finds a local terminal by its current folder. When several Codex terminals share that folder, it looks for a unique match in the terminal titles. If the match is ambiguous, it skips the event.
- `main-plans` is a copy of Herdr’s `main` from 0.1.21. Apply the two layout edits to your own layout to keep your existing setup.

The mod uses the [MIT License](LICENSE). The [example layout](examples/LICENSE) uses Apache-2.0. See [third-party notices](THIRD-PARTY-NOTICES) for layout and icon credits.
