// Agent Plans: the agent's plan in Herdr's right panel.
// Roles by props(): { button: true } is the "Plan" button beside the tabs; otherwise the panel itself.
// Data is written by hook/plan.py to <app home>/data/agent-plans/<terminal>.json.

import { View, div, image, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { spaces, terminals, agents, panes, focused, layout, run, theme, shared, setShared, appHome, readTextFile, watchFolder, props, exec, window, checking } from "herdr";
import * as fs from "fs/promises";

const PANEL = "plans";            // tab id in the panel-body stack
const STALE_MS = 30 * 60 * 1000;  // a plan whose agent has gone stays visible for half an hour
const ICON = "mods/agent-plans/plan.svg";
const SPINNER = "mods/workspace-chrome/spinner.svg";
const REPO = "https://github.com/dendenlarin/herdr-agent-plans";

// Opens a link in the system browser: Herdr has no command for this.
function openLink(url) {
  const os = window()?.platform;
  const [cmd, args] = os === "windows" ? ["cmd", ["/c", "start", "", url]] : [os === "linux" ? "xdg-open" : "open", [url]];
  exec(cmd, args).catch(() => {});
}

const AGENTS = [["claude", "Claude Code"], ["codex", "Codex"]];
const hookScript = () => `${appHome().replace(/\/+$/, "")}/mods/agent-plans/hook/plan.py`;
const dataDir = () => `${appHome().replace(/\/+$/, "")}/data/agent-plans`;
const clip = (s, n) => (s && s.length > n ? s.slice(0, n - 1).trimEnd() + "…" : s);

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) {
    const found = find(child, id);
    if (found) return found;
  }
  return null;
}

function panelVisible() {
  if (!window()?.visible) return false;
  const root = layout(), body = find(root, "panel-body");
  return !find(root, "panel")?.hidden && !body?.hidden && !find(body, PANEL)?.hidden
    && (!body || body.active === PANEL);
}

function ago(ms) {
  const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}

function programIcon(p, size, color) {
  if (!p?.icon) return null;
  return p.tint ? svg(p.icon).size(size).flex_none().text_color(color) : image(p.icon).w(size).h(size).flex_none();
}

// Text buttons in the header icons' style: 26px, radius 6, no fill until hover, a 14px Lucide icon.
// The icon's color carries the state, not the background.
function ghost(t, id, { icon, iconColor = t.dim, label, tooltip, spin = false, onClick }) {
  const glyph = svg(spin ? SPINNER : icon).size(14).flex_none().text_color(spin ? t.working : iconColor);
  return h_flex().id(id).flex_none().h(26).px(8).gap(6).items_center().rounded(6).cursor_pointer()
    .text_size(12).text_color(t.muted).hover((s) => s.bg(t.hover).text_color(t.foreground))
    .when(Boolean(tooltip), (el) => el.tooltip(tooltip))
    .on_click(onClick)
    .child(spin ? glyph.spin(1100) : glyph)
    .child(label);
}

// Use a uniform 12% tint for short, opaque and alpha-bearing theme colors.
function tint(color = "#000000") {
  const rgb = color.length === 4 ? color.slice(1).replace(/./g, "$&$&") : color.slice(1, 7);
  return /** @type {const} */ (`#${rgb}1f`);
}

const appName = (app) => (app === "codex" ? "Codex" : app === "claude-code" ? "Claude" : "Agent");

export default class AgentPlans extends View {
  init() {
    if (props()?.button) {
      this.button = true;
      if (checking()) return;
      // The built-in tab bar remembers the open panel per space only for ids in this list.
      const panels = shared("workspace.panels") ?? ["files", "changes"];
      if (Array.isArray(panels) && !panels.includes(PANEL)) setShared("workspace.panels", [...panels, PANEL]);
      return;
    }
    this.plans = []; this.sig = ""; this.watching = false;
    this.readError = null;
    this.pick = {};   // picked agent per tab
    this.confirmClear = null;   // plan key whose trash icon waits for a second click
    this.open = {};   // open stage per plan key (null: all folded)
    this.hooks = null;          // connected is null when a config could not be checked
    this.hookError = null;
    this.showConnect = false;   // Connect row opened with the gear
  }

  // Hidden stack children can stay mounted without rendering again. Recheck on each tick.
  syncPolling(cx) {
    if (!panelVisible()) return this.pause();
    if (this.poll) return;
    // A native call can throw before the first await. Never spawn a notifying task during render.
    const start = cx.timer.after(1, (cx) => {
      if (this.poll !== start) return;
      if (!panelVisible()) return this.pause();
      this.poll = cx.timer.every(3000, (cx) => {
        if (!panelVisible()) return this.pause();
        this.refresh(cx);
        if (!this.busy && Date.now() >= this.nextCheck) this.checkHooks(cx);
      });
      this.refresh(cx);
      if (!this.busy) this.checkHooks(cx);
    });
    this.poll = start;
  }

  pause() {
    this.poll?.cancel();
    this.poll = null;
    this.watcher?.cancel();
    this.watcher = null;
    this.clearTimer?.cancel();
    this.clearTimer = null;
    this.confirmClear = null;
  }

  close() {
    this.pause();
  }

  // ---------- data ----------

  refresh(cx) {
    if (this.loading) return;
    this.loading = true;
    cx.spawn(async (cx) => {
      let dir;
      try {
        dir = dataDir();
        if (!this.watching) {
          // A read-only folder can still be usable. The directory read below is authoritative.
          try { await fs.mkdir(dir, { recursive: true }); } catch {}
        }
        const names = (await fs.readdir(dir)).filter((n) => n.endsWith(".json") && !n.startsWith("."));
        const plans = [];
        let error = null;
        for (const name of names) {
          try {
            const text = await readTextFile(`${dir}/${name}`);
            if (text == null) continue;  // cleared since readdir
            const p = JSON.parse(text);
            if (Array.isArray(p.steps) && p.steps.length) plans.push({ ...p, key: name.slice(0, -5) });
          } catch (e) { error ??= `Couldn't read ${name}. ${e.message ?? e}`; }
        }
        const sig = JSON.stringify(plans);
        if (sig !== this.sig || error !== this.readError) {
          this.sig = sig; this.plans = plans; this.readError = error;
          cx.notify();
        }
        if (this.poll && !this.watching) this.watch(dir, cx);
      } catch (e) {
        const error = `Couldn't read ${dir ?? "the plans folder"}. ${e.message ?? e}`;
        if (error !== this.readError) {
          this.plans = []; this.sig = ""; this.readError = error;
          cx.notify();
        }
      } finally { this.loading = false; }
    });
  }

  watch(dir, cx) {
    this.watching = true;
    cx.spawn(async (cx) => {
      try {
        while (this.poll) {
          this.watcher = watchFolder(dir);
          await this.watcher;
          this.watcher = null;
          if (!this.poll) return;
          if (!panelVisible()) return this.pause();
          this.refresh(cx);
        }
      } catch {
        // The three-second refresh also covers unavailable folder watches.
      } finally {
        this.watcher = null;
        this.watching = false;
      }
    });
  }

  // Are the hooks connected? Ask the script itself; it also connects and disconnects them.
  checkHooks(cx, args = ["status"]) {
    this.nextCheck = Date.now() + 60000;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [hookScript(), ...args]);
        this.hooks = JSON.parse(r.stdout);
        this.hookError = null;
        this.configError = this.hooks.error ?? null;
      } catch (e) { this.hookError = e.message ?? String(e); }
      this.busy = null;
      cx.notify();
    });
  }

  // Stage marks, Clear: plan.py edits the plan file under its lock; the folder watch redraws.
  editPlan(cx, key, args) {
    cx.spawn(async (cx) => {
      try {
        const r = await exec("python3", [hookScript(), "--terminal", key, ...args]);
        if (r.code !== 0) throw new Error(r.stderr.trim() || r.stdout.trim() || `Exit code ${r.code}`);
        this.editError = null;
        this.refresh(cx);
      } catch (e) {
        this.editError = `Couldn't edit plan. ${e.message ?? e}`;
      }
      cx.notify();
    });
  }

  clearPlan(cx, key) {
    this.clearTimer?.cancel();
    this.confirmClear = null;
    delete this.open[key];
    this.editPlan(cx, key, ["clear"]);
  }

  // "Connect: [Claude Code] [Codex]": a click connects or disconnects the agent's hooks.
  connectRow(t) {
    const present = AGENTS.filter(([id]) => this.hooks?.[id]?.present);
    const known = present.filter(([id]) => this.hooks[id].connected != null);
    const unknown = present.filter(([id]) => this.hooks[id].connected == null);
    const line = (text, color = t.dim) => div().text_size(12).text_color(color).whitespace_normal().line_height(1.4).child(text);
    if (this.hookError) return v_flex().px(18).py(10)
      .child(line(`Couldn't check hooks. Check python3 on PATH. ${this.hookError}`, t.blocked));
    if (!present.length && !this.configError) return null;
    const missing = present.some(([id]) => !this.hooks[id].connected || this.hooks[id].outdated);
    if (!missing && !this.showConnect && !this.configError) return null;
    const outdated = present.some(([id]) => this.hooks[id].outdated);
    return v_flex().flex_none().gap(6).px(18).py(10).border_t(1).border_color(t.border)
      .when(known.length > 0, (el) => el.child(h_flex().gap(2).items_center().flex_wrap()
        .child(div().text_size(12).text_color(t.dim).mr(6).child("Connect"))
        .children(known.map(([id, label]) => {
          const on = this.hooks[id].connected;
          const old = on && this.hooks[id].outdated;   // connected by an older version: reconnect
          // connected: check in `done`; outdated: refresh in `working`; not connected: plug in `dim`.
          return ghost(t, `ap-connect-${id}`, {
            icon: `mods/agent-plans/${old ? "refresh" : on ? "check" : "plug"}.svg`,
            iconColor: old ? t.working : on ? t.done : t.dim,
            label, spin: this.busy === id,
            tooltip: old ? `Update Agent Plans hooks in ${label}` : on ? `Disconnect ${label}` : `Add Agent Plans hooks to ${label}`,
            onClick: (_e, cx) => {
              if (this.busy) return;
              this.busy = id;
              this.checkHooks(cx, [on && !old ? "disconnect" : "connect", id]);
            },
          });
        }))))
      .children(unknown.map(([id, label]) => line(`Couldn't check ${label}. ${this.hooks[id].error}`, t.blocked)))
      .when(outdated, (el) => el.child(line("New hooks in this version: click ↻ to update.")))
      .when(Boolean(this.hooks.codex?.connected), (el) => el.child(line("Approve once in Codex: /hooks")))
      .when(Boolean(this.configError), (el) => el.child(line(`Couldn't change ${this.configError}`, t.blocked)));
  }

  // Plans of the agents in the shown tab: live and recently closed.
  forTab(spaceId, tabId) {
    const terms = new Map(terminals().map((t) => [t.address, t]));
    const ags = new Map(agents().map((a) => [a.address, a]));
    const paneTabs = new Map(panes().filter((p) => p.terminal).map((p) => [p.terminal, p.tab]));
    return this.plans
      .map((p) => {
        const term = terms.get(p.terminal);
        const agent = ags.get(p.terminal);
        const space = agent?.space ?? term?.labels?.["herdr.space"] ?? null;
        const tab = agent?.tab ?? paneTabs.get(p.terminal) ?? term?.labels?.["herdr.tab"] ?? null;
        // An address can be reused. A conflicting identity also rules out the grace period.
        const apps = [agent?.app, term?.app, term?.program?.shell ? null : term?.agent, term?.report?.app].filter(Boolean);
        const sessions = [agent, term, term?.report].flatMap((r) => [r?.session_id, r?.thread_id, r?.session]);
        if (term?.created_ms > p.updated || (p.app !== "agent" && apps.some((app) => app !== p.app))
            || (p.session && sessions.some((id) => id && id !== p.session))) return null;
        const live = apps.includes(p.app) && (term?.state ? term.state === "live" : Boolean(agent));
        return { ...p, term, agent, space, tab, live };
      })
      .filter((p) => p && p.space === spaceId && p.tab === tabId && (p.live || Date.now() - (p.updated ?? 0) < STALE_MS))
      .sort((a, b) => (Number(b.live) - Number(a.live)) || ((b.updated ?? 0) - (a.updated ?? 0)));
  }

  // ---------- button ----------

  renderButton(t) {
    const root = layout(), panel = find(root, "panel"), body = find(root, "panel-body");
    const on = Boolean(panel && !panel.hidden && body?.active === PANEL);
    return h_flex().size_full().items_center().justify_end().pr(10).bg(t.chrome).border_b(1).border_color(t.border)
      .child(
        h_flex().id("agent-plans-button").h(26).px(8).gap(5).flex_none().items_center().rounded(6)
          .text_size(12).bg(on ? t.selected : t.chrome).text_color(on ? t.foreground : t.muted)
          .hover((s) => s.bg(t.hover))
          .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
          .on_click(() => {
            if (on) run("layout.hide", { id: "panel" });
            else { run("layout.select", { stack: "panel-body", child: PANEL }); run("layout.show", { id: "panel" }); }
          })
          .child(svg(ICON).size(14))
          .child("Plan"),
      );
  }

  // ---------- panel ----------

  mark(t, status, spinning) {
    const box = () => div().size(18).flex_none().rounded(9).flex().items_center().justify_center();
    if (status === "completed") return box().bg(t.done).text_size(11).font_bold().text_color(t.background).child("✓");
    if (status === "in_progress")
      return spinning ? box().child(svg(SPINNER).size(16).text_color(t.working).spin(1100)) : box().border(2).border_color(t.working);
    return box().border(1.5).border_color(t.dim);
  }

  pill(t, status, live, draft) {
    const make = (color, text) =>
      h_flex().flex_none().gap(5).items_center().px(8).h(22).rounded(11).bg(tint(color))
        .child(div().size(6).rounded(3).bg(color))
        .child(div().text_size(12).text_color(color).child(text));
    if (draft) return make(t.dim, "draft");
    if (!live) return make(t.dim, "closed");
    if (status === "working") return make(t.working, "working");
    if (status === "blocked") return make(t.blocked, "needs you");
    if (status === "done") return make(t.done, "done");
    return make(t.dim, "idle");
  }

  chips(t, list, selected, tabId) {
    return h_flex().id("ap-chips").flex_none().gap(2).px(14).pb(10).flex_wrap().children(
      list.map((p) => {
        const on = p.key === selected.key;
        return h_flex().id(`ap-chip-${p.key}`).h(26).px(8).gap(6).items_center().rounded(6).cursor_pointer()
          .text_size(12).text_color(on ? t.foreground : t.muted).when(on, (el) => el.bg(t.selected))
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click((_e, cx) => { this.pick[tabId] = p.key; cx.notify(); })
          .child(programIcon(p.agent?.program ?? p.term?.program, 13, t.foreground))
          .child(div().max_w(120).truncate().child(p.agent?.tab_name || p.term?.where || p.key));
      }),
    );
  }

  // The stage's mark, clicked: done <-> not done (plan.py toggle).
  markButton(t, p, s, i, spinning) {
    if (p.source === "proposal") return this.mark(t, "pending", false);
    const done = s.status === "completed";
    return div().id(`ap-mark-${p.key}-${i}`).rounded(9).cursor_pointer()
      .hover((st) => st.bg(t.hover))
      .tooltip(done ? "Mark not done" : "Mark done")
      .on_click((_e, cx) => { cx.stop_propagation(); this.editPlan(cx, p.key, ["toggle", String(i + 1)]); })
      .child(this.mark(t, s.status, spinning));
  }

  stage(t, p, s, i, isOpen, spinning) {
    const items = Array.isArray(s.items) ? s.items : [];
    const current = s.status === "in_progress";
    const done = s.status === "completed";
    // For the current step Claude gives an "-ing" form (activeForm).
    const text = current && s.active ? s.active : s.text;
    const head = h_flex().gap(10).items_start()
      .child(div().pt(1).child(this.markButton(t, p, s, i, spinning)))
      .child(div().flex_1().min_w(0).whitespace_normal().line_height(1.35).text_size(14)
        .text_color(done ? t.dim : current ? t.foreground : t.muted)
        .when(current, (el) => el.font_medium())
        .child(text || "—"))
      .when(items.length > 0, (el) => el.child(
        div().flex_none().pt(1).text_size(12).text_color(t.dim).child(isOpen ? "▾" : `${items.length} ▸`)));
    const card = v_flex().id(`ap-stage-${p.key}-${i}`).flex_none().gap(8).px(12).py(10).rounded(10)
      .bg(current ? t.raised : t.surface)
      .when(items.length > 0, (el) => el.cursor_pointer().hover((st) => st.bg(t.hover))
        .on_click((_e, cx) => { this.open[p.key] = isOpen ? null : i; cx.notify(); }))
      .child(head);
    if (isOpen && items.length)
      card.child(v_flex().gap(5).pl(28).children(items.map((it, j) =>
        h_flex().id(`ap-item-${p.key}-${i}-${j}`).gap(8).items_start()
          .child(div().flex_none().text_size(13).text_color(t.dim).child("•"))
          .child(div().flex_1().min_w(0).whitespace_normal().line_height(1.4).text_size(13)
            .text_color(done ? t.dim : t.muted).child(it)))));
    return card;
  }

  plan(t, p) {
    const steps = p.steps;
    const done = steps.filter((s) => s.status === "completed").length;
    const curIdx = steps.findIndex((s) => s.status === "in_progress");
    const status = p.agent?.status ?? (typeof p.term?.status === "string" ? p.term.status : null);
    const draft = p.source === "proposal";
    const spinning = !draft && p.live && status === "working";
    const where = p.agent?.tab_name || p.term?.where || "";
    // One stage is open: the clicked one, else the current one.
    const openIdx = p.key in this.open ? this.open[p.key] : (curIdx >= 0 ? curIdx : null);
    const msg = spinning ? p.term?.report?.msg : null;
    const all = done === steps.length;

    return v_flex().gap(12)
      .child(
        v_flex().gap(8).px(4)
          .child(h_flex().gap(8).items_center()
            .child(programIcon(p.agent?.program ?? p.term?.program, 16, t.foreground))
            .child(div().flex_1().min_w(0).truncate().text_size(13).text_color(t.muted)
              .child(where ? `${appName(p.app)} · ${where}` : appName(p.app)))
            .child(this.pill(t, status, p.live, draft))
            .child(this.trash(t, p)))
          .when(Boolean(p.title), (el) => el.child(div().text_size(16).font_semibold().whitespace_normal()
            .line_height(1.3).text_color(t.foreground).child(clip(p.title, 140))))
          .when(!draft, (el) => el.child(h_flex().gap(10).items_center()
            .child(div().flex_none().text_size(12.5).text_color(t.muted).child(`${done} of ${steps.length}`))
            .child(div().flex_1().h(4).rounded(2).bg(t.border).child(
              div().h(4).rounded(2).bg(all ? t.done : t.working)
                .w(`${Math.max(2, Math.round((done / steps.length) * 100))}%`))))),
      )
      .child(v_flex().gap(6).children(steps.map((s, i) => this.stage(t, p, s, i, openIdx === i, spinning))))
      .child(all ? this.complete(t, p) : h_flex().gap(8).px(4).text_size(12).text_color(t.dim)
        .child(div().flex_1().min_w(0).truncate().child(msg ? clip(msg, 90) : ""))
        .child(div().flex_none().child(`updated ${ago(p.updated ?? 0)}`)));
  }

  // Trash icon: the first click asks "Clear?", the second one deletes the plan; 3 s to change your mind.
  trash(t, p) {
    const asking = this.confirmClear === p.key;
    return h_flex().id(`ap-clear-${p.key}`).flex_none().h(22).rounded(6).items_center().justify_center()
      .cursor_pointer().text_size(12)
      .when(asking, (el) => el.px(8).bg(tint(t.blocked)).text_color(t.blocked).child("Clear?"))
      .when(!asking, (el) => el.w(22).text_color(t.dim).hover((st) => st.bg(t.hover).text_color(t.foreground))
        .child(svg("mods/agent-plans/trash.svg").size(13)))
      .tooltip(asking ? "Click again to delete this plan" : "Clear plan")
      .on_click((_e, cx) => {
        if (asking) return this.clearPlan(cx, p.key);
        this.confirmClear = p.key;
        this.clearTimer?.cancel();
        this.clearTimer = cx.timer.after(3000, (cx) => { if (this.confirmClear === p.key) { this.confirmClear = null; cx.notify(); } });
        cx.notify();
      });
  }

  // Every stage done: a banner with Clear in place of the activity line.
  complete(t, p) {
    return h_flex().gap(8).pl(12).pr(5).h(36).items_center().rounded(10).bg(tint(t.done)).text_size(12.5)
      .child(svg("mods/agent-plans/check.svg").size(14).flex_none().text_color(t.done))
      .child(div().flex_none().text_color(t.done).font_medium().child("Plan complete"))
      .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.dim).child(ago(p.updated ?? 0)))
      .child(ghost(t, `ap-done-clear-${p.key}`, {
        icon: "mods/agent-plans/trash.svg", label: "Clear", tooltip: "Delete this plan",
        onClick: (_e, cx) => this.clearPlan(cx, p.key),
      }));
  }

  empty(t) {
    const line = (text, color = t.dim) => div().text_size(13).text_color(color).whitespace_normal().line_height(1.45).child(text);
    return v_flex().gap(10).px(6).py(4)
      .child(line("No plan in this tab yet.", t.muted))
      .child(line("Approve a Claude Code plan or propose one in Codex. Codex proposals appear as drafts."));
  }

  render(cx) {
    const t = /** @type {Record<string, import("gpui-kit").Color>} */ (theme());
    if (this.button) return this.renderButton(t);
    if (!checking()) this.syncPolling(cx);
    const space = spaces().find((s) => s.active);
    const tab = space?.tabs.find((x) => x.active);
    const list = tab ? this.forTab(space.id, tab.id) : [];
    // Default: the focused agent, else the picked one, else the newest.
    const f = focused();
    const focusedKey = list.find((p) => p.terminal && (p.terminal === f?.agent || p.terminal === f?.terminal))?.key;
    const pickedKey = tab && list.some((p) => p.key === this.pick[tab.id]) ? this.pick[tab.id] : null;
    const selected = list.find((p) => p.key === (pickedKey ?? focusedKey)) ?? list[0];
    const row = this.connectRow(t);

    return v_flex().id("ap-root").size_full().bg(t.background).text_color(t.foreground)
      .child(h_flex().h(44).flex_none().pl(18).pr(10).gap(2).items_center()
        .child(div().flex_1().text_size(14).font_semibold().child("Plan"))
        .child(div().id("ap-agents").size(26).rounded(6).flex().items_center().justify_center()
          .text_color(this.showConnect ? t.foreground : t.dim).cursor_pointer().tooltip("Connected agents")
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click((_e, cx) => { this.showConnect = !this.showConnect; cx.notify(); })
          .child(svg("mods/agent-plans/settings.svg").size(15)))
        .child(div().id("ap-repo").size(26).rounded(6).flex().items_center().justify_center()
          .text_color(t.dim).cursor_pointer().tooltip("Agent Plans on GitHub")
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click(() => openLink(REPO))
          .child(svg("mods/agent-plans/github.svg").size(15)))
        .child(div().id("ap-close").size(26).rounded(6).flex().items_center().justify_center()
          .text_size(13).text_color(t.dim).cursor_pointer().tooltip("Hide panel")
          .hover((s) => s.bg(t.hover).text_color(t.foreground))
          .on_click(() => run("layout.hide", { id: "panel" }))
          .child("✕")))
      .when(list.length > 1, (el) => el.child(this.chips(t, list, selected, tab.id)))
      .child(v_flex().id("ap-scroll").flex_1().min_h(0).px(12).pb(12).overflow_y_scrollbar()
        .when(Boolean(this.readError), (el) => el.child(div().px(6).py(8).text_size(12)
          .text_color(t.blocked).whitespace_normal().child(this.readError)))
        .when(Boolean(selected || !this.readError), (el) => el.child(selected ? this.plan(t, selected) : this.empty(t))))
      .when(Boolean(this.editError), (el) => el.child(div().px(18).py(8).text_size(12)
        .text_color(t.blocked).whitespace_normal().child(this.editError)))
      .when(Boolean(row), (el) => el.child(row));
  }
}
