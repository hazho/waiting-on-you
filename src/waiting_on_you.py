#!/usr/bin/env python3
"""Waiting On You: what your AI coding agents wait on you for, in which session, of which project.

One file, Python standard library only (3.9 or later). It is four things:

* the store: JSON files under WAITING_ON_YOU_HOME (default ~/.waiting-on-you),
* the CLI that agents and people use (add, done, list, watch, open, ...),
* the hook entry point for Claude Code and Codex (`hook`, hook JSON on stdin),
* the installer of those hooks (`setup claude-code`, `setup codex`).

Store layout (docs/SPEC.md has the full format)::

    config.json               projects: name, root, docs globs, ref links
    sessions/<id>.json        one per agent session; only its own hooks write it
    items/open/<id>.json      one per open need
    items/resolved/<id>.json  resolved needs are moved here; nothing is deleted
    bin/waiting_on_you.py     the copy of this file that the hooks run
    INBOX.md                  `md` writes it (a view, not the store)
    hook-errors.log           one line per hook error (a hook never fails a session)

Every write goes to a temporary file first, then a rename, so a reader never
sees half a file. The VS Code extension reads the same files and keeps the
same rules (visible sessions, counts, stale permission prompts).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

__version__ = "0.1.0"

NAME = "Waiting On You"
KINDS = ("decision", "approval", "answer", "action", "review")
KIND_HELP = {
    "decision": "choose between options",
    "approval": "say yes or no",
    "answer": "answer a question",
    "action": "do a step only you can do (a key, a login, a click)",
    "review": "read a change or a document",
}
TOOLS = ("claude-code", "codex")
MAX_MESSAGE = 4000
MAX_PROMPT = 1000
MAX_TITLE = 200
IDLE_HOURS = 12
STALE_PERMISSION_SECONDS = 5
TRANSCRIPT_TAIL_BYTES = 512 * 1024
OPEN_SESSION_URI = {"claude-code": "vscode://anthropic.claude-code/open?session={id}"}
RESUME_COMMAND = {"claude-code": ["claude", "--resume", "{id}"], "codex": ["codex", "resume", "{id}"]}
HOOK_EVENTS = {
    "claude-code": ("SessionStart", "UserPromptSubmit", "Stop", "Notification", "SessionEnd"),
    "codex": ("SessionStart", "UserPromptSubmit", "Stop", "PermissionRequest", "Interrupt", "SessionEnd"),
}
SHORT_TIMEOUT_EVENTS = ("SessionEnd", "Interrupt")  # Codex allows at most 3 seconds for these
WINDOWS = os.name == "nt"  # tests set it to check Windows path rules on Linux


# ---------------------------------------------------------------- basics

def store_home() -> Path:
    env = os.environ.get("WAITING_ON_YOU_HOME")
    return Path(env).expanduser() if env else Path.home() / ".waiting-on-you"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str | None) -> float:
    """Epoch seconds of an ISO time stamp; 0 when it is missing or bad."""
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def age_text(value: str | None, now: float | None = None) -> str:
    then = parse_iso(value)
    if not then:
        return "?"
    secs = max(0, int((now or time.time()) - then))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h"
    return f"{secs // 86400}d"


def clean_path(path: str) -> str:
    """Forward slashes, no trailing slash; on Windows, Git Bash '/d/x' becomes 'd:/x'."""
    p = str(path).replace("\\", "/")
    m = re.match(r"^/([A-Za-z])(/|$)", p) if WINDOWS else None
    if m:
        p = f"{m.group(1)}:/{p[3:]}"
    p = re.sub(r"/+", "/", p)
    if len(p) > 1 and p.endswith("/") and not re.match(r"^[A-Za-z]:/$", p):
        p = p.rstrip("/")
    return p


def path_key(path: str) -> str:
    """Comparison key for a path: clean, and case-folded when the path is Windows-style."""
    p = clean_path(path)
    return p.lower() if WINDOWS or re.match(r"^[A-Za-z]:", p) else p


def is_under(path: str, root: str) -> bool:
    k, r = path_key(path), path_key(root)
    return k == r or k.startswith(r.rstrip("/") + "/")


def first_line(text: str, limit: int = 80) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not line.startswith("<"):
            return line[:limit]
    return ""


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:120]


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    replace_file(tmp, path)


def replace_file(src, dst, tries: int = 40) -> None:
    """os.replace with retries: on Windows a reader can hold the target open for a moment."""
    for attempt in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.05)


def read_json(path: Path):
    for _ in range(5):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, PermissionError, UnicodeDecodeError):
            time.sleep(0.03)
    return None


def read_dir(folder: Path) -> list:
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.glob("*.json")):
        if p.name.startswith("."):
            continue
        obj = read_json(p)
        if isinstance(obj, dict):
            out.append(obj)
    return out


# ---------------------------------------------------------------- config and projects

def load_config(home: Path) -> dict:
    cfg = read_json(home / "config.json")
    if not isinstance(cfg, dict):
        cfg = {}
    cfg.setdefault("projects", [])
    return cfg


def save_config(home: Path, cfg: dict) -> None:
    cfg.setdefault("version", 1)
    write_json(home / "config.json", cfg)


def find_project(cfg: dict, cwd: str) -> dict:
    """The configured project whose root holds cwd (the deepest one), else cwd itself."""
    best = None
    for proj in cfg.get("projects", []):
        root = proj.get("root")
        if root and is_under(cwd, root):
            if best is None or len(path_key(root)) > len(path_key(best["root"])):
                best = proj
    if best:
        return best
    cleaned = clean_path(cwd)
    return {"name": cleaned.rstrip("/").split("/")[-1] or cleaned, "root": cleaned}


def session_label(project: dict, cwd: str) -> str:
    """'main' at the project root, else the first folder below the root (e.g. a worktree)."""
    root_parts = clean_path(project["root"]).rstrip("/").split("/")
    parts = clean_path(cwd).rstrip("/").split("/")
    if len(parts) <= len(root_parts):
        return "main"
    return parts[len(root_parts)]


def resolve_link(ref: str, project: dict | None) -> str | None:
    """A URL for a ref: the ref itself when it is a URL, else the project's first matching link rule."""
    if re.match(r"^https?://", ref):
        return ref
    for rule in (project or {}).get("links", []):
        try:
            m = re.match(rule.get("pattern", ""), ref)
        except re.error:
            continue
        if m:
            def group(g, m=m):
                n = int(g.group(1))
                return (m.group(n) or "") if n <= m.re.groups else ""
            return re.sub(r"\$(\d)", group, rule.get("url", ""))
    return None


# ---------------------------------------------------------------- sessions

def session_path(home: Path, sid: str) -> Path:
    return home / "sessions" / f"{safe_name(sid)}.json"


def load_sessions(home: Path) -> dict:
    return {s["id"]: s for s in read_dir(home / "sessions") if s.get("id")}


def find_session(home: Path, ref: str) -> dict:
    """A session by its id or by a unique start of its id."""
    sessions = load_sessions(home)
    if ref in sessions:
        return sessions[ref]
    hits = [s for sid, s in sessions.items() if sid.startswith(ref)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise LookupError(f"no session with id {ref!r}")
    raise LookupError(f"{len(hits)} sessions start with {ref!r}; give more of the id")


def set_state(session: dict, state: str, now: str) -> None:
    if session.get("state") != state:
        session["state"] = state
        session["since"] = now


def effective_state(session: dict) -> str:
    """'permission' turns into 'working' when the transcript moved on after the prompt (it was answered)."""
    state = session.get("state") or "waiting"
    if state == "permission" and session.get("transcript"):
        try:
            mtime = os.path.getmtime(session["transcript"])
        except OSError:
            return state
        if mtime > parse_iso(session.get("since")) + STALE_PERMISSION_SECONDS:
            return "working"
    return state


def last_assistant_text(transcript: str | None) -> str:
    """The text of the last assistant message in a Claude Code transcript (reads only the tail)."""
    if not transcript:
        return ""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    lines = tail.splitlines()
    if size > TRANSCRIPT_TAIL_BYTES and lines:
        lines = lines[1:]  # the first line is cut
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict) or row.get("type") != "assistant":
            continue
        content = (row.get("message") or {}).get("content")
        if isinstance(content, str) and content.strip():
            return content
        if isinstance(content, list):
            text = "\n".join(x.get("text", "") for x in content if isinstance(x, dict) and x.get("type") == "text")
            if text.strip():
                return text
    return ""


def guess_session(home: Path, cwd: str) -> str | None:
    """The session an agent's CLI call most likely comes from: an open session whose cwd holds ours.

    A session in 'working' wins (the caller is mid-turn), then the deepest cwd, then the newest update.
    """
    best, best_rank = None, None
    for s in load_sessions(home).values():
        if s.get("state") == "closed" or not s.get("cwd") or not is_under(cwd, s["cwd"]):
            continue
        rank = (s.get("state") == "working", len(path_key(s["cwd"])), parse_iso(s.get("updated")))
        if best_rank is None or rank > best_rank:
            best, best_rank = s["id"], rank
    return best


def permission_text(payload: dict) -> str:
    """One line for a permission prompt: the Notification message, or the tool and what it wants."""
    if payload.get("message"):
        return str(payload["message"])[:300]
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    what = tool_input.get("description") or tool_input.get("command") or ""
    if isinstance(what, list):
        what = " ".join(str(x) for x in what)
    name = payload.get("tool_name") or "a tool"
    return (f"{name}: {what}" if what else str(name))[:300]


def handle_hook(payload: dict, home: Path, env=None, tool: str = "claude-code") -> dict | None:
    """Apply one hook event (Claude Code or Codex) to its session file. Returns the session written."""
    env = os.environ if env is None else env
    event = payload.get("hook_event_name") or ""
    sid = payload.get("session_id")
    if not sid or not isinstance(sid, str):
        return None
    now = utc_now()
    cwd = payload.get("cwd") or os.getcwd()
    session = read_json(session_path(home, sid))
    if not isinstance(session, dict):
        proj = find_project(load_config(home), cwd)
        session = {
            "id": sid,
            "tool": tool,
            "project": proj["name"],
            "root": clean_path(proj["root"]),
            "cwd": clean_path(cwd),
            "label": session_label(proj, cwd),
            "title": "",
            "state": "waiting",
            "since": now,
            "started": now,
        }
    session["updated"] = now
    if payload.get("transcript_path"):
        session["transcript"] = payload["transcript_path"]

    if event == "SessionStart":
        if payload.get("source") != "compact":
            set_state(session, "waiting", now)
        env_file = env.get("CLAUDE_ENV_FILE")
        if env_file:  # later shell commands of this session see WAITING_ON_YOU_SESSION
            try:
                with open(env_file, "a", encoding="utf-8") as f:
                    f.write(f"export WAITING_ON_YOU_SESSION='{safe_name(sid)}'\n")
            except OSError:
                pass
    elif event == "UserPromptSubmit":
        prompt = payload.get("prompt") or ""
        session["last_prompt"] = prompt[:MAX_PROMPT]
        if not session.get("title"):
            session["title"] = first_line(prompt)
        session.pop("permission", None)
        set_state(session, "working", now)
    elif event == "Stop":
        message = payload.get("last_assistant_message") or last_assistant_text(session.get("transcript"))
        if message:
            session["last_message"] = message[:MAX_MESSAGE]
        session.pop("permission", None)
        set_state(session, "waiting", now)
    elif event == "Notification":
        kind = payload.get("notification_type") or ""
        message = payload.get("message") or ""
        if kind in ("permission_prompt", "elicitation_dialog") or (not kind and "permission" in message.lower()):
            session["permission"] = permission_text(payload)
            set_state(session, "permission", now)
    elif event == "PermissionRequest":
        session["permission"] = permission_text(payload)
        set_state(session, "permission", now)
    elif event == "Interrupt":
        session.pop("permission", None)
        set_state(session, "waiting", now)
    elif event == "SessionEnd":
        session["end_reason"] = payload.get("reason") or ""
        set_state(session, "closed", now)
    else:
        return None
    write_json(session_path(home, sid), session)
    return session


# ---------------------------------------------------------------- items

def item_path(home: Path, status: str, item_id: str) -> Path:
    return home / "items" / status / f"{safe_name(item_id)}.json"


def load_items(home: Path, status: str = "open") -> list:
    return read_dir(home / "items" / status)


def find_item(home: Path, ref: str, status: str = "open", project: str | None = None) -> dict | None:
    """An item by id, else by key (in the project, when one is given). The newest wins."""
    items = load_items(home, status)
    for it in items:
        if it.get("id") == ref:
            return it
    matches = [it for it in items if it.get("key") == ref and (project is None or it.get("project") == project)]
    matches.sort(key=lambda it: parse_iso(it.get("updated")), reverse=True)
    return matches[0] if matches else None


def add_item(home: Path, *, kind: str, title: str, detail: str = "", refs=(), key: str | None = None,
             session: str | None = None, project: str | None = None, by: str | None = None,
             cwd: str | None = None) -> tuple[dict, bool]:
    """Add a need, or update the open need with the same key. Returns (item, created)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    title = " ".join((title or "").split())[:MAX_TITLE]
    if not title:
        raise ValueError("title is empty")
    cwd = cwd or os.getcwd()
    if session is None:
        session = os.environ.get("WAITING_ON_YOU_SESSION") or guess_session(home, cwd)
    if project is None:
        s = read_json(session_path(home, session)) if session else None
        project = (s or {}).get("project") or find_project(load_config(home), cwd)["name"]
    now = utc_now()
    existing = find_item(home, key, "open", project) if key else None
    if existing:
        existing.update({"kind": kind, "title": title, "updated": now})
        if detail:
            existing["detail"] = detail
        if refs:
            existing["refs"] = list(refs)
        if session:
            existing["session"] = session
        existing.setdefault("history", []).append({"at": now, "what": f"updated by {by or 'agent'}"})
        write_json(item_path(home, "open", existing["id"]), existing)
        return existing, False
    item = {
        "id": time.strftime("%Y%m%d", time.gmtime()) + "-" + secrets.token_hex(3),
        "key": key or "",
        "project": project,
        "session": session or "",
        "kind": kind,
        "title": title,
        "detail": detail or "",
        "refs": list(refs),
        "created": now,
        "updated": now,
        "by": by or "agent",
        "status": "open",
        "note": "",
        "history": [{"at": now, "what": f"added by {by or 'agent'}"}],
    }
    write_json(item_path(home, "open", item["id"]), item)
    return item, True


def resolve_item(home: Path, ref: str, status: str = "done", note: str = "", by: str | None = None,
                 project: str | None = None) -> dict:
    """Move an open need to resolved/ with a status ('done' or 'dismissed') and a note."""
    item = find_item(home, ref, "open", project)
    if not item:
        raise LookupError(f"no open item with id or key {ref!r}")
    now = utc_now()
    item.update({"status": status, "note": note or "", "resolved": now, "updated": now, "resolved_by": by or "agent"})
    item.setdefault("history", []).append({"at": now, "what": f"{status} by {by or 'agent'}" + (f": {note}" if note else "")})
    src = item_path(home, "open", item["id"])
    write_json(src, item)
    dst = item_path(home, "resolved", item["id"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    replace_file(src, dst)
    return item


def reopen_item(home: Path, ref: str, by: str | None = None) -> dict:
    item = find_item(home, ref, "resolved")
    if not item:
        raise LookupError(f"no resolved item with id or key {ref!r}")
    now = utc_now()
    item.update({"status": "open", "updated": now})
    item.pop("resolved", None)
    item.setdefault("history", []).append({"at": now, "what": f"reopened by {by or 'agent'}"})
    src = item_path(home, "resolved", item["id"])
    write_json(src, item)
    dst = item_path(home, "open", item["id"])
    replace_file(src, dst)
    return item


# ---------------------------------------------------------------- the view model

def build_view(home: Path, show_all: bool = False, project_filter: str | None = None,
               idle_hours: float = IDLE_HOURS) -> dict:
    """Projects -> sessions -> open items, with the counts. Same rules as the VS Code extension.

    A session shows when it has open items, waits on a permission prompt, or ended a turn in the
    last idle_hours. Only open items and permission prompts count as waiting on you.
    """
    cfg = load_config(home)
    sessions = load_sessions(home)
    items = load_items(home, "open")
    now = time.time()
    by_session: dict = {}
    for it in items:
        sid = it.get("session") or ""
        by_session.setdefault(sid if sid in sessions else "", []).append(it)
    projects: dict = {}

    def project_entry(name: str, root: str = "") -> dict:
        if name not in projects:
            conf = next((p for p in cfg["projects"] if p.get("name") == name), None)
            projects[name] = {"name": name, "root": (conf or {}).get("root") or root, "sessions": [], "count": 0}
        return projects[name]

    for sid, s in sessions.items():
        state = effective_state(s)
        its = by_session.get(sid, [])
        recent = now - parse_iso(s.get("updated")) < idle_hours * 3600
        visible = show_all or its or state == "permission" or (state == "waiting" and recent)
        if not visible:
            continue
        entry = project_entry(s.get("project") or "?", s.get("root") or "")
        entry["sessions"].append({"session": s, "state": state, "items": sorted(its, key=lambda i: i.get("created", ""))})
        entry["count"] += len(its) + (1 if state == "permission" else 0)
    for it in by_session.get("", []):
        entry = project_entry(it.get("project") or "?")
        orphan = next((x for x in entry["sessions"] if x["session"].get("id") == ""), None)
        if orphan is None:
            orphan = {"session": {"id": "", "label": "no session", "title": "", "project": entry["name"]},
                      "state": "none", "items": []}
            entry["sessions"].append(orphan)
        orphan["items"].append(it)
        entry["count"] += 1
    order = {"permission": 0, "waiting": 1, "working": 2, "none": 3, "closed": 4}
    for entry in projects.values():
        entry["sessions"].sort(key=lambda x: (order.get(x["state"], 5), -len(x["items"]),
                                              -parse_iso(x["session"].get("updated"))))
    plist = sorted(projects.values(), key=lambda p: (-p["count"], p["name"].lower()))
    if project_filter:
        plist = [p for p in plist if p["name"].lower() == project_filter.lower()]
    total = sum(p["count"] for p in plist)
    return {"count": total, "projects": plist, "generated": utc_now(), "now": now}


def summarize(view: dict) -> dict:
    """The shape of a view without times: used to check that the extension keeps the same rules."""
    return {"count": view["count"], "projects": [
        {"name": p["name"], "count": p["count"], "sessions": [
            {"id": e["session"].get("id", ""), "state": e["state"], "items": [i.get("id") for i in e["items"]]}
            for e in p["sessions"]]}
        for p in view["projects"]]}


def session_heading(entry: dict, now: float) -> str:
    s = entry["session"]
    name = s.get("label") or "?"
    if s.get("title"):
        name += f": {s['title']}"
    state = entry["state"]
    if state == "none":
        return name
    text = {"permission": "PERMISSION", "waiting": "idle", "working": "working", "closed": "closed"}.get(state, state)
    extra = f" {s.get('permission', '')}" if state == "permission" else ""
    return f"{name}  [{text} {age_text(s.get('since'), now)}]{extra}"


def render_text(view: dict) -> str:
    lines = [f"{NAME}: {view['count']} waiting"]
    if not view["projects"]:
        lines.append("  nothing")
    for p in view["projects"]:
        lines.append("")
        lines.append(f"{p['name']}  ({p['root']})  {p['count']}")
        for entry in p["sessions"]:
            sid = entry["session"].get("id", "")
            tool = entry["session"].get("tool", "")
            lines.append(f"  {session_heading(entry, view['now'])}" + (f"  {tool} {sid[:8]}" if sid else ""))
            for it in entry["items"]:
                refs = f"  ({', '.join(it.get('refs') or [])})" if it.get("refs") else ""
                lines.append(f"    [{it.get('kind')}] {it.get('title')}{refs}  <{it.get('key') or it.get('id')}, "
                             f"{age_text(it.get('created'), view['now'])}>")
    return "\n".join(lines)


def render_markdown(view: dict, cfg: dict) -> str:
    projects_conf = {p.get("name"): p for p in cfg.get("projects", [])}
    out = [f"# {NAME}: {view['count']} waiting", "", f"Made {view['generated']} by `waiting-on-you md`.", ""]
    for p in view["projects"]:
        out += [f"## {p['name']} ({p['count']})", ""]
        conf = projects_conf.get(p["name"])
        for entry in p["sessions"]:
            s = entry["session"]
            sid = s.get("id", "")
            uri = OPEN_SESSION_URI.get(s.get("tool") or "claude-code")
            link = f" [open]({uri.format(id=sid)})" if sid and uri else ""
            out += [f"### {session_heading(entry, view['now'])}{link}", ""]
            for it in entry["items"]:
                refs = []
                for r in it.get("refs") or []:
                    url = resolve_link(r, conf)
                    refs.append(f"[{r}]({url})" if url else r)
                ref_text = f" ({', '.join(refs)})" if refs else ""
                out.append(f"- [ ] **{it.get('kind')}** {it.get('title')}{ref_text} `{it.get('key') or it.get('id')}`")
            out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------- hook setup (Claude Code, Codex)

def agent_settings_path(tool: str) -> Path:
    if tool == "claude-code":
        base = os.environ.get("CLAUDE_CONFIG_DIR")
        return (Path(base).expanduser() if base else Path.home() / ".claude") / "settings.json"
    base = os.environ.get("CODEX_HOME")
    return (Path(base).expanduser() if base else Path.home() / ".codex") / "hooks.json"


def install_copy(home: Path) -> Path:
    """Copy this file to <store>/bin, where the hooks run it. The copy stays if the package is removed,
    so a hook never points at a missing file (Python exits 2 then, and 2 means 'block' to a hook)."""
    dst = home / "bin" / "waiting_on_you.py"
    src = Path(__file__).resolve()
    data = src.read_bytes()
    if src != dst.resolve() and (not dst.exists() or dst.read_bytes() != data):
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(".tmp-waiting_on_you.py")
        tmp.write_bytes(data)
        replace_file(tmp, dst)
    return dst


def python_ok(exe: str) -> bool:
    try:
        run = subprocess.run([exe, "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"],
                             capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def default_python() -> str:
    """The Python the hooks use: the one on PATH (it survives updates), else the running one."""
    for name in (("python", "python3") if WINDOWS else ("python3", "python")):
        found = shutil.which(name)
        if found and python_ok(found):
            return found
    return sys.executable


def hook_command(python: str, script: Path, tool: str, shell: str = "bash") -> str:
    """The command a hook runs. 'bash' adds '|| true': a hook must never block a session."""
    cmd = f'"{clean_path(python)}" -I "{clean_path(str(script))}" hook'
    if tool != "claude-code":
        cmd += f" --tool {tool}"
    return cmd if shell == "windows" else cmd + " || true"


def is_our_hook(command: str) -> bool:
    return "waiting_on_you" in (command or "") and " hook" in command


def merge_hooks(settings: dict, tool: str, python: str, script: Path, remove: bool = False) -> int:
    """Add (or with remove=True take out) our hook in each event of a Claude Code settings.json or a
    Codex hooks.json. Other hooks are kept. Returns the number of events changed."""
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("'hooks' in the settings file is not an object")
    changed = 0
    for event in HOOK_EVENTS[tool]:
        entry = {"type": "command", "command": hook_command(python, script, tool),
                 "timeout": 3 if event in SHORT_TIMEOUT_EVENTS else 5}
        if tool == "codex" and WINDOWS:
            entry["commandWindows"] = hook_command(python, script, tool, shell="windows")
        groups = hooks.get(event)
        groups = groups if isinstance(groups, list) else []
        new_groups, placed = [], False
        for group in groups:
            inner = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(inner, list):
                new_groups.append(group)
                continue
            kept = []
            for h in inner:
                if isinstance(h, dict) and is_our_hook(h.get("command", "")):
                    if not remove and not placed:
                        kept.append(entry)
                        placed = True
                    continue
                kept.append(h)
            if kept:
                new_groups.append(dict(group, hooks=kept))
        if not remove and not placed:
            new_groups.append({"hooks": [entry]})
        if new_groups != groups:
            changed += 1
        if new_groups:
            hooks[event] = new_groups
        else:
            hooks.pop(event, None)
    if not hooks:
        settings.pop("hooks")
    return changed


def connected_events(settings: dict, tool: str) -> list:
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    found = []
    for event in HOOK_EVENTS[tool]:
        for group in hooks.get(event) or []:
            if isinstance(group, dict) and any(isinstance(h, dict) and is_our_hook(h.get("command", ""))
                                               for h in group.get("hooks") or []):
                found.append(event)
                break
    return found


def setup_tool(home: Path, tool: str, settings_file: Path | None = None, python: str | None = None,
               remove: bool = False, dry_run: bool = False) -> str:
    path = settings_file or agent_settings_path(tool)
    settings = {}
    if path.exists():
        settings = json.loads(path.read_text(encoding="utf-8") or "{}")
        if not isinstance(settings, dict):
            raise ValueError(f"{path} does not hold a JSON object")
    script = home / "bin" / "waiting_on_you.py"
    python = python or default_python()
    before = json.dumps(settings, sort_keys=True)
    changed = merge_hooks(settings, tool, python, script, remove=remove)
    if json.dumps(settings, sort_keys=True) == before:
        return f"{tool}: nothing to change in {path}"
    if dry_run:
        return f"{tool}: would change {changed} events in {path}:\n" + json.dumps(settings.get("hooks", {}), indent=1)
    if not remove:
        install_copy(home)
    if path.exists():
        backup = path.with_name(f"{path.name}.bak-waiting-on-you-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}")
        shutil.copy2(path, backup)
        note = f" (copy of the old file: {backup.name})"
    else:
        note = ""
    write_json(path, settings)
    verb = "removed from" if remove else "connected in"
    tail = ""
    if not remove:
        tail = ("\nNew sessions show up; running sessions pick it up when they reload their settings."
                if tool == "claude-code" else
                "\nCodex asks you to review and trust new hooks once before they run.")
    return f"{tool}: {changed} events {verb} {path}{note}{tail}"


# ---------------------------------------------------------------- CLI

def cmd_hook(args, home: Path) -> int:
    try:
        raw = args.payload if args.payload else sys.stdin.buffer.read().decode("utf-8", errors="replace")
        payload = json.loads(raw) if raw.strip() else {}
        if isinstance(payload, dict):
            handle_hook(payload, home, tool=args.tool)
    except Exception as exc:  # a hook must never fail or block a session
        try:
            home.mkdir(parents=True, exist_ok=True)
            with open(home / "hook-errors.log", "a", encoding="utf-8") as f:
                f.write(f"{utc_now()} {type(exc).__name__}: {exc}\n")
        except Exception:
            pass
    return 0


def read_detail(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8")
    return value


def cmd_add(args, home: Path) -> int:
    item, created = add_item(home, kind=args.kind, title=args.title, detail=read_detail(args.detail),
                             refs=args.ref or [], key=args.key, session=args.session, project=args.project,
                             by=args.by)
    print(f"{'added' if created else 'updated'} {item['id']}" + (f" (key {item['key']})" if item.get("key") else "")
          + f" in {item['project']}" + (f", session {item['session'][:8]}" if item.get("session") else ", no session"))
    return 0


def cmd_resolve(args, home: Path, status: str) -> int:
    for ref in args.ref:
        item = resolve_item(home, ref, status=status, note=args.note or "", by=args.by, project=args.project)
        print(f"{status} {item['id']}: {item['title']}")
    return 0


def cmd_reopen(args, home: Path) -> int:
    item = reopen_item(home, args.ref, by=args.by)
    print(f"reopened {item['id']}: {item['title']}")
    return 0


def cmd_list(args, home: Path) -> int:
    view = build_view(home, show_all=args.all, project_filter=args.project)
    if args.json:
        view = dict(view)
        view.pop("now", None)
        print(json.dumps(view, ensure_ascii=False, indent=1))
    else:
        print(render_text(view))
    return 0


def cmd_count(args, home: Path) -> int:
    print(build_view(home)["count"])
    return 0


def store_signature(home: Path) -> tuple:
    sig = []
    for sub in ("config.json", "sessions", "items/open"):
        p = home / sub
        files = [p] if p.is_file() else (sorted(p.glob("*.json")) if p.is_dir() else [])
        for f in files:
            try:
                sig.append((str(f), f.stat().st_mtime_ns))
            except OSError:
                pass
    return tuple(sig)


def waiting_keys(view: dict) -> set:
    keys = set()
    for p in view["projects"]:
        for e in p["sessions"]:
            if e["state"] == "permission":
                keys.add(f"perm:{e['session'].get('id')}:{e['session'].get('since')}")
            keys.update(f"item:{it.get('id')}" for it in e["items"])
    return keys


def cmd_watch(args, home: Path) -> int:
    """Redraw the list when the store changes (and every 30 s for the ages). Ctrl+C ends it."""
    tty = sys.stdout.isatty()
    if WINDOWS and tty:
        os.system("")  # turns on ANSI escape codes in the Windows console
    last_sig, last_draw, known = None, 0.0, None
    try:
        while True:
            sig = store_signature(home)
            if sig != last_sig or time.time() - last_draw >= 30:
                view = build_view(home, show_all=args.all, project_filter=args.project)
                keys = waiting_keys(view)
                fresh = known is not None and bool(keys - known)
                known = keys
                text = render_text(view)
                stamp = time.strftime("%H:%M:%S")
                if tty:
                    sys.stdout.write("\x1b[H\x1b[2J" + text + f"\n\n(updated {stamp}; Ctrl+C to stop)\n")
                else:
                    sys.stdout.write(f"--- {stamp}\n{text}\n")
                if fresh and args.bell:
                    sys.stdout.write("\a")
                sys.stdout.flush()
                last_sig, last_draw = sig, time.time()
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


def cmd_open(args, home: Path) -> int:
    s = find_session(home, args.session)
    sid, cwd, tool = s["id"], s.get("cwd") or "", s.get("tool") or "claude-code"
    template = RESUME_COMMAND.get(tool)
    if not template:
        print(f"{tool} session {sid} in {cwd}")
        return 0
    cmd = [part.format(id=sid) for part in template]
    exe = shutil.which(cmd[0])
    if args.print or not exe:
        print(f'cd "{cwd}" && {" ".join(cmd)}')
        return 0
    return subprocess.call([exe] + cmd[1:], cwd=cwd if cwd and os.path.isdir(cwd) else None)


def cmd_md(args, home: Path) -> int:
    view = build_view(home, show_all=args.all)
    text = render_markdown(view, load_config(home))
    out = Path(args.out) if args.out else home / "INBOX.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".tmp-{out.name}")
    tmp.write_text(text, encoding="utf-8")
    replace_file(tmp, out)
    print(f"wrote {out} ({view['count']} waiting)")
    return 0


def cmd_label(args, home: Path) -> int:
    ref = args.session or os.environ.get("WAITING_ON_YOU_SESSION") or guess_session(home, os.getcwd())
    if not ref:
        raise LookupError("no session found; pass --session")
    s = find_session(home, ref)
    s["title"] = " ".join(args.text.split())[:MAX_TITLE]
    s["updated"] = utc_now()
    write_json(session_path(home, s["id"]), s)
    print(f"session {s['id'][:8]}: {s['title']}")
    return 0


def cmd_project(args, home: Path) -> int:
    cfg = load_config(home)
    if args.action == "list":
        for p in cfg["projects"]:
            print(f"{p['name']}: {p['root']}  docs={len(p.get('docs', {}))} links={len(p.get('links', []))}")
        return 0
    if not args.name or not args.root:
        raise ValueError("project add needs NAME and ROOT")
    proj = next((p for p in cfg["projects"] if p.get("name") == args.name), None)
    if proj is None:
        proj = {"name": args.name}
        cfg["projects"].append(proj)
    proj["root"] = clean_path(args.root)
    for spec in args.doc or []:
        label, _, glob = spec.partition("=")
        proj.setdefault("docs", {})[label.strip()] = glob.strip()
    for spec in args.link or []:
        pattern, _, url = spec.partition("=>")
        proj.setdefault("links", []).append({"pattern": pattern.strip(), "url": url.strip()})
    save_config(home, cfg)
    print(f"project {proj['name']}: {proj['root']}")
    return 0


def cmd_setup(args, home: Path) -> int:
    print(setup_tool(home, args.tool, settings_file=Path(args.settings).expanduser() if args.settings else None,
                     python=args.python, remove=args.remove, dry_run=args.dry_run))
    return 0


def cmd_doctor(args, home: Path) -> int:
    sessions = load_sessions(home)
    print(f"{NAME} {__version__}, Python {sys.version.split()[0]} at {sys.executable}")
    print(f"store: {home} ({'exists' if home.is_dir() else 'not made yet'}); "
          f"{len(sessions)} sessions, {len(load_items(home))} open needs")
    script = home / "bin" / "waiting_on_you.py"
    print(f"hook script: {script} ({'present' if script.exists() else 'missing: run setup'})")
    for tool in TOOLS:
        path = agent_settings_path(tool)
        settings = {}
        if path.exists():
            try:
                settings = json.loads(path.read_text(encoding="utf-8") or "{}")
            except (ValueError, OSError) as exc:
                print(f"{tool}: cannot read {path}: {exc}")
                continue
        found = connected_events(settings if isinstance(settings, dict) else {}, tool)
        state = "connected" if len(found) == len(HOOK_EVENTS[tool]) else (
            f"partly connected ({', '.join(found)})" if found else "not connected")
        print(f"{tool}: {state} in {path}")
    errors = home / "hook-errors.log"
    if errors.exists():
        tail = errors.read_text(encoding="utf-8", errors="replace").splitlines()[-3:]
        print("last hook errors:\n  " + "\n  ".join(tail))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="waiting-on-you", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("hook", help="hook entry point for Claude Code and Codex (hook JSON on stdin; always exits 0)")
    h.add_argument("--tool", default="claude-code", choices=TOOLS)
    h.add_argument("payload", nargs="?", help="hook JSON as an argument instead of stdin")

    a = sub.add_parser("add", help="add a need for the user (or update the open one with the same --key)")
    a.add_argument("--kind", required=True, choices=KINDS,
                   help="; ".join(f"{k}: {v}" for k, v in KIND_HELP.items()))
    a.add_argument("--title", required=True, help="one line: what the user must do")
    a.add_argument("--detail", help="Markdown text, or @FILE")
    a.add_argument("--ref", action="append", help="an issue (#123), a pull request, a URL or file:line; repeatable")
    a.add_argument("--key", help="stable key, so a later add updates this need instead of adding a copy")
    a.add_argument("--session", help="session id (default: $WAITING_ON_YOU_SESSION, else a guess from the folder)")
    a.add_argument("--project", help="project name (default: the session's, else from the folder)")
    a.add_argument("--by", help="who adds it (default: agent)")

    for name, helptext in (("done", "mark needs done (moved to resolved/)"),
                           ("dismiss", "mark needs dismissed: no longer needed (moved to resolved/)")):
        d = sub.add_parser(name, help=helptext)
        d.add_argument("ref", nargs="+", help="item id or key")
        d.add_argument("--note", help="how it was resolved, e.g. 'yes, go on'")
        d.add_argument("--project", help="limit key lookup to this project")
        d.add_argument("--by", help="who resolves it (default: agent)")

    r = sub.add_parser("reopen", help="move a resolved need back to open")
    r.add_argument("ref", help="item id or key")
    r.add_argument("--by")

    li = sub.add_parser("list", help="the tree: projects, sessions, needs")
    li.add_argument("--all", action="store_true", help="also closed and old sessions")
    li.add_argument("--project")
    li.add_argument("--json", action="store_true")

    w = sub.add_parser("watch", help="the tree, redrawn when something changes (for a terminal pane)")
    w.add_argument("--all", action="store_true")
    w.add_argument("--project")
    w.add_argument("--interval", type=float, default=1.0, help="seconds between checks (default 1)")
    w.add_argument("--bell", action="store_true", help="ring the terminal bell when a new need appears")

    sub.add_parser("count", help="print the number waiting on you (open needs + permission prompts)")

    o = sub.add_parser("open", help="resume a session in its folder (claude --resume / codex resume)")
    o.add_argument("session", help="session id or a unique start of it")
    o.add_argument("--print", action="store_true", help="only print the command")

    md = sub.add_parser("md", help="write the tree as Markdown (default: <store>/INBOX.md)")
    md.add_argument("--out")
    md.add_argument("--all", action="store_true")

    lb = sub.add_parser("label", help="name the current session")
    lb.add_argument("text")
    lb.add_argument("--session")

    pr = sub.add_parser("project", help="add or list projects (roots group sessions; docs and links feed the views)")
    pr.add_argument("action", choices=("add", "list"))
    pr.add_argument("name", nargs="?")
    pr.add_argument("root", nargs="?")
    pr.add_argument("--doc", action="append", help="LABEL=GLOB under the root, e.g. 'Plans=docs/plans/*.md'")
    pr.add_argument("--link", action="append", help="REGEX=>URL with $1.., e.g. '^#(\\d+)$=>https://x/issues/$1'")

    st = sub.add_parser("setup", help="connect an agent tool: add the hooks to its settings (a copy of the old file is kept)")
    st.add_argument("tool", choices=TOOLS)
    st.add_argument("--remove", action="store_true", help="take the hooks out again")
    st.add_argument("--dry-run", action="store_true", help="show the change, write nothing")
    st.add_argument("--settings", help="settings file (default: ~/.claude/settings.json or ~/.codex/hooks.json)")
    st.add_argument("--python", help="Python the hooks run (default: python3 or python on PATH)")

    sub.add_parser("doctor", help="check the store, the hook script and each tool's hooks")
    return ap


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    home = store_home()
    if args.cmd == "hook":
        return cmd_hook(args, home)
    commands = {
        "add": cmd_add, "reopen": cmd_reopen, "list": cmd_list, "watch": cmd_watch, "count": cmd_count,
        "open": cmd_open, "md": cmd_md, "label": cmd_label, "project": cmd_project, "setup": cmd_setup,
        "doctor": cmd_doctor,
    }
    try:
        if args.cmd in ("done", "dismiss"):
            return cmd_resolve(args, home, "done" if args.cmd == "done" else "dismissed")
        return commands[args.cmd](args, home)
    except (LookupError, ValueError, OSError) as exc:
        print(f"waiting-on-you: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
