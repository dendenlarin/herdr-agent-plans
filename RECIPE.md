# Agent Plans

Agent Plans is in **maintenance mode** for bug fixes and compatibility updates. The **Plan** button after Files and Changes opens the plans of agents in the active tab. The hooks write one JSON file per terminal. Claude Code supplies approved plans through `ExitPlanMode`. Codex proposals appear as drafts until implementation or an explicit `update_plan` supplies progress.

![Agent Plans](preview.png)

## What you see

- **Plan button**: a 72px block at the right end of the tab-bar row, `chrome` background with the tab bar's 1px `border` along the bottom. Inside, right-aligned with 10px right padding: a 26px pill, 8px side padding, 5px gap, radius 6, 12px text — a 14px list-check icon (`plan.svg`) and `Plan`. `selected` background and `foreground` text while the Plan panel shows, else `chrome` and `muted`; `hover` on hover. Same look as the tab bar's Files and Changes buttons.
- **Panel**, the third child of the right `panel-body` stack, `background` color, top to bottom:
  - **Text buttons** (Connect, Clear) share the header icons' look: 26px high, 8px side padding, radius 6, no fill, a 14px Lucide icon and 12px `muted` text 6px apart; `hover` behind and `foreground` text on hover. The icon's color carries the state.
  - **Header**, 44px, 18px left / 10px right padding: `Plan` 14px semibold; 26px icon buttons (15px icons, `dim`): ⚙ `settings.svg` (tooltip `Connected agents`, shows the Connect row), GitHub (tooltip `Agent Plans on GitHub`), `✕` (tooltip `Hide panel`).
  - **Agent chips**, only when more than one agent in the tab has a plan, 2px apart: 26px, radius 6, 12px text, the program icon (13px) and the tab name (max 120px, truncated); `selected` behind and `foreground` text for the shown one, no fill and `muted` otherwise, `hover` on hover.
  - **Agent block**, 4px side inset: program icon 16px, `Claude · <tab>` or `Codex · <tab>` in 13px `muted`, a status pill on the right (22px, radius 11, 6px dot, 12px text, the color at 12% as background): `working` (`working`), `needs you` (`blocked`), `done` (`done`), `idle` and `closed` (`dim`), and a 22px trash button (`trash.svg` 13px, `dim`, tooltip `Clear plan`): the first click turns it into `Clear?` (`blocked` on `blocked` at 12%), the second deletes the plan (`plan.py --terminal <key> clear`); it turns back after 3 s. Then the plan title, 16px semibold, line height 1.3, cut at 140 characters. Then `2 of 5` in 12.5px `muted` and a 4px progress bar (`border` track, `working` fill, `done` when all done).
  - **Stage cards**, 6px apart, each radius 10, 12px/10px padding, no border: `raised` for the current stage, `surface` for the rest. A row: an 18px status mark, clickable (`hover` behind it, tooltip `Mark done` / `Mark not done`; runs `plan.py --terminal <key> toggle <n>`, without folding the card) (done: `done` disc with a `✓` in `background`; current: 16px `spinner.svg` spinning every 1100ms in `working` while the agent works, else a 2px `working` ring; pending: 1.5px `dim` ring), the stage name in 14px (current: `foreground`, medium; pending: `muted`; done: `dim`), and on the right `N ▸` (folded) or `▾` (open) in 12px `dim` when the stage has points. An open card lists its points under the name, 28px inset: `•` and the text in 13px, line height 1.4.
  - **Footer**, 12px `dim`: the agent's current activity (its Herdr status message) while it works, and `updated 3 min ago` on the right. When every stage is done, instead: a 36px banner, radius 10, `done` at 12%: `check.svg` 14px and `Plan complete` (12.5px `done`, medium), `3 min ago` (`dim`), and on the right a `trash.svg` `Clear` text button that deletes the plan at once.
  - **Draft** proposals show a `draft` pill, pending stages and expandable details. Omit the activity message, progress bar and clickable stage marks.
  - **Empty** shows `No plan in this tab yet.` and explains how Claude Code approval and Codex proposals work.
  - **Connect row** appears for missing, outdated or unknown hook entries, on an edit error or when opened with ⚙. Each installed agent with a known status gets a button. Use `plug.svg` to connect, `check.svg` to disconnect and `refresh.svg` to update. Show a spinner during edits and the `/hooks` trust reminder for configured Codex hooks. An unreadable config replaces that agent’s button with `Couldn't check` and the reason. Keep the other agent’s controls usable.

## How it behaves

- **Button**: toggles the panel — `layout.select {stack: "panel-body", child: "plans"}` + `layout.show {id: "panel"}`, or `layout.hide {id: "panel"}` when the Plan panel already shows. On start it adds `"plans"` to shared `workspace.panels`, so Herdr’s `sheet-tabs` mod restores the panel per space.
- **Which plans** appear depends on the active space and tab. Prefer `agents()` for both, then the pane’s tab in `panes()` and the terminal’s `herdr.space` and `herdr.tab` labels. Require a live agent with the matching app. Hide conflicting app or session IDs and plans older than the terminal’s creation time. A recently closed plan can stay for 30 minutes if there is no conflict. Prefer a chip picked in that tab, then the focused agent, then the newest plan.
- **Stages**: exactly one card open per plan — the one clicked, else the current stage. Clicking the open card folds it; clicking another opens it and folds the previous. Cards without points don't react.
- **Agent status**: working shows the spinner on the current stage and the activity line; blocked shows `needs you`; a plan whose agent is gone shows `closed`.
- **Updates** use `watchFolder` on the data folder (created if missing) and a 3s fallback read. Check hook status and refresh relative times once a minute. Check window, panel and stack visibility on render and on each tick. Cancel timers and the watch when hidden or closed. Defer startup with `cx.timer.after(1, …)` so synchronous failures cannot call `cx.notify()` during render.
- **Stage marks, trash, Clear**: run `python3 hook/plan.py --terminal <key> toggle <n>|clear`, then re-read. Show launch errors and nonzero exits at the bottom of the panel.
- **Connect pills**: run `python3 hook/plan.py connect|disconnect claude|codex` (`connect` when outdated) and redraw from its JSON; the status comes from `plan.py status` at start and every minute.
- **GitHub icon**: opens the repository in the system browser (`open`, `xdg-open` or `cmd /c start`).

## Built from

- **Mod** `mods/agent-plans/`: `mod.json` `{ "place": "none", "title": "Plan" }`; `main.js` (one `View`, two roles: `props().button` → the button, else the panel); `plan.svg`, `github.svg`, `settings.svg`, `trash.svg`, `check.svg`, `plug.svg`, `refresh.svg` (Lucide); `hook/plan.py`.
- **Layout blocks**: the `tabs` block (mod `sheet-tabs`) wrapped in a 46px row `tab-bar` (not resizable) with `plans-button` (`{ mod: "agent-plans", props: { button: true } }`, 72px, `window_drag`); `plans` (`{ mod: "agent-plans" }`) as the third child of `panel-body`. `examples/main-plans.json` is based on Herdr `main` 0.1.21. Preserve the existing tab block’s settings and the rest of a personal layout.
- **herdr**: `spaces`, `agents`, `terminals`, `panes`, `focused`, `layout`, `theme`, `shared`/`setShared` (`workspace.panels`), `props`, `run` (`layout.select`, `layout.show`, `layout.hide`), `appHome`, `readTextFile`, `watchFolder`, `exec`, `window`, `checking` (skip process, filesystem and shared-state side effects during `herdr-app check`); `fs/promises` `readdir`, `mkdir`. Art from `mods/workspace-chrome/spinner.svg`.
- **Data** lives in `<app home>/data/agent-plans/<terminal>.json` with `{ app, session, source, title, terminal, updated, steps: [{ text, status: "pending"|"in_progress"|"completed", items: [], active? }] }`. The source `proposal` identifies a Codex draft.
- **Claude Code events** go to `hook/plan.py claude` (Python standard library). Handle `PostToolUse` for `ExitPlanMode`, `TodoWrite`, `TaskCreate` and `TaskUpdate`, plus `TaskCreated` and `TaskCompleted`. Read approved Markdown from `tool_input.plan` or `planFilePath`. Send the parsed stages through `hookSpecificOutput.additionalContext` with `plan.py set …` to correct them and `plan.py next` after each stage, including the last.
- **Codex events**
  - `Stop` saves the last `<proposed_plan>…</proposed_plan>` from `last_assistant_message` with all stages pending. Other turn endings leave progress alone. Claude has no `Stop` hook.
  - Only a `UserPromptSubmit` starting with `A previous agent produced the plan below` can start implementation from the included Markdown, including in a new thread. Send `additionalContext` with the parsed stages and `update_plan` instructions only for that explicit prompt with usable stages. Never reuse an earlier draft to fill in missing text. Ordinary prompts, rejections and stops without proposals skip `hc`.
  - `PostToolUse` for `update_plan` tracks progress independently. Copy statuses onto matching stages only for the same app and session. Otherwise replace the steps. An update to a draft changes its source to `update_plan` without emitting any approval message.
- **Markdown** uses the first `#` for the title and `##` work sections for stages. Skip code blocks and context, notes, risks and other supporting sections. If stages are explicit (numbered or named steps, phases or milestones in English or Russian), keep those and verification. Otherwise expand `###` subheadings outside verification. Use a numbered list as the fallback. Shorten top-level points to the bold lead or first sentence, up to 110 characters. Accepted plans start with the first stage current.
- **CLI** supports `next`, `done`, `mark <n> done|doing|todo`, `toggle <n>`, `set --title T "doing:…" "todo:…"`, `show` and `clear`. Use `HC_TERMINAL_ID` or prepend `--terminal <id>`. Explicit stage edits on a draft start manual tracking. Changes to Claude tasks also update the task records. The separate `status` and `connect|disconnect claude|codex` commands report `present`, `connected` and `outdated` per agent. A failed check returns `connected: null` with `error`. A successful check with no Agent Plans entries returns `connected: false`.
- **Storage** uses atomic writes and serializes plan edits with `flock` on `data/agent-plans/.lock` where available. Each save prunes plans and temporary files older than seven days. Hooks exit 0 even on failure. Claude hooks require `HC_TERMINAL_ID`.
- **Hook configs** live at `~/.claude/settings.json` and `$CODEX_HOME/config.toml` (default `~/.codex`). The first change saves `<config>.bak-agent-plans` beside the config. Replacement is atomic, keeps the file mode, and follows a config symlink to its target. Claude removes the mod’s command from mixed groups and keeps the other commands. Codex edits require Python 3.11 or later. They preserve foreign lines and hooks, parse both the original and the result, and check that the parsed changes are limited to the mod’s entries. If ownership or layout is ambiguous, the edit fails before writing. See README.md for the commands and events.

## Watch out

- Write `mod.json` (`"place": "none"`) before `main.js`: a new mod folder without it is docked into the shown layout on first sight.
- Installing: Herdr's shipped layouts are read-only. If the shown layout is the person's own, add the two blocks to it; otherwise copy `examples/main-plans.json` and `layout.switch` to it. Don't connect hooks during install: the person does it with the Connect pills.
- `hookSpecificOutput.additionalContext` is what reaches the agent; plain stdout from these hooks is ignored.
- Codex's sandbox blocks writes outside the workspace, so `plan.py next` from Codex fails there unless the data folder is a writable root; Codex is told to use `update_plan` instead, whose hook runs outside the sandbox.
- Codex skips new or changed hooks until they are trusted in `/hooks`.
- For Codex, narrow local live `hc ls` results by `hc get` foreground folder and app. Reject conflicting session IDs. Prefer a reported session match, then an inherited terminal ID corroborated by the foreground `--no-daemon` flag, a unique thread title or the saved Codex session. Read thread names from `$CODEX_HOME/session_index.jsonl`, inferring the home from `transcript_path` when available. Skip ties and folder-only matches. A shared server can inherit another terminal’s ID.
- Checking or changing Codex hooks requires Python 3.11+ with `tomllib`. A connected status only confirms config entries. Trust must be checked in Codex.
- Don't redraw on the 3s timer: every mod redraw redraws the window.
- This computer only (`watchFolder` and file reads are local).

## Debugging and cleanup

- Keep the Herdr app home inside the user’s home directory so the mod can list its plan files. In isolated checks, put `HERDR_APP_HOME` under the temporary `HOME`. A failed read should show the path and reason. A successful retry clears the warning.
- Set `AGENT_PLANS_DEBUG=1` in the hook process’s environment only when debugging. The log keeps up to 200 raw events in `data/agent-plans/.log/events.jsonl` with owner-only permissions on POSIX. It can contain prompts, replies, tool input and output, and local paths. Unset the variable and delete the log when finished. Plan pruning does not remove it.
- Follow [Uninstall](README.md#uninstall). Back up your layout and configs. Disconnect each configured agent before deleting the script. From the installed mod directory use `python3 hook/plan.py disconnect claude` or `python3 hook/plan.py disconnect codex`, including for outdated entries. Verify `connected: false` with `python3 hook/plan.py status`. Resolve any unknown status first.
- Remove `plans-button` and `plans` from your own layout or switch away from the example. Keep the mod and data for reversible deactivation. Full removal also deletes the unused example, mod and data directory. Retain backups until you no longer need them.

## Done when

- `python3 -m unittest discover tests` (Python 3.11+) and `node --test tests/panel.test.mjs` pass. Run `herdr-app check` on a copy of the mod. For a live installation also verify `herdr-app status` and the rendered panel.
- The Plan button sits after Changes; clicking it shows the panel, clicking again hides it; in another space the panel keeps that space's own state.
- Approving a plan in Claude Code plan mode in a Herdr terminal creates `data/agent-plans/<terminal>.json` and the panel shows its stages, the first one current; `python3 …/plan.py next` in that terminal advances it.
- A rejected Codex proposal stays a draft with no additional context. Explicit acceptance tracks the supplied text in the implementation thread and `update_plan` moves the stages.
- Chips switch between plans in the same tab. Reusing an address for another app or session hides conflicting plans.
- Switching to another panel or hiding the window stops background reads and hook checks. Reopening resumes them once.
- A broken config shows the specific error and no edit button for that agent.
- Only one stage card is open at a time.
- Clicking a Connect pill adds the hooks (the config parses afterwards), clicking it again restores the config's previous entries.
- With the mod folder removed, Claude Code and Codex run without hook errors.
