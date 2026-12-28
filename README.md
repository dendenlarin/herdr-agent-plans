<div align="center">

<img src=".github/logo.svg" alt="" width="80">

# Agent Plans for Herdr

**Your coding agent's plan, right beside it.**

[![Herdr mod](https://img.shields.io/badge/Herdr-mod-5b7cfa)](https://herdr.dev/mods)
[![Claude Code](https://img.shields.io/badge/Claude_Code-plan_mode-d97757)](https://docs.claude.com/en/docs/claude-code)
[![Codex](https://img.shields.io/badge/Codex-Plan_Mode-10a37f)](https://developers.openai.com/codex)
[![MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**Maintenance mode** · Bug fixes and compatibility updates only · [Disable or uninstall](#uninstall) · [Changelog](CHANGELOG.md)

<img src="preview.gif" alt="A Codex proposal stays in draft until implementation, then progresses through four stages" width="840">

[Static preview](preview.png)

</div>

A mod for [Herdr](https://herdr.dev) that shows the plans of agents in the open tab. Open **Plan** next to Files and Changes to see each stage, its details and progress. Each space remembers whether the panel was open.

The hooks save plans locally under the Herdr app home. The mod needs no background service and writes nothing to your repositories.

## How it works

| | Plan comes from | Progress |
| --- | --- | --- |
| **Claude Code** | the plan you approve in plan mode (also `TodoWrite`, `TaskCreate` / `TaskUpdate`) | Claude marks each stage done with `plan.py next` |
| **Codex** | Plan Mode proposals appear as **drafts**. Explicit implementation starts tracking the supplied plan, even in a new thread. | `update_plan` creates or updates the stage list |

Rejecting a Codex proposal or asking for revisions leaves it as a draft. Ordinary prompts skip terminal lookup and send no progress instructions. The hook sends tracking instructions when you approve a Claude Code plan or when Codex supplies the plan in a prompt starting with `A previous agent produced the plan below`. Other prompt formats can still use `update_plan` to report progress.

Click a stage’s circle to change its status on a tracked plan. The last stage stays open until you or the agent mark it complete. Use the trash icon or **Clear** to delete a plan. Hiding the panel pauses its polling and folder watch. The agent hooks stay installed.

## Install

Checked with Herdr 0.1.21 and herdr-core 0.1.23. Requires `python3` on PATH and Claude Code or Codex with hook support. Checking, connecting, updating or disconnecting Codex hooks requires **Python 3.11+** with `tomllib`.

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

**Couldn't check** means the config could not be read or parsed. The panel shows the reason and withholds that agent’s button until the check succeeds. A check mark confirms the config entries only. Verify hook trust separately in Codex.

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
- **Reads** the hook input. For Codex proposals, implementation prompts and `update_plan`, the hook asks `hc` for local terminals and may read `session_index.jsonl` in the Codex home to match a thread title.
- Debug logging is off by default. Setting `AGENT_PLANS_DEBUG=1` for the agent or Codex server keeps up to 200 raw hook events in `data/agent-plans/.log/events.jsonl` under the Herdr app home. They can contain prompts, replies, tool payloads, and local paths. Unset the variable and delete that file to stop logging and remove the saved events.

## Uninstall

**To disable the mod and keep your data**, back up your layout and agent configs. Disconnect each configured agent **before** removing the script. Use ⚙ and click the checked agent, or run the commands below for the agents you connected. Use the CLI for an outdated ↻ entry to remove it without updating first.

```sh
hook="${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/agent-plans/hook/plan.py"
python3 "$hook" status
python3 "$hook" disconnect claude
python3 "$hook" disconnect codex
python3 "$hook" status
```

Confirm `"connected": false` for each agent you disconnected. If the value is `null`, fix the reported error and check again before removing files. The commands remove only Agent Plans hook entries.

Remove the `plans-button` and `plans` blocks from your personal layout, keeping the original tabs and other panels. If you use the example layout, switch back to your previous layout. You can stop here and keep the mod and its data for later.

**For a full uninstall**, remove the unused example layout if you installed it, then delete `mods/agent-plans/` and `data/agent-plans/` under the Herdr app home. This deletes saved plans and the optional debug log. Remove the `.bak-agent-plans` files next to your agent configs when you no longer need the backups.

## Good to know

- Only this computer's agents are shown.
- A stage stays open until the agent marks it complete or you click its circle. The end of an agent turn leaves progress as it is.
- A matching folder alone cannot claim a terminal. The hook checks the live app and available session IDs. It can also use a verified `--no-daemon` terminal, a unique thread title or the saved session. Ambiguous events are skipped. The panel hides plans that conflict with a terminal’s current app or session.
- `main-plans` is a copy of Herdr’s `main` from 0.1.21. Apply the two layout edits to your own layout to keep your existing setup.

The mod uses the [MIT License](LICENSE). The [example layout](examples/LICENSE) uses Apache-2.0. See [third-party notices](THIRD-PARTY-NOTICES) for layout and icon credits.
