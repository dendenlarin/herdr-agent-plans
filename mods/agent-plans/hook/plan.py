#!/usr/bin/env python3
"""Agent Plans for Herdr: hook and CLI that keep each agent's plan in one JSON file.

Hooks (JSON on stdin, always exit 0, never block the agent):
  plan.py claude   Claude Code: PostToolUse(ExitPlanMode|TodoWrite|TaskCreate|TaskUpdate),
                   TaskCreated, TaskCompleted
  plan.py codex    Codex: Stop (<proposed_plan> in the last message), UserPromptSubmit,
                   PostToolUse(update_plan)

CLI for agents (the terminal comes from $HC_TERMINAL_ID, or --terminal <id> before the command):
  plan.py next                      current stage done, the next one becomes current
  plan.py done                      every stage done
  plan.py mark <n> done|doing|todo  set stage n (from 1)
  plan.py toggle <n>                stage n done <-> not done (the Plan panel's stage marks)
  plan.py set --title "T" "doing:step" "todo:step" ...
  plan.py clear
  plan.py show

Connecting the hooks (used by the Plan panel's agent chips):
  plan.py status                    present, connected, outdated per agent (connected: null with error if unknown)
  plan.py connect claude|codex      add the hooks (backup: <config>.bak-agent-plans)
  plan.py disconnect claude|codex   remove exactly these hooks

Data: $HERDR_APP_HOME (default ~/.config/herdr-app) /data/agent-plans/<terminal>.json
Debug log of raw hook input: set AGENT_PLANS_DEBUG=1 -> data/agent-plans/.log/events.jsonl
"""
import contextlib
import copy
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # Windows: no locking
    fcntl = None

HOME = os.environ.get("HERDR_APP_HOME") or os.path.expanduser("~/.config/herdr-app")
PLANS = os.path.join(HOME, "data", "agent-plans")
LOG = os.path.join(PLANS, ".log", "events.jsonl")
LOG_KEEP = 200
KEEP_DAYS = 7  # plans not updated for this long are deleted
SELF = os.path.abspath(__file__)

# Every status maps to one of three words.
STATUS = {
    "pending": "pending", "todo": "pending", "open": "pending",
    "in_progress": "in_progress", "doing": "in_progress", "active": "in_progress",
    "completed": "completed", "done": "completed", "complete": "completed",
}


# ---------- storage ----------

def safe_key(address):
    """Terminal address -> file name: letters, digits, "_" and "-" only (can't escape the data folder)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", address) if address else None


def terminal():
    """The hc terminal address. Without it the agent is not running in Herdr: nowhere to show a plan."""
    return safe_key(os.environ.get("HC_TERMINAL_ID"))


def codex_candidates(data):
    """Collect live local Codex terminals outside the plan lock. A folder only narrows the search."""
    cwd = data.get("cwd")
    session = data.get("session_id")
    if not session or not isinstance(cwd, str) or not os.path.isabs(cwd):
        return []
    cwd = os.path.realpath(cwd)
    hc = shutil.which("hc") or os.path.expanduser("~/.local/bin/hc")

    def run(*args):
        result = subprocess.run([hc, *args, "--json"], capture_output=True, text=True, timeout=3, check=True)
        return json.loads(result.stdout)

    found = []
    for t in run("ls").get("terminals", []):
        address = t["address"]
        if "/" in address or t.get("state") != "live" or t.get("agent") != "codex":
            continue
        info = run("get", address)
        fg = info.get("foreground") or {}
        if info.get("state") != "live" or not fg.get("cwd") or os.path.realpath(fg["cwd"]) != cwd:
            continue
        reports = [r for r in (t, t.get("report"), info, info.get("status"), info.get("report"))
                   if isinstance(r, dict)]
        if any(r.get("app") not in (None, "codex") for r in reports):
            continue
        sessions = {r[k] for r in reports for k in ("session_id", "thread_id", "session") if r.get(k)}
        if sessions and sessions != {session}:
            continue
        # A shared server can inherit a different terminal's ID.
        direct = address == terminal() and "--no-daemon" in (fg.get("argv") or [])
        title = norm((info.get("title") or "").split(" | ")[0])
        found.append((safe_key(address), bool(sessions), direct, title))
    return found


def codex_terminal(data, candidates=None):
    """Choose one owner under the lock, including for a new implementation thread."""
    if candidates is None:
        candidates = codex_candidates(data)
    matches = [key for key, reported, _, _ in candidates if reported]
    if not matches:
        matches = [key for key, _, direct, _ in candidates if direct]
    if not matches and any(title for _, _, _, title in candidates):
        name = thread_name(data)
        matches = [key for key, _, _, title in candidates
                   if name and len(title) >= 8 and name.startswith(title)]
    if not matches:
        for key, *_ in candidates:
            saved = load(key) or {}
            if saved.get("app") == "codex" and saved.get("session") == data["session_id"]:
                matches.append(key)
    return matches[0] if len(matches) == 1 else None


def thread_name(data):
    """Codex thread name by session id from <CODEX_HOME>/session_index.jsonl (last entry)."""
    tp = data.get("transcript_path") or ""
    home = tp.split(os.sep + "sessions" + os.sep)[0] if os.sep + "sessions" + os.sep in tp else CODEX_HOME
    name = None
    try:
        with open(os.path.join(home, "session_index.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line)
                    if entry.get("id") == data.get("session_id"):
                        name = entry.get("thread_name") or name
                except (ValueError, AttributeError):
                    continue
    except Exception:
        pass
    return norm(name) if name else None


def path_for(key):
    return os.path.join(PLANS, key + ".json")


def load(key):
    try:
        with open(path_for(key), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


@contextlib.contextmanager
def locked():
    """Hooks run in parallel (several TaskCreate per turn): read and write plans one at a time."""
    os.makedirs(PLANS, exist_ok=True)
    with open(os.path.join(PLANS, ".lock"), "a") as f:
        if fcntl:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def save(key, plan):
    os.makedirs(PLANS, exist_ok=True)
    plan["terminal"] = key
    plan["updated"] = int(time.time() * 1000)
    # Atomic write: the panel never sees half a file.
    fd, tmp = tempfile.mkstemp(dir=PLANS, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path_for(key))
    prune()


def prune():
    """Delete plans (and leftover temp files) not updated for KEEP_DAYS: the folder stays small."""
    cutoff = time.time() - KEEP_DAYS * 86400
    for name in os.listdir(PLANS):
        path = os.path.join(PLANS, name)
        try:
            if (name.endswith(".json") or name.startswith(".tmp-")) and os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def debug_log(kind, data):
    if not os.environ.get("AGENT_PLANS_DEBUG"):
        return
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        lines = []
        if os.path.exists(LOG):
            with open(LOG, encoding="utf-8") as f:
                lines = f.readlines()[-(LOG_KEEP - 1):]
        lines.append(json.dumps({"t": int(time.time()), "src": kind, "hc": os.environ.get("HC_TERMINAL_ID"),
                                 "data": data}, ensure_ascii=False) + "\n")
        atomic_text(LOG, "".join(lines))
    except Exception:
        pass


def as_obj(v):
    """tool_input / tool_response may arrive as a JSON string."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return {}
    return v if isinstance(v, (dict, list)) else {}


def emit_context(event, text):
    """Add a hint to the agent's context (Claude and Codex read the same format)."""
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def reminder(app, steps):
    """Once per plan: the stages as parsed, how to correct them and how to mark progress."""
    cmd = f'python3 "{SELF}"'
    stages = "\n".join(f"{i}. {s['text']}" for i, s in enumerate(steps, 1))
    head = f"Herdr Agent Plans shows this approved plan in the Plan panel as these stages:\n{stages}\n"
    if app == "codex":
        return head + ("If they don't match the plan's stages, call update_plan with the right ones: they replace these. "
                       "Track progress with update_plan using the stage names, and mark a stage completed as soon as "
                       f"it is done, the last one too. If update_plan is unavailable, run: {cmd} next")
    return head + ("If they don't match the plan's stages, replace them: "
                   f'{cmd} set --title "<plan title>" "doing:<first stage>" "todo:<next stage>" ...\n'
                   f"Each time you finish a stage, immediately run: {cmd} next  "
                   "(marks the current stage done and starts the next one). "
                   "This includes the last stage: run it once more when the whole plan is done.")


# ---------- markdown plan parsing ----------

# Plan sections that are not work stages (English and Russian headings).
SKIP_SECTIONS = ("context", "контекст", "background", "предыстория", "итог", "summary", "вопросы",
                 "questions", "риски", "risks", "ссылки", "links", "notes", "заметки", "overview", "обзор")
SKIP_ANYWHERE = ("context", "контекст", "out of scope", "non-goals", "вне объ", "не входит")
STAGE = re.compile(r"^(этап|шаг|фаза|часть|step|phase|stage|part|milestone)\b|^\d+[.)]?\s", re.I)
VERIFY = re.compile(r"^(проверка|верификация|тест|verification|verify|testing|validation|test plan)", re.I)


def clean(s):
    return re.sub(r"\*\*|`|(?<![\w])_|_(?![\w])", "", s).strip()


def short(item):
    """"**Lead.** details..." -> "Lead"; else up to the end of the sentence or ";", at most 110."""
    m = re.match(r"^\*\*(.+?)\*\*", item)
    if m:
        return clean(m.group(1)).rstrip(".:")
    t = clean(item)
    t = re.split(r"(?<=[.!?])\s|;\s", t, maxsplit=1)[0].rstrip(".")
    return t if len(t) <= 110 else t[:107].rstrip() + "…"


def is_service(head):
    h = head.lower()
    return h.startswith(SKIP_SECTIONS) or any(w in h for w in SKIP_ANYWHERE)


def parse_markdown_plan(text):
    """Title: the first "# ". Stages: "## " sections minus service ones. If none of them is an
    explicit stage ("Step 1", "Phase 2", "3. ..."), a section with "### " subheadings is replaced
    by them (except verification); if any is, only explicit stages and verification stay.
    A stage's points are its top-level list items. No headings: the numbered list.
    Code blocks are skipped."""
    title, sections, numbered, parent, cur, code = "", [], [], None, None, False
    for line in (text or "").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            code = not code
            continue
        if code:
            continue
        m = re.match(r"^(#{1,3})\s+(.+)", line)
        if m:
            head = m.group(2).strip()
            if len(m.group(1)) == 1:
                title = title or head
            elif len(m.group(1)) == 2 or parent is None:
                parent = cur = {"head": head, "items": [], "kids": []}
                sections.append(cur)
            else:
                cur = {"head": head, "items": []}
                parent["kids"].append(cur)
            continue
        m = re.match(r"^(?:[-*]|\d+[.)])\s+(.+)", line)  # top-level item, not indented
        if m:
            if cur is not None:
                cur["items"].append(m.group(1).strip())
                if cur is not parent:
                    parent["items"].append(m.group(1).strip())
            elif re.match(r"^\d", line):
                numbered.append(m.group(1).strip())
    work = [s for s in sections if not is_service(s["head"])]
    if not any(STAGE.match(s["head"]) for s in work):
        # "## Steps" -> "### 1. ...": stages one level down.
        work = [k for s in work for k in
                ([k for k in s["kids"] if not is_service(k["head"])]
                 if s["kids"] and not VERIFY.match(s["head"]) else [s])]
    if any(STAGE.match(s["head"]) for s in work):
        work = [s for s in work if STAGE.match(s["head"]) or VERIFY.match(s["head"])]
    if work:
        steps = [{"text": clean(s["head"]), "status": "pending", "items": [short(i) for i in s["items"][:12]]}
                 for s in work[:20]]
    else:
        steps = [{"text": short(n), "status": "pending", "items": []} for n in numbered[:20]]
    return clean(title), steps


def plan_from_markdown(key, app, session, text, source):
    """Keep proposals pending. Start the first stage only for an accepted plan."""
    title, steps = parse_markdown_plan(text)
    if steps:
        if source != "proposal":
            steps[0]["status"] = "in_progress"
        save(key, {"app": app, "session": session, "source": source, "title": title, "steps": steps})
    return steps


def norm(s):
    return re.sub(r"\W+", " ", (s or "").lower()).strip()


# ---------- Codex ----------

PROPOSED = re.compile(r"<proposed_plan>\s*\n(.*?)\n\s*</proposed_plan>", re.S)
# An approved Codex plan starts a new thread with this message and the full plan text.
IMPLEMENT = "A previous agent produced the plan below"


def is_implementation(data):
    return re.match(rf"\s*{re.escape(IMPLEMENT)}\b", data.get("prompt") or "") is not None


def codex_needs_terminal(data):
    event = data.get("hook_event_name")
    return ((event == "UserPromptSubmit" and is_implementation(data))
            or (event == "PostToolUse" and data.get("tool_name") == "update_plan")
            or (event == "Stop" and bool(PROPOSED.search(data.get("last_assistant_message") or ""))))


def from_codex(data, key):
    event = data.get("hook_event_name")
    session = data.get("session_id")

    if not session:
        return

    if event == "Stop":
        # Codex Plan Mode returns the plan to approve as a <proposed_plan> block in its last message.
        m = PROPOSED.findall(data.get("last_assistant_message") or "")
        if m:
            plan_from_markdown(key, "codex", session, m[-1], "proposal")
        return

    if event == "UserPromptSubmit" and is_implementation(data):
        # Only the explicit implementation prompt supplies approved text, even in a new thread.
        steps = plan_from_markdown(key, "codex", session, data["prompt"], "plan-mode")
        if steps:
            emit_context("UserPromptSubmit", reminder("codex", steps))
        return

    if event == "PostToolUse" and data.get("tool_name") == "update_plan":
        inp = as_obj(data.get("tool_input"))
        new = [{"text": s.get("step", ""), "status": STATUS.get(s.get("status"), "pending")}
               for s in inp.get("plan", []) if isinstance(s, dict)]
        if not new:
            return
        old = load(key) or {}
        same_session = old.get("app") == "codex" and old.get("session") == session
        if same_session and old.get("steps"):
            # Stages match the Plan Mode plan: copy statuses only, keep the points.
            by_name = {norm(s["text"]): s for s in old["steps"]}
            if all(norm(s["text"]) in by_name for s in new):
                for s in new:
                    by_name[norm(s["text"])]["status"] = s["status"]
                if old.get("source") == "proposal":
                    old["source"] = "update_plan"
                save(key, old)
                return
        save(key, {"app": "codex", "session": session, "source": "update_plan",
                   "title": old.get("title", "") if same_session else "",
                   "note": inp.get("explanation") or "", "steps": new})


# ---------- Claude Code ----------

def from_claude(data, key):
    event = data.get("hook_event_name")
    tool = data.get("tool_name")
    session = data.get("session_id")
    inp = as_obj(data.get("tool_input"))
    resp = as_obj(data.get("tool_response"))
    old = load(key) or {}
    if old.get("app") != "claude-code" or not session or old.get("session") != session:
        old = {}  # new session in the same terminal: start the plan over

    if tool == "ExitPlanMode":
        # Approved plan: markdown in tool_input.plan, else the file at planFilePath.
        text = inp.get("plan") or ""
        path = inp.get("planFilePath") or find_key(resp, "planFilePath") or find_key(resp, "filePath")
        if not text and path and str(path).endswith(".md"):
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except Exception:
                pass
        steps = plan_from_markdown(key, "claude-code", session, text, "plan-mode")
        if steps:
            emit_context("PostToolUse", reminder("claude", steps))
        return

    if tool == "TodoWrite":
        steps = [{"text": t.get("content", ""), "status": STATUS.get(t.get("status"), "pending"),
                  "active": t.get("activeForm")} for t in inp.get("todos", []) if isinstance(t, dict)]
        save(key, {"app": "claude-code", "session": session, "source": "todos",
                   "title": old.get("title", ""), "steps": steps})
        return

    # Task tools: TaskCreate / TaskUpdate and the TaskCreated / TaskCompleted events.
    if old.get("source") not in (None, "tasks"):
        old = {"title": old.get("title", "")}  # don't mix tasks with a plan-mode plan
    tasks = old.get("tasks", {})
    if tool == "TaskCreate" or event == "TaskCreated":
        text = inp.get("subject") or data.get("task_subject") or ""
        tid = find_id(resp) or data.get("task_id")
        if not tid:
            # One task can arrive twice (event and PostToolUse): without an id, merge by text.
            tid = next((k for k, v in tasks.items() if v.get("text") == text), None) \
                or max([int(k) for k in tasks if k.isdigit()] or [0]) + 1
        tid = str(tid)
        prev = tasks.get(tid, {})
        tasks[tid] = {"text": text or prev.get("text", ""), "status": prev.get("status", "pending"),
                      "active": inp.get("activeForm") or prev.get("active")}
    elif tool == "TaskUpdate" or event == "TaskCompleted":
        tid = str(inp.get("taskId") or inp.get("task_id") or data.get("task_id") or "")
        if not tid:
            return
        t = tasks.setdefault(tid, {"text": "", "status": "pending"})
        status = "completed" if event == "TaskCompleted" else inp.get("status")
        if status == "deleted":
            tasks.pop(tid, None)
        else:
            if status:
                t["status"] = STATUS.get(status, t["status"])
            for src, dst in (("subject", "text"), ("activeForm", "active")):
                if inp.get(src):
                    t[dst] = inp[src]
            if data.get("task_subject") and not t["text"]:
                t["text"] = data["task_subject"]
    else:
        return
    order = sorted(tasks, key=lambda k: (not k.isdigit(), int(k) if k.isdigit() else 0, k))
    save(key, {"app": "claude-code", "session": session, "source": "tasks", "title": old.get("title", ""),
               "tasks": tasks, "steps": [dict(tasks[k], id=k) for k in order]})


def find_key(obj, name):
    if isinstance(obj, dict):
        if isinstance(obj.get(name), str):
            return obj[name]
        obj = list(obj.values())
    if isinstance(obj, list):
        for v in obj:
            r = find_key(v, name)
            if r:
                return r
    return None


def find_id(obj):
    """Id of the created task in the tool response (the format is undocumented)."""
    if isinstance(obj, dict):
        for k in ("taskId", "task_id", "id"):
            if isinstance(obj.get(k), (str, int)) and str(obj[k]).strip():
                return obj[k]
        for v in obj.values():
            r = find_id(v)
            if r:
                return r
    return None


# ---------- connecting hooks ----------

HOOK_CMD = ('P="${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/agent-plans/hook/plan.py"; '
            '[ -f "$P" ] && python3 "$P" %s || true')
CLAUDE_CFG = os.path.expanduser("~/.claude/settings.json")
CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
CODEX_CFG = os.path.join(CODEX_HOME, "config.toml")
CODEX_BEGIN, CODEX_END = "# >>> agent-plans (Herdr Agent Plans)", "# <<< agent-plans"
CLAUDE_EVENTS = {"PostToolUse": "ExitPlanMode|TodoWrite|TaskCreate|TaskUpdate", "TaskCreated": None,
                 "TaskCompleted": None}
CODEX_EVENTS = {"Stop": None, "UserPromptSubmit": None, "PostToolUse": "^update_plan$"}


def read(path):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def atomic_text(path, text, mode=0o600, *, backup=False):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-agent-plans-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(f.fileno(), mode)
            else:
                os.chmod(tmp, mode)
            os.fsync(f.fileno())
        if backup:
            try:
                os.link(tmp, path)  # publish a complete backup without replacing an earlier one
            except FileExistsError:
                pass
        else:
            os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_with_backup(path, before, after):
    if before == after:
        return
    real = os.path.realpath(path)
    os.makedirs(os.path.dirname(real), exist_ok=True)
    try:
        mode = stat.S_IMODE(os.stat(real).st_mode)
    except FileNotFoundError:
        mode = None
    if read(real) != before:
        raise ValueError("config changed while editing; retry")
    if mode is not None:
        atomic_text(path + ".bak-agent-plans", before, mode, backup=True)
    if os.path.realpath(path) != real or read(real) != before:
        raise ValueError("config changed while editing; retry")
    atomic_text(real, after, mode if mode is not None else 0o600)


def command_hook(agent):
    return {"type": "command", "command": HOOK_CMD % agent, "timeout": 5}


def split_hooks(cfg, agent):
    """Remove only our commands from a parsed copy and return their groups for status."""
    ours = {}
    hooks = cfg.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"expected a {agent} hooks table or object")
    for event, groups in list(hooks.items()):
        if not isinstance(groups, list):
            continue  # Codex also stores ordinary tables such as hooks.state here
        kept = []
        for group in groups:
            entries = group.get("hooks", []) if isinstance(group, dict) else []
            owned = [h for h in entries if isinstance(h, dict) and h.get("type") == "command"
                     and h.get("command") == HOOK_CMD % agent]
            if not owned:
                kept.append(group)
                continue
            ours.setdefault(event, []).append({**group, "hooks": owned})
            remaining = [h for h in entries if h not in owned]
            if remaining or set(group) - {"matcher", "hooks"}:
                kept.append({**group, "hooks": remaining})
        if kept:
            hooks[event] = kept
        elif groups:
            del hooks[event]
    if ours and not hooks:
        del cfg["hooks"]
    return ours


def hook_groups(agent):
    events = CLAUDE_EVENTS if agent == "claude" else CODEX_EVENTS
    return {event: [{**({"matcher": matcher} if matcher else {}), "hooks": [command_hook(agent)]}]
            for event, matcher in events.items()}


def parse_codex(text):
    try:
        import tomllib
    except ImportError:
        raise ValueError("Python 3.11+ with tomllib is required to check or edit Codex hooks") from None
    return tomllib.loads(text)


def hook_status():
    status = {}
    for agent, path in (("claude", CLAUDE_CFG), ("codex", CODEX_CFG)):
        result = {"present": os.path.isdir(os.path.dirname(path)), "connected": None, "outdated": False}
        try:
            text = read(path)
            cfg = (json.loads(text) if text.strip() else {}) if agent == "claude" else parse_codex(text)
            ours = split_hooks(cfg, agent)
            result["connected"] = bool(ours)
            result["outdated"] = bool(ours) and ours != hook_groups(agent)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            result["error"] = f"{os.path.basename(path)}: {e}"
        status[agent] = result
    return status


def claude_set(on):
    text = read(CLAUDE_CFG)
    cfg = json.loads(text) if text.strip() else {}
    ours = split_hooks(cfg, "claude")
    groups = hook_groups("claude")
    if (on and ours == groups) or (not on and not ours):
        return
    if on:
        for event, entries in groups.items():
            cfg.setdefault("hooks", {}).setdefault(event, []).extend(entries)
    write_with_backup(CLAUDE_CFG, text, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def codex_block():
    cmd = HOOK_CMD % "codex"
    block = [CODEX_BEGIN]
    for event, matcher in CODEX_EVENTS.items():
        block += [f"[[hooks.{event}]]"] + ([f'matcher = "{matcher}"'] if matcher else [])
        block += [f"[[hooks.{event}.hooks]]", 'type = "command"', f"command = '{cmd}'", "timeout = 5", ""]
    block[-1] = CODEX_END
    return "\n".join(block)


def codex_without_hooks(text):
    """Remove recognizable generated lines. The caller verifies the parsed result."""
    lines = text.splitlines(keepends=True)
    stripped = [line.strip() for line in lines]
    begin = [i for i, line in enumerate(stripped) if line == CODEX_BEGIN]
    end = [i for i, line in enumerate(stripped) if line == CODEX_END]
    if (begin or end) and (len(begin) != 1 or len(end) != 1 or begin[0] >= end[0]):
        raise ValueError("ambiguous Agent Plans markers")
    remove = set(begin + end)
    headers = [i for i, line in enumerate(stripped) if line.startswith("[")]
    for start, stop in zip(headers, headers[1:] + [len(lines)]):
        if not re.fullmatch(r"\[\[hooks\.\w+\.hooks\]\]", stripped[start]):
            continue
        fields = [i for i in range(start + 1, stop) if stripped[i] and not stripped[i].startswith("#")]
        # Recognize simple assignments, including TOML's two quote styles. Leave
        # multiline values, inline comments and unfamiliar fields for manual review.
        field = r"""(?:type|command)\s*=\s*(?:'[^']*'|"(?:[^"\\]|\\.)*")|timeout\s*=\s*\d+"""
        if fields and all(re.fullmatch(field, stripped[i]) for i in fields):
            entry = parse_codex("\n".join(stripped[i] for i in fields))
            if entry.get("type") == "command" and entry.get("command") == HOOK_CMD % "codex":
                remove.update([start, *fields])
    # A generated parent with no surviving children can go too. Keep comments and spacing.
    for index, start in enumerate(headers):
        match = re.fullmatch(r"\[\[hooks\.(\w+)\]\]", stripped[start])
        if not match:
            continue
        children = []
        child_header = re.compile(rf"\[\[hooks\.{match[1]}\.hooks\]\](?:\s*#.*)?")
        for child in headers[index + 1:]:
            if not child_header.fullmatch(stripped[child]):
                break
            children.append(child)
        if children and all(child in remove for child in children):
            stop = children[0]
            fields = [i for i in range(start + 1, stop) if stripped[i] and not stripped[i].startswith("#")]
            if all(re.fullmatch(r"""matcher\s*=\s*(?:'[^']*'|"[^"]*")""", stripped[i]) for i in fields):
                remove.update([start, *fields])
    return "".join(line for i, line in enumerate(lines) if i not in remove)


def codex_set(on):
    text = read(CODEX_CFG)
    before = parse_codex(text)
    expected = copy.deepcopy(before)
    ours = split_hooks(expected, "codex")
    groups = hook_groups("codex")
    if (on and ours == groups) or (not on and not ours):
        return
    after = codex_without_hooks(text) if ours else text
    if on:
        newline = "\r\n" if "\r\n" in text else "\n"
        if after and not after.endswith("\n"):
            after += newline
        after += codex_block().replace("\n", newline) + newline
        for event, entries in groups.items():
            expected.setdefault("hooks", {}).setdefault(event, []).extend(entries)
    if parse_codex(after) != expected:
        raise ValueError("ambiguous Agent Plans hooks; config was left unchanged")
    write_with_backup(CODEX_CFG, text, after)


# ---------- CLI ----------

def cli(argv):
    key = terminal()
    if argv[:1] == ["--terminal"] and len(argv) > 1:  # the Plan panel names the terminal
        key, argv = safe_key(argv[1]), argv[2:]
    cmd = argv[0] if argv else ""
    if cmd in ("", "-h", "--help", "help"):
        print(__doc__)
        return
    if cmd == "status":
        print(json.dumps(hook_status()))
        return
    if cmd in ("connect", "disconnect") and len(argv) == 2 and argv[1] in ("claude", "codex"):
        try:
            (claude_set if argv[1] == "claude" else codex_set)(cmd == "connect")
        except Exception as e:  # e.g. a broken settings.json: leave the config alone
            print(json.dumps({**hook_status(), "error": f"{CLAUDE_CFG if argv[1] == 'claude' else CODEX_CFG}: {e}"}))
            sys.exit(1)
        print(json.dumps(hook_status()))
        return
    if not key:
        sys.exit("agent-plans: HC_TERMINAL_ID is not set; run this inside a Herdr terminal")
    try:
        with locked():
            edit_plan(cmd, argv, key)
    except OSError as e:
        sys.exit(f"agent-plans: {e}")


def edit_plan(cmd, argv, key):
    if cmd == "clear":
        try:
            os.remove(path_for(key))
        except FileNotFoundError:
            pass
        return
    if cmd == "show":
        print(json.dumps(load(key), ensure_ascii=False, indent=1))
        return
    if cmd == "set":
        title, steps, rest = "", [], argv[1:]
        while rest:
            a = rest.pop(0)
            if a == "--title" and rest:
                title = rest.pop(0)
                continue
            st, sep, text = a.partition(":")
            if not sep or st.strip() not in STATUS:
                st, text = "todo", a
            steps.append({"text": text.strip(), "status": STATUS[st.strip()], "items": []})
        old = load(key) or {}
        save(key, {"app": old.get("app") or "agent", "session": old.get("session"), "source": "manual",
                   "title": title, "steps": steps})
        return
    plan = load(key)
    if not plan or not plan.get("steps"):
        sys.exit("agent-plans: no plan for this terminal yet")
    steps = plan["steps"]
    if cmd == "next":
        cur = next((i for i, s in enumerate(steps) if s["status"] == "in_progress"), None)
        if cur is not None:
            steps[cur]["status"] = "completed"
        nxt = next((i for i, s in enumerate(steps) if s["status"] == "pending"), None)
        if nxt is not None:
            steps[nxt]["status"] = "in_progress"
    elif cmd == "done":
        for s in steps:
            s["status"] = "completed"
    elif cmd in ("mark", "toggle") and len(argv) >= 2 and argv[1].isdigit():
        i = int(argv[1]) - 1
        if not 0 <= i < len(steps):
            sys.exit(f"agent-plans: stage {argv[1]} does not exist (1..{len(steps)})")
        if cmd == "mark" and len(argv) >= 3 and argv[2] in STATUS:
            steps[i]["status"] = STATUS[argv[2]]
        elif cmd == "toggle":
            steps[i]["status"] = "pending" if steps[i]["status"] == "completed" else "completed"
            # Keep one stage current: the first one left to do.
            if not any(s["status"] == "in_progress" for s in steps):
                nxt = next((s for s in steps if s["status"] == "pending"), None)
                if nxt:
                    nxt["status"] = "in_progress"
        else:
            sys.exit(__doc__)
    else:
        sys.exit(__doc__)
    if plan.get("source") == "proposal":
        plan["source"] = "manual"  # an explicit CLI edit starts manual tracking
    # Plan built from Claude tasks: the next TaskUpdate rebuilds steps from tasks, so update them too.
    for s in steps:
        if s.get("id") in plan.get("tasks", {}):
            plan["tasks"][s["id"]]["status"] = s["status"]
    save(key, plan)
    done = sum(s["status"] == "completed" for s in steps)
    print(f"agent-plans: {done}/{len(steps)} done")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode in ("codex", "claude"):
        try:
            data = json.loads(sys.stdin.read() or "{}")
            if os.environ.get("AGENT_PLANS_DEBUG"):
                with locked():
                    debug_log(mode, data)
            if mode == "claude":
                key = terminal()
                if key:
                    with locked():
                        from_claude(data, key)
            elif codex_needs_terminal(data):
                candidates = codex_candidates(data)
                if candidates:
                    with locked():
                        key = codex_terminal(data, candidates)
                        if key:
                            from_codex(data, key)
        except Exception as e:  # a hook must never break the agent
            if os.environ.get("AGENT_PLANS_DEBUG"):
                try:
                    with locked():
                        debug_log(mode + "-error", {"error": repr(e)})
                except OSError:
                    pass
        sys.exit(0)
    cli(sys.argv[1:])


if __name__ == "__main__":
    main()
