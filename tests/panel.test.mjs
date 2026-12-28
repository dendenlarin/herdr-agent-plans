// Exercise the actual view with in-memory Herdr and GPUI bindings. No desktop required.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("../mods/agent-plans/main.js", import.meta.url), "utf8")
  .replace(/^import .*$/gm, "").replace("export default class", "class");

function panel(bindings = {}) {
  const text = [], ids = [];
  function element() {
    const node = new Proxy({}, {
      get: (_, method) => (value, callback) => {
        if (method === "when" && value) callback(node);
        if (method === "child" && typeof value === "string") text.push(value);
        if (method === "id") ids.push(value);
        return node;
      },
    });
    return node;
  }
  const AgentPlans = runInNewContext(source + "\nAgentPlans", {
    View: class {}, div: element, svg: element, h_flex: element, v_flex: element,
    props: () => ({}), theme: () => ({}), focused: () => null, checking: () => false,
    spaces: () => [], panes: () => [], agents: () => [], terminals: () => [],
    ...bindings,
  });
  const view = new AgentPlans();
  view.init({});
  return { view, text, ids };
}

test("the button registers once and leaves unexpected panel data alone", () => {
  let value;
  const writes = [];
  const render = () => panel({
    props: () => ({ button: true }), shared: () => value,
    setShared(key, panels) { writes.push([key, [...panels]]); value = panels; },
  });
  render();
  render();
  value = { other: true };
  render();
  assert.deepEqual(writes, [["workspace.panels", ["files", "changes", "plans"]]]);
});

test("status backgrounds use the same tint across theme formats", () => {
  const tint = runInNewContext(source + "\ntint", { View: class {} });
  assert.equal(tint("#abc"), "#aabbcc1f");
  assert.equal(tint("#aabbcc"), "#aabbcc1f");
  assert.equal(tint("#aabbccff"), "#aabbcc1f");
});

const saved = { key: "t1", terminal: "t1", app: "codex", session: "s1", updated: Date.now(),
  title: "Build", steps: [{ text: "Write tests", status: "pending" }] };

test("a reused terminal cannot relabel a different app or session as live", () => {
  const agent = { address: "t1", space: "s", tab: "a", app: "codex" };
  const term = { address: "t1", state: "live", report: { app: "codex", session_id: "s1" } };
  const { view } = panel({ agents: () => [agent], terminals: () => [term] });
  const plans = () => view.forTab("s", "a");
  view.plans = [{ ...saved, app: "claude-code", updated: Date.now() - 3 * 86400000 }];
  assert.equal(plans().length, 0);
  view.plans = [saved];
  assert.equal(plans()[0].live, true);
  assert.equal(view.forTab("s", "b").length, 0);
  term.report.session_id = "other";
  assert.equal(plans().length, 0);
  term.report = { thread_id: "s1" };
  agent.app = "claude-code";
  assert.equal(plans().length, 0);
  agent.app = "codex";
  term.created_ms = saved.updated + 1;
  assert.equal(plans().length, 0);
});

test("a shell keeps only recently closed plans in its own tab", () => {
  const term = { address: "t1", state: "live", labels: { "herdr.space": "s", "herdr.tab": "a" } };
  const { view } = panel({ terminals: () => [term] });
  view.plans = [saved];
  assert.equal(view.forTab("s", "a")[0].live, false);
  view.plans = [{ ...saved, updated: Date.now() - 3600000 }];
  assert.equal(view.forTab("s", "a").length, 0);
  term.agent = "codex";
  assert.equal(view.forTab("s", "a")[0].live, true);
});

test("drafts have no progress controls or working indicator", () => {
  const { view, text, ids } = panel();
  const plan = { ...saved, live: true, agent: { status: "working" } };
  view.plan({}, { ...plan, source: "proposal" });
  assert.ok(text.includes("draft") && text.includes("Write tests"));
  assert.ok(!text.includes("working") && !text.includes("0 of 1"));
  assert.ok(!ids.includes("ap-mark-t1-0"));
  view.plan({}, { ...plan, source: "plan-mode" });
  assert.ok(text.includes("working") && ids.includes("ap-mark-t1-0"));
});

test("an unknown connection explains the failure and offers no unsafe edit", () => {
  const { view, text, ids } = panel();
  view.hooks = {
    claude: { present: true, connected: false },
    codex: { present: true, connected: null, error: "config.toml: invalid key" },
  };
  view.connectRow({});
  assert.ok(text.includes("Couldn't check Codex. config.toml: invalid key"));
  assert.ok(ids.includes("ap-connect-claude") && !ids.includes("ap-connect-codex"));
});

function clock() {
  const timers = new Map();
  let rendering = false, notifications = 0;
  const schedule = (once) => (ms, run) => {
    timers.set(run, { ms, once });
    return { cancel: () => timers.delete(run) };
  };
  const cx = {
    timer: { after: schedule(true), every: schedule(false) },
    spawn: (fn) => fn(cx),
    notify() {
      assert.equal(rendering, false, "cx.notify() is not allowed during the render phase");
      notifications++;
    },
  };
  return {
    timers, notifications: () => notifications,
    render(view) {
      rendering = true;
      try { view.render(cx); } finally { rendering = false; }
    },
    async tick(ms) {
      for (const [run, task] of [...timers]) {
        if (ms !== task.ms) continue;
        if (task.once) timers.delete(run);
        run(cx);
      }
      await new Promise(setImmediate);
    },
  };
}

test("hidden panels release their timer and watch, then resume only once", async () => {
  const body = { id: "panel-body", active: "plans" };
  const layout = { id: "panel", hidden: true, children: [body] };
  const win = { visible: true };
  const { timers, render, tick } = clock();
  const watches = new Set();
  let reads = 0, checks = 0;
  const { view } = panel({
    window: () => win, layout: () => layout, appHome: () => "/mock",
    fs: { async readdir() { reads++; return []; }, async mkdir() {} },
    exec: async () => { checks++; return { stdout: "{}" }; },
    watchFolder() {
      let release;
      const watch = new Promise((resolve) => { release = resolve; });
      watches.add(watch);
      watch.cancel = () => { watches.delete(watch); release([]); };
      return watch;
    },
  });
  const active = () => [timers.size, watches.size, reads, checks];
  render(view);
  assert.deepEqual(active(), [0, 0, 0, 0]);
  layout.hidden = false;
  render(view);
  layout.hidden = true;
  await tick(1);
  assert.deepEqual(active(), [0, 0, 0, 0]);
  layout.hidden = false;
  render(view);
  render(view);
  assert.deepEqual(active(), [1, 0, 0, 0]);
  await tick(1);
  assert.deepEqual(active(), [1, 1, 1, 1]);
  body.active = "files"; // Stack changes can hide a copy without another render.
  await tick(3000);
  assert.deepEqual(active(), [0, 0, 1, 1]);
  body.active = "plans";
  render(view);
  await tick(1);
  assert.deepEqual(active(), [1, 1, 2, 2]);
  win.visible = false;
  render(view);
  await tick(3000);
  assert.deepEqual(active(), [0, 0, 2, 2]);
  win.visible = true;
  render(view);
  await tick(1);
  view.close();
  await tick(3000);
  assert.deepEqual(active(), [0, 0, 3, 3]);
  render(view);
  view.close();
  await tick(1);
  assert.deepEqual(active(), [0, 0, 3, 3]);
});

test("synchronous filesystem and process errors are handled after render and reads recover", async () => {
  const { render, tick, notifications } = clock();
  let denied = true, attempts = 0;
  const { view, text } = panel({
    window: () => ({ visible: true }), layout: () => ({}), appHome: () => "/outside",
    spaces: () => [{ id: "s", active: true, tabs: [{ id: "a", active: true }] }],
    agents: () => [{ address: "t1", app: "codex", space: "s", tab: "a" }],
    fs: {
      mkdir() { throw new Error("Read-only directory"); },
      readdir() {
        attempts++;
        if (denied) throw new Error("Outside the allowed home directory");
        return Promise.resolve(["t1.json"]);
      },
    },
    readTextFile: async () => JSON.stringify(saved),
    watchFolder() { throw new Error("Watch unavailable"); },
    exec() { attempts++; throw new Error("No python3"); },
  });
  render(view);
  assert.equal(attempts, 0);
  await tick(1);
  assert.equal(attempts, 2);
  text.length = 0;
  render(view);
  assert.ok(text.some((s) => s.includes("/outside/data/agent-plans") && s.includes("Outside the allowed home")));
  assert.ok(text.some((s) => s.includes("No python3")));
  assert.ok(!text.includes("No plan in this tab yet."));
  const previous = notifications();
  await tick(3000);
  assert.equal(notifications(), previous);
  denied = false;
  await tick(3000);
  text.length = 0;
  render(view);
  assert.ok(text.includes("Build"));
  assert.ok(!text.some((s) => s.includes("Outside the allowed home")));
  denied = true;
  await tick(3000);
  assert.equal(view.plans.length, 0, "stale plans must not remain editable after losing read access");
  view.close();
});
