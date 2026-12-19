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
    session-folders/<id>.json the folder a whole session is in (written by `move-session`, never by hooks)
    signals/<session>/<id>.json what the user did with a need, for its session's agent (the hooks tell it)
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
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

__version__ = "0.4.0"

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
PRIORITIES = ("urgent", "high", "normal", "low")
PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}
FIELD_TYPES = ("text", "date", "number", "choice")
INBOX = "inbox"
# Built-in folders. "until": a date field; the need comes back (and counts again) on that date.
# "resolves": the need is resolved (items/resolved/) with that status.
BUILTIN_FOLDERS = (
    {"id": "delayed", "name": "Delayed", "color": "yellow", "icon": "watch", "builtin": True, "counts": False,
     "until": "delayed_to", "description": "Not now. It comes back on its date.",
     "fields": [{"key": "delayed_to", "label": "Delayed to", "type": "date", "required": True},
                {"key": "reason", "label": "Reason", "type": "text"}]},
    {"id": "done", "name": "Done", "color": "green", "icon": "check", "builtin": True, "counts": False,
     "resolves": "done", "description": "Finished.",
     "fields": [{"key": "note", "label": "Note", "type": "text"}]},
    {"id": "archived", "name": "Archived", "color": "gray", "icon": "archive", "builtin": True, "counts": False,
     "resolves": "archived", "description": "Kept, out of sight.",
     "fields": [{"key": "reason", "label": "Reason", "type": "text"}]},
)
RESOLVED_FOLDER = {"done": "done", "archived": "archived", "dismissed": "archived"}
RESOLVING = frozenset(f["id"] for f in BUILTIN_FOLDERS if f.get("resolves"))
NUMBER_RE = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
MAX_RELATIVE_DAYS = 36500
MAX_MESSAGE = 4000
MAX_PROMPT = 1000
MAX_TITLE = 200
MAX_OPTION = 120
MAX_OPTIONS = 12
# The agent tools add the stdout of these hook events to the agent's context: the hook tells the agent there.
TELL_EVENTS = ("SessionStart", "UserPromptSubmit")
MAX_TOLD = 15  # signals in one hook message; the rest wait for the next one
MAX_TOLD_CHARS = 4000  # under Claude Code's 10,000 characters and Codex's ~2,500 tokens for hook output
MAX_TOLD_LINE = 1000  # one need's line in that message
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

def load_config(home: Path, strict: bool = False) -> dict:
    """config.json, or an empty one when it is missing. strict=True (every writer) refuses a file that
    exists but cannot be read, so a hand edit with a JSON error is never overwritten."""
    path = home / "config.json"
    cfg = read_json(path)
    if not isinstance(cfg, dict):
        if strict and path.exists():
            raise ValueError(f"{path} is not valid JSON; fix it first (nothing was changed)")
        cfg = {}
    projects = cfg.get("projects")
    if projects is None:
        cfg["projects"] = []
    elif not isinstance(projects, list):
        if strict:
            raise ValueError(f'{path}: "projects" is not a list; fix it first (nothing was changed)')
        cfg["projects"] = []
    return cfg


def project_confs(cfg: dict) -> list:
    """The usable project entries of config.json: objects (anything else, from a hand edit, is skipped)."""
    return [p for p in cfg.get("projects") or [] if isinstance(p, dict)]


def save_config(home: Path, cfg: dict) -> None:
    cfg.setdefault("version", 1)
    write_json(home / "config.json", cfg)


def find_project(cfg: dict, cwd: str) -> dict:
    """The configured project whose root holds cwd (the deepest one), else cwd itself."""
    best = None
    for proj in project_confs(cfg):
        root = proj.get("root")
        if root and isinstance(root, str) and is_under(cwd, root):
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
    if not (ref or "").strip():
        raise LookupError("no session id given")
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


def relocate_session(home: Path, session: dict, cwd: str, now: str) -> bool:
    """A session started again (resumed) in another folder takes the project, root and label of that folder.

    Only SessionStart does this: later events carry the folder the agent has moved to with `cd` inside a turn,
    which is not where the session runs. Its needs keep their own project."""
    if path_key(cwd) == path_key(session.get("cwd") or ""):
        return False
    proj = find_project(load_config(home), cwd)
    before = f"{session.get('project', '?')} ({session.get('cwd', '?')})"
    session.update({"project": proj["name"], "root": clean_path(proj["root"]), "cwd": clean_path(cwd),
                    "label": session_label(proj, cwd)})
    history = session.get("history") if isinstance(session.get("history"), list) else []
    history.append({"at": now, "what": f"resumed in {clean_path(cwd)}, project {proj['name']} (was {before})"})
    session["history"] = history[-20:]
    return True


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
    known = isinstance(session, dict)
    if not known:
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
            if known and payload.get("cwd"):
                try:
                    relocate_session(home, session, cwd, now)
                except Exception as exc:  # the rest of the event (state, env file, write) must still happen
                    log_hook_error(home, exc)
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
             cwd: str | None = None, folder: str | None = None, values: dict | None = None,
             depends_on=(), related_to=(), due: str | None = None, priority: str | None = None,
             options=None, default: str | None = None) -> tuple[dict, bool]:
    """Add a need, or update the open need with the same key. Returns (item, created).

    options: the answers the user can choose from (given: they replace the need's options). default: the
    option that applies when the user marks the need done without choosing (added to the options if missing)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    if priority and priority not in PRIORITIES:
        raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
    due = parse_date(due) if due else None
    options = clean_options(options) if options else None
    default = clean_option(default) if default else ""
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
    if key and existing is None and session:
        # the session may have moved to another project (resumed elsewhere) while its need kept the old one
        same = [it for it in load_items(home, "open") if it.get("key") == key and it.get("session") == session]
        existing = max(same, key=lambda it: parse_iso(it.get("updated"))) if same else None
    if folder and folder.strip().lower() != INBOX:
        target = find_folder(load_folders(load_config(home)), folder)
        if target is None:
            raise LookupError(f"no folder {folder!r} (see: waiting-on-you folder list)")
        apply_fields(target, ((existing or {}).get("fields") or {}).get(target["id"]), values)
    if existing:
        existing.update({"kind": kind, "title": title, "updated": now})
        if detail:
            existing["detail"] = detail
        if refs:
            existing["refs"] = list(refs)
        if session:
            existing["session"] = session
        if due:
            existing["due"] = due
        if priority:
            existing["priority"] = priority
        for name, extra in (("depends_on", depends_on), ("related_to", related_to)):
            existing[name] = list(dict.fromkeys(list(existing.get(name) or []) + list(extra)))
        if options is not None or default:  # an old default stays only while it is still an option
            kept = item_default(existing)
            opts = options if options is not None else item_options(existing)
            existing["options"], existing["default"] = with_default(opts, default or (kept if kept in opts else ""))
        existing.setdefault("history", []).append({"at": now, "what": f"updated by {by or 'agent'}"})
        write_json(item_path(home, "open", existing["id"]), existing)
        if folder:
            existing = move_item(home, existing["id"], folder, values, by=by, own=True)
        return existing, False
    options, default = with_default(options or [], default)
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
        "folder": "",
        "fields": {},
        "depends_on": list(dict.fromkeys(depends_on)),
        "related_to": list(dict.fromkeys(related_to)),
        "due": due or "",
        "priority": priority or "normal",
        "options": options,
        "default": default,
        "history": [{"at": now, "what": f"added by {by or 'agent'}"}],
    }
    write_json(item_path(home, "open", item["id"]), item)
    if folder:  # the agent put it there itself: its signal is written as told
        item = move_item(home, item["id"], folder, values, by=by, own=True)
    return item, True


def resolve_item(home: Path, ref: str, status: str = "done", note: str = "", by: str | None = None,
                 project: str | None = None, option: str | None = None) -> dict:
    """Move an open need to resolved/ with a status ('done' or 'dismissed') and a note. Done records the
    option chosen (option), else the need's default; its session's agent is told (signals/)."""
    item = find_item(home, ref, "open", project)
    if not item:
        raise LookupError(f"no open item with id or key {ref!r}")
    check_option(item, option, status == "done")
    folders_by_id = {f["id"]: f for f in load_folders(load_config(home))}
    before = item_place(item, folders_by_id)
    now = utc_now()
    item.update({"status": status, "note": note or "", "resolved": now, "updated": now, "resolved_by": by or "agent",
                 "folder": RESOLVED_FOLDER.get(status, "archived")})
    words = set_choice(item, folders_by_id, option, by, now)
    item.setdefault("history", []).append({"at": now, "what": f"{status} by {by or 'agent'}" + (f" ({words})" if words else "")
                                           + (f": {note}" if note else "")})
    src = item_path(home, "open", item["id"])
    write_json(src, item)
    dst = item_path(home, "resolved", item["id"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    replace_file(src, dst)
    signal_agent(home, item, before, folders_by_id, by, now, note=note or "")
    return item


def reopen_item(home: Path, ref: str, by: str | None = None) -> dict:
    item = find_item(home, ref, "resolved")
    if not item:
        raise LookupError(f"no resolved item with id or key {ref!r}")
    folders_by_id = {f["id"]: f for f in load_folders(load_config(home))}
    before = item_place(item, folders_by_id)
    now = utc_now()
    item.update({"status": "open", "updated": now, "folder": ""})
    item.pop("resolved", None)
    set_choice(item, folders_by_id, None, by, now)
    item.setdefault("history", []).append({"at": now, "what": f"reopened by {by or 'agent'}"})
    src = item_path(home, "resolved", item["id"])
    write_json(src, item)
    dst = item_path(home, "open", item["id"])
    replace_file(src, dst)
    signal_agent(home, item, before, folders_by_id, by, now)
    return item


# ---------------------------------------------------------------- folders, fields, links

def today_iso() -> str:
    return date.today().isoformat()


def parse_date(value, today: str | None = None) -> str:
    """YYYY-MM-DD, 'today', 'tomorrow', '3d' or '2w' (days or weeks from today) to YYYY-MM-DD."""
    v = str(value).strip().lower()
    base = date.fromisoformat(today) if today else date.today()
    if v == "today":
        return base.isoformat()
    if v == "tomorrow":
        return (base + timedelta(days=1)).isoformat()
    m = re.fullmatch(r"\+?(\d+)\s*([dw])", v)
    if m:
        days = int(m.group(1)) * (7 if m.group(2) == "w" else 1)
        if days > MAX_RELATIVE_DAYS:
            raise ValueError(f"too far ahead: {value!r} (at most {MAX_RELATIVE_DAYS} days)")
        return (base + timedelta(days=days)).isoformat()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ValueError(f"not a date: {value!r} (use YYYY-MM-DD, today, tomorrow, 3d or 2w)") from None


def load_folders(cfg: dict) -> list:
    """The built-in folders (their name, colour, icon and description can be changed; fields can be added),
    then the user's own folders from config.json, in the order written."""
    by_id = {f["id"]: json.loads(json.dumps(f)) for f in BUILTIN_FOLDERS}
    order = [f["id"] for f in BUILTIN_FOLDERS]
    for f in cfg.get("folders") or []:
        if not isinstance(f, dict) or not f.get("id"):
            continue
        fid = str(f["id"])
        base = by_id.get(fid)
        fields = clean_fields(f.get("fields"))
        if base and base.get("builtin"):
            for k in ("name", "color", "icon", "description", "depends_on", "related_to"):
                if k in f:
                    base[k] = f[k]
            known = {x["key"] for x in base["fields"]}
            base["fields"] += [x for x in fields if x["key"] not in known]
            continue
        entry = {"name": fid, "color": "", "icon": "folder", "description": "", "counts": True, "fields": [],
                 "depends_on": [], "related_to": []}
        entry.update({k: v for k, v in f.items() if k != "resolves"})
        entry["fields"] = fields
        for k in ("depends_on", "related_to"):
            entry[k] = [str(x) for x in entry.get(k) or [] if isinstance(x, (str, int))] if isinstance(entry.get(k), list) else []
        entry["builtin"] = False
        by_id[fid] = entry
        if fid not in order:
            order.append(fid)
    return [by_id[i] for i in order]


def clean_fields(value) -> list:
    """The field entries of a folder that are usable: dicts with a key (anything else in config.json is skipped)."""
    return [x for x in value if isinstance(x, dict) and isinstance(x.get("key"), str) and x["key"]] if isinstance(value, list) else []


def find_folder(folders: list, ref: str | None) -> dict | None:
    """A folder by its id, else by its name (both without case)."""
    r = (ref or "").strip().lower()
    return (next((f for f in folders if f["id"].lower() == r), None)
            or next((f for f in folders if str(f.get("name", "")).lower() == r), None))


def folder_of(item: dict) -> str:
    """The folder a need is in. An open need is never in a resolving folder (Done, Archived): if an older
    version left one there, it is in the inbox. A resolved need is in its folder when that folder resolves,
    else in the folder of its status (done -> Done, archived or dismissed -> Archived)."""
    fid = item.get("folder") or ""
    status = item.get("status") or "open"
    if status == "open":
        return "" if fid in RESOLVING else fid
    return fid if fid in RESOLVING else RESOLVED_FOLDER.get(status, "archived")


def parse_field(field: dict, raw, today: str | None = None):
    if raw is None or str(raw).strip() == "":
        return ""
    kind = field.get("type", "text")
    if kind == "date":
        return parse_date(raw, today)
    if kind == "number":
        text = str(raw).strip()
        n = float(text) if NUMBER_RE.fullmatch(text) else math.nan
        if not math.isfinite(n):
            raise ValueError(f"{field.get('label') or field['key']}: not a number: {raw!r}")
        return int(n) if n.is_integer() else n
    if kind == "choice":
        choices = field.get("choices") or []
        if str(raw) not in choices:
            raise ValueError(f"{field.get('label') or field['key']}: one of {', '.join(choices)}")
        return str(raw)
    return str(raw)


def apply_fields(folder: dict, current: dict | None, values: dict | None, today: str | None = None) -> dict:
    """The folder's field values after an update; required fields must have a value."""
    out = dict(current or {})
    known = {f["key"]: f for f in folder.get("fields") or []}
    for k, v in (values or {}).items():
        out[k] = parse_field(known.get(k, {"key": k, "type": "text"}), v, today)
    for f in folder.get("fields") or []:
        if f.get("required") and out.get(f["key"]) in (None, ""):
            raise ValueError(f"{folder['name']} needs {f.get('label') or f['key']}")
    return out


def find_any_item(home: Path, ref: str, project: str | None = None):
    for status in ("open", "resolved"):
        item = find_item(home, ref, status, project)
        if item:
            return item, status
    raise LookupError(f"no item with id or key {ref!r}")


def move_item(home: Path, ref: str, folder_ref: str | None, values: dict | None = None, by: str | None = None,
              project: str | None = None, today: str | None = None, option: str | None = None,
              note: str | None = None, own: bool = False, keep: bool = True) -> dict:
    """Put a need in a folder ('inbox' takes it out of every folder). Done and Archived resolve it;
    any other folder keeps it open. Its values for each folder are kept under fields[<folder id>].
    Done records the option chosen (option), else the need's default; Delayed records the default for now.
    A need already done that moves to Done again with no option keeps its picked option (keep=False: it gets
    its default, as an Undo that puts back a default choice needs).
    note: a note given with the move (it becomes the need's note, and goes to the agent with the signal).
    own=True: the agent of the need's session made the move itself (`add --folder`), so it is not told back."""
    item, where = find_any_item(home, ref, project)
    folders = load_folders(load_config(home))
    folders_by_id = {f["id"]: f for f in folders}
    folder = None if (folder_ref or INBOX).strip().lower() == INBOX else find_folder(folders, folder_ref)
    if folder_ref and folder_ref.strip().lower() != INBOX and folder is None:
        raise LookupError(f"no folder {folder_ref!r} (see: waiting-on-you folder list)")
    check_option(item, option, (folder or {}).get("resolves") == "done")
    before = item_place(item, folders_by_id)
    now = utc_now()
    if folder:
        stored = item.setdefault("fields", {})
        stored[folder["id"]] = apply_fields(folder, stored.get(folder["id"]), values, today)
    item["folder"] = folder["id"] if folder else ""
    resolves = (folder or {}).get("resolves")
    if resolves:
        item.update({"status": resolves, "resolved": item.get("resolved") or now, "resolved_by": by or "agent"})
        mine = item["fields"][folder["id"]]
        if mine.get("note") or mine.get("reason"):
            item["note"] = mine.get("note") or mine.get("reason")
        target = "resolved"
    else:
        item["status"] = "open"
        item.pop("resolved", None)
        target = "open"
    if note is not None:
        item["note"] = str(note)
    here = item["fields"].get(folder["id"], {}) if folder else {}
    said = str(note) if note else str(here.get("note") or here.get("reason") or "")  # this move's note, for the agent
    shown = ", ".join(f"{k}={v}" for k, v in here.items() if v != "")
    words = set_choice(item, folders_by_id, option, by, now, keep=keep and before == "done")
    shown = "; ".join(x for x in (shown, words) if x)
    item["updated"] = now
    item.setdefault("history", []).append(
        {"at": now, "what": f"moved to {folder['name'] if folder else 'Inbox'} by {by or 'agent'}" + (f" ({shown})" if shown else "")})
    src = item_path(home, where, item["id"])
    write_json(src, item)
    if where != target:
        dst = item_path(home, target, item["id"])
        dst.parent.mkdir(parents=True, exist_ok=True)
        replace_file(src, dst)
    signal_agent(home, item, before, folders_by_id, by, now, note=said, own=own)
    return item


def link_item(home: Path, ref: str, depends_on=(), related_to=(), remove: bool = False, by: str | None = None,
              project: str | None = None) -> dict:
    """Add (or with remove=True take out) links from a need to other needs (by id or key)."""
    item, where = find_any_item(home, ref, project)
    for name, refs in (("depends_on", depends_on), ("related_to", related_to)):
        current = list(item.get(name) or [])
        for r in refs:
            if remove:
                current = [x for x in current if x != r]
            elif r not in current and r not in (item["id"], item.get("key")):
                current.append(r)
        item[name] = current
    now = utc_now()
    item["updated"] = now
    item.setdefault("history", []).append({"at": now, "what": f"links {'removed' if remove else 'set'} by {by or 'agent'}"})
    write_json(item_path(home, where, item["id"]), item)
    return item


def edit_item(home: Path, ref: str, due: str | None = None, priority: str | None = None, title: str | None = None,
              by: str | None = None, project: str | None = None, note: str | None = None,
              session: str | None = None) -> dict:
    """Change a need's due date ('none' clears it), priority, title, note, or the session it belongs to."""
    item, where = find_any_item(home, ref, project)
    if session is not None:
        item["session"] = find_session(home, session)["id"]
    if note is not None:
        item["note"] = str(note)
    if priority is not None:
        if priority not in PRIORITIES:
            raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
        item["priority"] = priority
    if due is not None:
        item["due"] = "" if due.strip().lower() in ("", "none") else parse_date(due)
    if title is not None:
        cleaned = " ".join(title.split())[:MAX_TITLE]
        if not cleaned:
            raise ValueError("title is empty")
        item["title"] = cleaned
    now = utc_now()
    item["updated"] = now
    item.setdefault("history", []).append({"at": now, "what": f"edited by {by or 'agent'}"})
    write_json(item_path(home, where, item["id"]), item)
    return item


# ---------------------------------------------------------------- options, choices, signals to the agent

def clean_option(text) -> str:
    """One option: one line, at most MAX_OPTION characters."""
    return " ".join(str(text).split())[:MAX_OPTION]


def clean_options(values) -> list:
    """A need's options as given (CLI): one line each, without repeats, at most MAX_OPTIONS."""
    out = []
    for v in values or []:
        text = clean_option(v)
        if text and text not in out:
            out.append(text)
    if len(out) > MAX_OPTIONS:
        raise ValueError(f"at most {MAX_OPTIONS} options")
    return out


def with_default(options: list, default: str) -> tuple[list, str]:
    """A need's options and default: a default that is not one of the options is added to them."""
    out = list(options)
    if default and default not in out:
        if len(out) >= MAX_OPTIONS:
            raise ValueError(f"at most {MAX_OPTIONS} options")
        out.append(default)
    return out, default or ""


def item_options(item: dict) -> list:
    """The options a need offers, in order. Entries that are not text (a hand edit) are skipped."""
    raw = item.get("options")
    out = []
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, str) and x and x not in out:
            out.append(x)
    return out


def item_default(item: dict) -> str:
    """The option that applies when the user marks the need done without choosing; '' when it has none."""
    d = item.get("default")
    return d if isinstance(d, str) and d and d in item_options(item) else ""


def check_option(item: dict, option: str | None, done: bool) -> None:
    """An option is chosen only when a need is done, and only one of its own options (checked before any write)."""
    if option is None:
        return
    if not done:
        raise ValueError("an option is chosen only when a need is done")
    if option not in item_options(item):
        raise ValueError(f"not an option of this need: {option!r} (its options: {', '.join(item_options(item)) or 'none'})")


def item_place(item: dict, folders_by_id: dict) -> str:
    """Where a need stands for its agent: open, delayed (in a folder with an 'until' date), done, dismissed or archived."""
    status = item.get("status") or "open"
    if status != "open":
        return status if status in ("done", "dismissed") else "archived"
    folder = folders_by_id.get(folder_of(item))
    return "delayed" if folder and folder.get("until") else "open"


def folder_until(item: dict, folders_by_id: dict) -> str:
    """The date a need in an 'until' folder (Delayed) comes back; '' when none."""
    fid = folder_of(item)
    folder = folders_by_id.get(fid) or {}
    values = (item.get("fields") or {}).get(fid)
    return str(values.get(folder["until"]) or "") if folder.get("until") and isinstance(values, dict) else ""


def set_choice(item: dict, folders_by_id: dict, option: str | None, by: str | None, now: str,
               keep: bool = False) -> str:
    """The need's `choice` for where it stands now: done with the option picked ('picked'), else with its default
    ('default'); delayed with its default for now ('for-now', until the folder's date). Anywhere else, or with no
    default, it has none. keep: the need was done before this move (a move within Done), so a picked choice stays
    as it is when no option is given, while it is still one of its options. Returns a few words for the history
    ('' when it has none)."""
    place = item_place(item, folders_by_id)
    default = item_default(item)
    prev = item.get("choice")
    if keep and place == "done" and option is None and isinstance(prev, dict) and prev.get("how") == "picked" \
            and prev.get("option") in item_options(item):
        return choice_words(prev)
    choice = None
    if place == "done" and (option or default):
        choice = {"option": option or default, "how": "picked" if option else "default"}
    elif place == "delayed" and default:
        choice = {"option": default, "how": "for-now", "until": folder_until(item, folders_by_id)}
    if choice is None:
        item.pop("choice", None)
        return ""
    choice.update({"at": now, "by": by or "agent"})
    item["choice"] = choice
    return choice_words(choice)


def choice_words(choice) -> str:
    """A choice in a few words: 'option "drop", chosen', 'option "keep", the default', 'option "keep" for now, the default'."""
    if not isinstance(choice, dict) or not choice.get("option"):
        return ""
    how = {"picked": "chosen", "for-now": "the default"}.get(choice.get("how"), "the default")
    return f'option "{choice["option"]}"' + (" for now" if choice.get("how") == "for-now" else "") + f", {how}"


def writer_is_agent(item: dict) -> bool:
    """Whether this process runs in the need's own session ($WAITING_ON_YOU_SESSION): its agent made the change."""
    env = os.environ.get("WAITING_ON_YOU_SESSION") or ""
    return bool(env) and safe_name(env) == safe_name(item.get("session") or "")


def signal_path(home: Path, sid: str, item_id: str) -> Path:
    return home / "signals" / safe_name(sid) / f"{safe_name(item_id)}.json"


def signal_known(old) -> str:
    """What the agent of a need last knew from its signal file: the event it was last told, or made itself ('' when
    none, or when it last knew that the need is back in the list). A pending signal keeps it in `known`."""
    if not isinstance(old, dict):
        return ""
    if old.get("told"):
        event = old.get("event")
        return event if isinstance(event, str) and event != "reopened" else ""
    known = old.get("known")
    return known if isinstance(known, str) else ""


def signal_agent(home: Path, item: dict, before: str, folders_by_id: dict, by: str | None, now: str,
                 note: str = "", own: bool = False) -> dict | None:
    """Write the signal that tells the need's session agent what happened to the need: done, dismissed, archived,
    delayed, or back in the list (reopened). One file per need holds the latest; it is `pending` until a hook (or
    `decisions`) tells the agent, and `known` keeps what the agent last knew meanwhile. A change the agent made itself
    (own, or $WAITING_ON_YOU_SESSION) is written as told. A need back in the list is told only when the agent knew
    something else about it; else its untold signal is withdrawn. note: the note given with this change.
    Returns the signal written, or None."""
    sid = item.get("session") or ""
    after = item_place(item, folders_by_id)
    if not sid or before == after == "open":
        return None
    path = signal_path(home, sid, item["id"])
    old = read_json(path)
    old = old if isinstance(old, dict) else None
    mine = own or writer_is_agent(item)
    known = signal_known(old)
    signal = {"session": sid, "item": item["id"], "key": item.get("key") or "", "title": item.get("title") or ""}
    if after == "open":
        if not known:
            if old is None:
                return None  # its agent never heard of a change to this need: nothing to take back
            signal.update({"event": "reopened", "pending": False, "told": "", "known": ""})  # withdrawn
        else:
            signal.update({"event": "reopened", "was": known, "pending": not mine, "told": now if mine else "",
                           "known": known})
    else:
        signal.update({"event": after, "pending": not mine, "told": now if mine else "", "known": known})
        if isinstance(item.get("choice"), dict):
            signal["choice"] = item["choice"]
        if after == "delayed":
            signal["until"] = folder_until(item, folders_by_id)
        if note:
            signal["note"] = str(note)[:300]
    signal.update({"by": by or "agent", "at": now})
    write_json(path, signal)
    return signal


def pending_signals(home: Path, sid: str) -> list:
    """The signals a session's agent has not been told yet, oldest first."""
    found = [s for s in read_dir(home / "signals" / safe_name(sid)) if s.get("pending") is True]
    found.sort(key=lambda s: str(s.get("at") or ""))
    return found


def signal_line(sig: dict) -> str:
    """One line for the agent about one need (at most MAX_TOLD_LINE characters)."""
    ref = str(sig.get("key") or sig.get("item") or "?")[:MAX_OPTION]
    event = sig.get("event") or ""
    choice = sig.get("choice") if isinstance(sig.get("choice"), dict) else {}
    opt = choice.get("option") or ""
    if event == "done":
        what = "done"
        if opt and choice.get("how") == "picked":
            what += f'. The user chose "{opt}"'
        elif opt:
            what += f'. The user marked it done without choosing, so the default "{opt}" applies'
    elif event == "delayed":
        what = f"delayed until {sig.get('until') or 'later'}"
        what += (f'. For now (until then, or until the user acts on it) the default "{opt}" applies' if opt
                 else ". Not now: it comes back to the user on that date")
    elif event == "dismissed":
        what = "dismissed: no longer needed; do nothing more about it"
    elif event == "archived":
        what = "archived: put away; do nothing more about it"
    elif event == "reopened":
        what = ("back in the user's list" + (f'; what you knew before ("{sig["was"]}") no longer stands' if sig.get("was") else "")
                + "; wait for the user")
    else:
        what = str(event or "changed")
    note = f' Note: "{str(sig["note"])[:300]}"' if sig.get("note") else ""
    return f'- "{str(sig.get("title") or "?")[:MAX_TITLE]}" ({ref}): {what}.{note}'[:MAX_TOLD_LINE]


def tell_text(signals: list, limit: int | None = None, max_chars: int | None = None) -> tuple[str, list]:
    """The message for an agent, and the signals in it (with a limit, the rest wait for the next message;
    max_chars keeps room for the line that says how many)."""
    head = f"{NAME}: the user acted on needs you recorded (`waiting-on-you show KEY` shows one):"
    lines, shown, size = [head], [], len(head)
    room = (max_chars - 80) if max_chars else None
    for sig in signals:
        line = signal_line(sig)
        if (limit and len(shown) >= limit) or (room and shown and size + len(line) + 1 > room):
            break
        lines.append(line)
        shown.append(sig)
        size += len(line) + 1
    if len(signals) > len(shown):
        lines.append(f"({len(signals) - len(shown)} more: run `waiting-on-you decisions`.)")
    return "\n".join(lines), shown


def mark_told(home: Path, signals: list, now: str | None = None) -> None:
    """Mark signals as told, unless a newer signal for the same need replaced one meanwhile."""
    now = now or utc_now()
    for sig in signals:
        path = signal_path(home, str(sig.get("session") or ""), str(sig.get("item") or ""))
        cur = read_json(path)
        if isinstance(cur, dict) and cur.get("pending") is True and cur.get("at") == sig.get("at") \
                and cur.get("event") == sig.get("event"):
            cur.update({"pending": False, "told": now})
            write_json(path, cur)


def tell_agent(home: Path, sid: str, out) -> int:
    """Print a session's pending signals for its agent and mark them told. The hook calls it on SessionStart and
    UserPromptSubmit: Claude Code and Codex add that output to the agent's context. Returns how many were told."""
    signals = pending_signals(home, sid)
    if not signals:
        return 0
    text, shown = tell_text(signals, MAX_TOLD, MAX_TOLD_CHARS)
    out.write(text + "\n")
    out.flush()
    mark_told(home, shown)
    return len(shown)


# ---------------------------------------------------------------- session folders

def session_folder_path(home: Path, sid: str) -> Path:
    return home / "session-folders" / f"{safe_name(sid)}.json"


def load_session_folders(home: Path) -> dict:
    """session id -> its folder record ({session, folder, fields, note, history}). A record without a session
    id is skipped; a `folder` that is not text, or `fields` that are not an object, read as empty."""
    out = {}
    for m in read_dir(home / "session-folders"):
        if not isinstance(m.get("session"), str) or not m["session"]:
            continue
        if not isinstance(m.get("folder"), str):
            m["folder"] = ""
        if not isinstance(m.get("fields"), dict):
            m["fields"] = {}
        out[m["session"]] = m
    return out


def session_folder_state(record: dict | None, folders_by_id: dict, today: str):
    """(shows, back) for an idle session: a session in Done or Archived, in a folder that does not count, or in
    Delayed before its date stays out of the list; it is back when the date has come."""
    fid = (record or {}).get("folder") or ""
    folder = folders_by_id.get(fid) if fid else None
    if folder is None:
        return True, False
    if folder.get("resolves"):
        return False, False
    until = folder.get("until")
    if until:
        values = (record.get("fields") or {}).get(fid)
        when = str(values.get(until) or "") if isinstance(values, dict) else ""
        return (True, True) if not when or when <= today else (False, False)
    return folder.get("counts", True) is not False, False


def move_session(home: Path, session_ref: str, folder_ref: str | None, values: dict | None = None,
                 note: str | None = None, priority: str | None = None, due: str | None = None,
                 by: str | None = None, today: str | None = None, picks: dict | None = None) -> tuple[dict, list]:
    """Put a whole session in a folder: every open need of it moves there (with the same values, priority,
    due date and note), and the session itself is recorded in session-folders/. 'inbox' takes it out.
    picks: need id -> the option chosen for it, when the folder is Done (checked before anything is written)."""
    sid = find_session(home, session_ref)["id"]
    folders = load_folders(load_config(home))
    to_inbox = (folder_ref or INBOX).strip().lower() == INBOX
    folder = None if to_inbox else find_folder(folders, folder_ref)
    if not to_inbox and folder is None:
        raise LookupError(f"no folder {folder_ref!r} (see: waiting-on-you folder list)")
    if priority and priority not in PRIORITIES:
        raise ValueError(f"priority must be one of {', '.join(PRIORITIES)}")
    if due is not None:  # checked before anything is written, like the folder's values below
        due = "none" if due.strip().lower() in ("", "none") else parse_date(due, today)
    path = session_folder_path(home, sid)
    record = read_json(path) if path.exists() else None
    record = record if isinstance(record, dict) else {"session": sid, "folder": "", "fields": {}, "note": "", "history": []}
    if not isinstance(record.get("fields"), dict):
        record["fields"] = {}
    shared = None
    if folder:  # checks the values once, before anything is written; every need then gets the same values
        current = record["fields"].get(folder["id"])
        shared = record["fields"][folder["id"]] = apply_fields(folder, current if isinstance(current, dict) else None, values, today)
    needs = [it for it in load_items(home, "open") if it.get("session") == sid]
    picks = picks or {}
    for it in needs:
        check_option(it, picks.get(it["id"]), (folder or {}).get("resolves") == "done")
    moved = []
    for it in needs:
        move_item(home, it["id"], folder["id"] if folder else INBOX, shared, by=by, today=today,
                  option=picks.get(it["id"]), note=note)
        if priority or due is not None:
            edit_item(home, it["id"], due=due, priority=priority or None, by=by)
        moved.append(it["id"])
    now = utc_now()
    record.update({"session": sid, "folder": folder["id"] if folder else "", "updated": now})
    if note is not None:
        record["note"] = str(note)
    if not isinstance(record.get("history"), list):
        record["history"] = []
    record["history"].append(
        {"at": now, "what": f"moved to {folder['name'] if folder else 'Inbox'} by {by or 'agent'} ({len(moved)} needs)"})
    write_json(path, record)
    return record, moved


def sessions_text(n) -> str:
    return f", {n} session{'' if n == 1 else 's'}" if n else ""


def folder_sessions(home: Path, folder_id: str) -> list:
    """The sessions recorded in a folder, newest first."""
    records = [r for r in load_session_folders(home).values() if r.get("folder") == folder_id]
    records.sort(key=lambda r: parse_iso(r.get("updated")), reverse=True)
    return records


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "folder"


def parse_field_spec(spec: str) -> dict:
    """KEY[:TYPE[:LABEL]][!]; TYPE is text, date, number or choice=a|b|c; '!' makes it required."""
    s = spec.strip()
    required = s.endswith("!")
    parts = (s[:-1] if required else s).split(":", 2)
    key = parts[0].strip()
    kind = parts[1].strip() if len(parts) > 1 and parts[1].strip() else "text"
    label = parts[2].strip() if len(parts) > 2 and parts[2].strip() else (key[:1].upper() + key[1:]).replace("_", " ")
    choices = None
    if kind.startswith("choice="):
        choices = [c for c in kind[len("choice="):].split("|") if c]
        kind = "choice"
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key) or kind not in FIELD_TYPES or (kind == "choice" and not choices):
        raise ValueError(f"bad field {spec!r}: use KEY[:TYPE[:LABEL]][!], TYPE text, date, number or choice=a|b")
    field = {"key": key, "label": label, "type": kind}
    if required:
        field["required"] = True
    if choices:
        field["choices"] = choices
    return field


def save_folder(home: Path, folder_id: str, *, create: bool, name: str | None = None, color: str | None = None,
                icon: str | None = None, description: str | None = None, counts: bool | None = None,
                until: str | None = None, fields=(), depends_on=(), related_to=()) -> dict:
    """Add a folder (create=True) or change one in config.json. Built-in folders keep their own rules."""
    cfg = load_config(home, strict=True)
    entries = cfg.setdefault("folders", [])
    builtin = folder_id in {f["id"] for f in BUILTIN_FOLDERS}
    entry = next((f for f in entries if isinstance(f, dict) and f.get("id") == folder_id), None)
    if create and (entry or builtin):
        raise ValueError(f"folder {folder_id!r} exists")
    if not create and entry is None and not builtin:
        raise LookupError(f"no folder {folder_id!r}")
    if entry is None:
        entry = {"id": folder_id}
        entries.append(entry)
    for k, v in (("name", name), ("color", color), ("icon", icon), ("description", description)):
        if v is not None:
            entry[k] = v
    if counts is not None and not builtin:
        entry["counts"] = counts
    if fields:
        current = [f for f in entry.get("fields") or [] if f.get("key") not in {x["key"] for x in fields}]
        entry["fields"] = current + list(fields)
    if until is not None and not builtin:
        merged = {f["key"]: f for f in load_folders({"folders": [entry]})[-1].get("fields") or []}
        if until and merged.get(until, {}).get("type") != "date":
            raise ValueError(f"--until must name a date field of the folder, not {until!r}")
        entry["until"] = until
    for k, refs in (("depends_on", depends_on), ("related_to", related_to)):
        if refs:
            entry[k] = list(dict.fromkeys(list(entry.get(k) or []) + list(refs)))
    save_config(home, cfg)
    return find_folder(load_folders(cfg), folder_id)


def item_state(item: dict, folders_by_id: dict, today: str):
    """(waits_now, back): whether an open need waits on you today, and whether it came back from a
    folder with an 'until' date (for example Delayed) because that date has come."""
    fid = folder_of(item)
    folder = folders_by_id.get(fid) if fid else None
    if folder is None:
        return True, False
    until = folder.get("until")
    if until:
        when = ((item.get("fields") or {}).get(fid) or {}).get(until) or ""
        return (True, True) if not when or when <= today else (False, False)
    return folder.get("counts", True) is not False, False


def folder_counts(home: Path, folders: list, open_items: list, today: str, session_folders: dict | None = None) -> list:
    """Each folder with the number of needs in it, how many came back (an 'until' folder), and its sessions."""
    counts = {f["id"]: [0, 0, 0] for f in folders}
    by_id = {f["id"]: f for f in folders}
    for it in open_items:
        fid = folder_of(it)
        if fid in counts:
            counts[fid][0] += 1
            if item_state(it, by_id, today)[1]:
                counts[fid][1] += 1
    for it in load_items(home, "resolved"):
        fid = folder_of(it)
        if fid in counts:
            counts[fid][0] += 1
    for record in (session_folders or {}).values():
        fid = record.get("folder") or ""
        if fid in counts:
            counts[fid][2] += 1
    return [{"id": f["id"], "name": f.get("name", f["id"]), "color": f.get("color", ""), "icon": f.get("icon", "folder"),
             "count": counts[f["id"]][0], "back": counts[f["id"]][1], "sessions": counts[f["id"]][2]} for f in folders]


def folder_items(home: Path, folder_ref: str, today: str | None = None) -> tuple[dict, list]:
    """A folder and the needs in it: an 'until' folder by that date, resolved folders newest first,
    others by priority, then age."""
    folders = load_folders(load_config(home))
    folder = find_folder(folders, folder_ref)
    if folder is None:
        raise LookupError(f"no folder {folder_ref!r} (see: waiting-on-you folder list)")
    if folder.get("resolves"):
        items = [it for it in load_items(home, "resolved") if folder_of(it) == folder["id"]]
        items.sort(key=lambda it: parse_iso(it.get("resolved") or it.get("updated")), reverse=True)
        return folder, items
    items = [it for it in load_items(home, "open") if folder_of(it) == folder["id"]]
    until = folder.get("until")
    if until:
        items.sort(key=lambda it: (((it.get("fields") or {}).get(folder["id"]) or {}).get(until) or "", it.get("created", "")))
    else:
        items.sort(key=lambda it: (PRIORITY_RANK.get(it.get("priority") or "normal", 2), it.get("created", "")))
    return folder, items


def item_flags(item: dict, folders_by_id: dict, open_refs: dict, today: str) -> dict:
    """View-only facts about a need: its folder, blocking needs, an overdue due date, a return from Delayed."""
    deps = [open_refs[d]["id"] for d in item.get("depends_on") or [] if d in open_refs and open_refs[d]["id"] != item["id"]]
    folder = folders_by_id.get(folder_of(item))
    return {"folder": folder["id"] if folder else "", "blocked_by": deps,
            "overdue": bool(item.get("due")) and item["due"] < today,
            "back": item_state(item, folders_by_id, today)[1]}


# ---------------------------------------------------------------- the view model

def build_view(home: Path, show_all: bool = False, project_filter: str | None = None,
               idle_hours: float = IDLE_HOURS, today: str | None = None) -> dict:
    """Projects -> sessions -> open items, with the counts. Same rules as the VS Code extension.

    A session shows when it has open items, waits on a permission prompt, or ended a turn in the
    last idle_hours. Only open items and permission prompts count as waiting on you; a need in a folder
    that does not count (Delayed until its date, for example) stays out. Needs are ordered by priority.
    A whole session put in a folder (move_session) is out of the list while idle, unless the folder counts;
    when it comes back from an 'until' folder (Delayed) it shows again, however long it has been idle.
    A shown session carries the number of decisions its agent has not been told yet ("decisions").
    """
    cfg = load_config(home)
    sessions = load_sessions(home)
    all_open = load_items(home, "open")
    today = today or today_iso()
    folders = load_folders(cfg)
    folders_by_id = {f["id"]: f for f in folders}
    open_refs = {}
    for it in all_open:
        open_refs[it["id"]] = it
        if it.get("key"):
            open_refs.setdefault(it["key"], it)
    items = []
    for it in all_open:
        if item_state(it, folders_by_id, today)[0]:
            items.append(dict(it, _flags=item_flags(it, folders_by_id, open_refs, today)))
    now = time.time()
    by_session: dict = {}
    for it in items:
        sid = it.get("session") or ""
        by_session.setdefault(sid if sid in sessions else "", []).append(it)
    projects: dict = {}

    def project_entry(name: str, root: str = "") -> dict:
        if name not in projects:
            conf = next((p for p in project_confs(cfg) if p.get("name") == name), None)
            projects[name] = {"name": name, "root": (conf or {}).get("root") or root, "sessions": [], "count": 0}
        return projects[name]

    session_folders = load_session_folders(home)
    for sid, s in sessions.items():
        state = effective_state(s)
        its = by_session.get(sid, [])
        recent = now - parse_iso(s.get("updated")) < idle_hours * 3600
        shows, back = session_folder_state(session_folders.get(sid), folders_by_id, today)
        visible = show_all or its or state == "permission" or back or (state == "waiting" and recent and shows)
        if not visible:
            continue
        entry = project_entry(s.get("project") or "?", s.get("root") or "")
        record = session_folders.get(sid) or {}
        entry["sessions"].append({"session": s, "state": state, "items": sorted(its, key=item_order),
                                  "folder": record.get("folder") if record.get("folder") in folders_by_id else "",
                                  "back": back, "decisions": len(pending_signals(home, sid))})
        entry["count"] += len(its) + (1 if state == "permission" else 0)
    for it in by_session.get("", []):
        entry = project_entry(it.get("project") or "?")
        orphan = next((x for x in entry["sessions"] if x["session"].get("id") == ""), None)
        if orphan is None:
            orphan = {"session": {"id": "", "label": "no session", "title": "", "project": entry["name"]},
                      "state": "none", "items": [], "decisions": 0}
            entry["sessions"].append(orphan)
        orphan["items"].append(it)
        orphan["items"].sort(key=item_order)
        entry["count"] += 1
    order = {"permission": 0, "waiting": 1, "working": 2, "none": 3, "closed": 4}
    for entry in projects.values():
        entry["sessions"].sort(key=lambda x: (order.get(x["state"], 5), -len(x["items"]),
                                              -parse_iso(x["session"].get("updated"))))
    for entry in projects.values():
        entry["reminders"] = docs_reminders(entry, next((c for c in project_confs(cfg) if c.get("name") == entry["name"]), None))
    plist = sorted(projects.values(), key=lambda p: (-p["count"], p["name"].lower()))
    if project_filter:
        plist = [p for p in plist if p["name"].lower() == project_filter.lower()]
    total = sum(p["count"] for p in plist)
    return {"count": total, "projects": plist, "folders": folder_counts(home, folders, all_open, today, session_folders),
            "today": today, "generated": utc_now(), "now": now}


def item_order(item: dict):
    return (PRIORITY_RANK.get(item.get("priority") or "normal", 2), item.get("created", ""))


def docs_reminders(entry: dict, conf: dict | None) -> list:
    """A reminder to add project docs, for a project in the list that has none and has not turned it off.
    It is shown under the project and does not count as waiting on you."""
    if entry["name"] == "?" or (conf and conf.get("docs")) or (conf or {}).get("docs_reminder", True) is False:
        return []
    return [{"id": f"docs:{entry['name']}", "kind": "docs", "title": f"Add project docs for {entry['name']}",
             "project": entry["name"], "root": entry.get("root") or ""}]


def summarize(view: dict) -> dict:
    """The shape of a view without times: used to check that the extension keeps the same rules."""
    return {"count": view["count"], "projects": [
        {"name": p["name"], "count": p["count"], "reminders": [r["id"] for r in p.get("reminders", [])], "sessions": [
            {"id": e["session"].get("id", ""), "state": e["state"], "items": [i.get("id") for i in e["items"]],
             "folder": e.get("folder") or "", "back": bool(e.get("back")), "decisions": e.get("decisions", 0)}
            for e in p["sessions"]]}
        for p in view["projects"]],
        "folders": {f["id"]: [f["count"], f["back"], f.get("sessions", 0)] for f in view.get("folders", [])}}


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
    mark = f"  ({'back from ' if entry.get('back') else ''}{entry['folder']})" if entry.get("folder") else ""
    n = entry.get("decisions") or 0
    told = f"  ({n} to tell the agent)" if n else ""
    return f"{name}  [{text} {age_text(s.get('since'), now)}]{extra}{mark}{told}"


def render_text(view: dict) -> str:
    lines = [f"{NAME}: {view['count']} waiting"]
    if not view["projects"]:
        lines.append("  nothing")
    for p in view["projects"]:
        lines.append("")
        lines.append(f"{p['name']}  ({p['root']})  {p['count']}")
        for r in p.get("reminders", []):
            lines.append(f"  [tip] {r['title']}: waiting-on-you project add \"{p['name']}\" \"{r['root']}\" --doc LABEL=GLOB"
                         " (or --docs-reminder off)")
        for entry in p["sessions"]:
            sid = entry["session"].get("id", "")
            tool = entry["session"].get("tool", "")
            lines.append(f"  {session_heading(entry, view['now'])}" + (f"  {tool} {sid[:8]}" if sid else ""))
            for it in entry["items"]:
                refs = f"  ({', '.join(it.get('refs') or [])})" if it.get("refs") else ""
                lines.append(f"    [{it.get('kind')}] {it.get('title')}{refs}  <{it.get('key') or it.get('id')}, "
                             f"{age_text(it.get('created'), view['now'])}>{item_marks(it, view)}")
    shown = [f"{f['name']} {f['count']}" + (f" ({f['back']} back)" if f["back"] else "") + sessions_text(f.get("sessions"))
             for f in view.get("folders", []) if f["count"] or f.get("sessions")]
    if shown:
        lines += ["", "Folders: " + ", ".join(shown)]
    return "\n".join(lines)


def item_marks(item: dict, view: dict) -> str:
    flags = item.get("_flags") or {}
    names = {f["id"]: f["name"] for f in view.get("folders", [])}
    marks = []
    if flags.get("back"):
        marks.append(f"back from {names.get(item.get('folder'), item.get('folder'))}")
    elif flags.get("folder"):
        marks.append(names.get(flags["folder"], flags["folder"]))
    if item.get("priority") and item["priority"] != "normal":
        marks.append(item["priority"])
    if item.get("due"):
        marks.append(f"due {item['due']}" + (" OVERDUE" if flags.get("overdue") else ""))
    if flags.get("blocked_by"):
        marks.append("blocked by " + ", ".join(flags["blocked_by"]))
    if item_options(item):
        marks.append(options_text(item))
    return ("  · " + " · ".join(marks)) if marks else ""


def options_text(item: dict) -> str:
    """A need's options, its default marked: 'options: keep (default) / drop'."""
    default = item_default(item)
    return "options: " + " / ".join(o + (" (default)" if o == default else "") for o in item_options(item))


def render_markdown(view: dict, cfg: dict) -> str:
    projects_conf = {p.get("name"): p for p in project_confs(cfg)}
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
                opts = f" · {options_text(it)}" if item_options(it) else ""
                out.append(f"- [ ] **{it.get('kind')}** {it.get('title')}{ref_text} `{it.get('key') or it.get('id')}`{opts}")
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
            session = handle_hook(payload, home, tool=args.tool)
            if session and payload.get("hook_event_name") in TELL_EVENTS:
                tell_agent(home, session["id"], sys.stdout)  # printed text goes into the agent's context
    except Exception as exc:  # a hook must never fail or block a session
        log_hook_error(home, exc)
    return 0


def log_hook_error(home: Path, exc: Exception) -> None:
    """One line in hook-errors.log; never raises."""
    try:
        home.mkdir(parents=True, exist_ok=True)
        with open(home / "hook-errors.log", "a", encoding="utf-8") as f:
            f.write(f"{utc_now()} {type(exc).__name__}: {exc}\n")
    except Exception:
        pass


def read_detail(value: str | None) -> str:
    if not value:
        return ""
    if value.startswith("@"):
        return Path(value[1:]).read_text(encoding="utf-8")
    return value


def parse_sets(pairs) -> dict:
    out = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not key.strip():
            raise ValueError(f"--set needs KEY=VALUE, not {pair!r}")
        out[key.strip()] = value
    return out


def cmd_add(args, home: Path) -> int:
    item, created = add_item(home, kind=args.kind, title=args.title, detail=read_detail(args.detail),
                             refs=args.ref or [], key=args.key, session=args.session, project=args.project,
                             by=args.by, folder=args.folder, values=parse_sets(args.set),
                             depends_on=args.depends_on or [], related_to=args.related_to or [],
                             due=args.due, priority=args.priority, options=args.option, default=args.default)
    print(f"{'added' if created else 'updated'} {item['id']}" + (f" (key {item['key']})" if item.get("key") else "")
          + f" in {item['project']}" + (f", session {item['session'][:8]}" if item.get("session") else ", no session")
          + (f"; {options_text(item)}" if item_options(item) else ""))
    return 0


def cmd_resolve(args, home: Path, status: str) -> int:
    option = getattr(args, "option", None)
    if option is not None:  # every need must offer it: checked before any need is written
        for ref in args.ref:
            item = find_item(home, ref, "open", args.project)
            if not item:
                raise LookupError(f"no open item with id or key {ref!r}")
            check_option(item, option, status == "done")
    for ref in args.ref:
        item = resolve_item(home, ref, status=status, note=args.note or "", by=args.by, project=args.project,
                            option=getattr(args, "option", None))
        words = choice_words(item.get("choice"))
        print(f"{status} {item['id']}: {item['title']}" + (f" ({words})" if words else ""))
    return 0


def cmd_show(args, home: Path) -> int:
    """One need: where it stands, its options, the choice, the note, the last lines of its history."""
    item, where = find_any_item(home, args.ref, args.project)
    if args.json:
        print(json.dumps(item, ensure_ascii=False, indent=1))
        return 0
    folders_by_id = {f["id"]: f for f in load_folders(load_config(home))}
    place = item_place(item, folders_by_id)
    folder = folders_by_id.get(folder_of(item))
    lines = [f"{item.get('title')}  <{item.get('key') or item.get('id')}>",
             f"  {item.get('kind')} · {item.get('status') or 'open'}" + (f" · in {folder['name']}" if folder else "")
             + (f" until {folder_until(item, folders_by_id)}" if place == "delayed" else "")
             + f" · {item.get('project')}" + (f" · session {item['session'][:8]}" if item.get("session") else "")]
    if item_options(item):
        lines.append(f"  {options_text(item)}")
    words = choice_words(item.get("choice"))
    if words:
        lines.append(f"  choice: {words}")
    if item.get("note"):
        lines.append(f"  note: {item['note']}")
    for h in (item.get("history") or [])[-5:]:
        if isinstance(h, dict):
            lines.append(f"  {h.get('at', '?')}  {h.get('what', '')}")
    print("\n".join(lines))
    return 0


def cmd_decisions(args, home: Path) -> int:
    """What the user did with this session's needs that its agent has not been told yet; then they count as told.
    A session guessed from the folder (no --session, no $WAITING_ON_YOU_SESSION) is only peeked at: the guess can
    name another agent's session, whose hook must still tell it."""
    given = args.session or os.environ.get("WAITING_ON_YOU_SESSION")
    ref = given or guess_session(home, os.getcwd())
    if not ref:
        raise LookupError("no session found; pass --session")
    sid = find_session(home, ref)["id"]
    if not given and not args.json:
        print(f"(session {sid[:8]}, guessed from this folder: shown, not counted as told; pass --session {sid[:8]} to count them)")
    signals = pending_signals(home, sid)
    if args.json:
        print(json.dumps(signals, ensure_ascii=False, indent=1))
    elif signals:
        print(tell_text(signals)[0])
    else:
        print(f"{NAME}: nothing new from the user for session {sid[:8]}.")
    if signals and given and not args.peek:
        mark_told(home, signals)
    return 0


def cmd_reopen(args, home: Path) -> int:
    item = reopen_item(home, args.ref, by=args.by)
    print(f"reopened {item['id']}: {item['title']}")
    return 0


def cmd_move(args, home: Path) -> int:
    values = parse_sets(args.set)
    if getattr(args, "to", None):
        values["delayed_to"] = args.to
    if getattr(args, "reason", None):
        values["reason"] = args.reason
    due = getattr(args, "due", None)
    if due is not None:  # checked before any need is written
        due = "none" if due.strip().lower() in ("", "none") else parse_date(due)
    for ref in args.ref:  # the note goes with the move, so the agent's signal carries it
        item = move_item(home, ref, args.folder, values, by=args.by, project=args.project, note=getattr(args, "note", None))
        if getattr(args, "priority", None) or due is not None:
            item = edit_item(home, item["id"], due=due, priority=getattr(args, "priority", None), by=args.by)
        words = choice_words(item.get("choice"))
        print(f"{item['id']} -> {item.get('folder') or 'inbox'}: {item['title']}" + (f" ({words})" if words else ""))
    return 0


def cmd_move_session(args, home: Path) -> int:
    record, moved = move_session(home, args.session, args.folder, parse_sets(args.set), note=args.note,
                                 priority=args.priority, due=args.due, by=args.by)
    print(f"session {record['session'][:8]} -> {record.get('folder') or 'inbox'} ({len(moved)} needs moved)")
    return 0


def cmd_link(args, home: Path) -> int:
    item = link_item(home, args.ref, depends_on=args.depends_on or [], related_to=args.related_to or [],
                     remove=args.remove, by=args.by, project=args.project)
    print(f"{item['id']}: depends on [{', '.join(item.get('depends_on') or [])}], "
          f"related to [{', '.join(item.get('related_to') or [])}]")
    return 0


def cmd_edit(args, home: Path) -> int:
    item = edit_item(home, args.ref, due=args.due, priority=args.priority, title=args.title, by=args.by,
                     project=args.project, session=args.session)
    print(f"{item['id']}: {item['title']} (priority {item.get('priority') or 'normal'}"
          + (f", due {item['due']}" if item.get("due") else "") + ")")
    return 0


def cmd_folder(args, home: Path) -> int:
    if args.action == "list":
        view = build_view(home)
        counts = {f["id"]: f for f in view["folders"]}
        for f in load_folders(load_config(home)):
            c = counts.get(f["id"], {})
            rules = "resolves" if f.get("resolves") else (f"until {f['until']}" if f.get("until") else
                                                         ("counts" if f.get("counts", True) else "does not count"))
            fields = ", ".join(x["key"] + ("!" if x.get("required") else "") for x in f.get("fields") or [])
            links = "".join(f"; {k.replace('_', ' ')} {', '.join(f[k])}" for k in ("depends_on", "related_to") if f.get(k))
            print(f"{f['id']}: {f.get('name')}  [{f.get('color') or 'no colour'}, {f.get('icon')}, {rules}]  "
                  f"{c.get('count', 0)} needs" + (f" ({c['back']} back)" if c.get("back") else "")
                  + sessions_text(c.get("sessions"))
                  + (f"  fields: {fields}" if fields else "") + links)
        return 0
    if not args.name:
        raise ValueError(f"folder {args.action} needs a NAME (or an id for edit)")
    fields = [parse_field_spec(s) for s in args.field or []]
    if args.action == "add":
        fid = args.id or slug(args.name)
        name = args.name
    else:
        folder = find_folder(load_folders(load_config(home)), args.name)
        if folder is None:
            raise LookupError(f"no folder {args.name!r}")
        fid, name = folder["id"], args.rename
    folder = save_folder(home, fid, create=args.action == "add", name=name, color=args.color, icon=args.icon,
                         description=args.description, counts=args.counts, until=args.until, fields=fields,
                         depends_on=args.depends_on or [], related_to=args.related_to or [])
    print(f"folder {folder['id']}: {folder['name']}")
    return 0


def print_folder(home: Path, ref: str) -> int:
    folder, items = folder_items(home, ref)
    print(f"{folder['name']}: {len(items)}" + (f"  ({folder['description']})" if folder.get("description") else ""))
    sessions = load_sessions(home)
    for record in folder_sessions(home, folder["id"]):
        s = sessions.get(record["session"], {})
        values = ((record.get("fields") or {}).get(folder["id"]) or {})
        shown = ", ".join(f"{k}={v}" for k, v in values.items() if v != "")
        print(f"  [session] {s.get('label', '?')}: {s.get('title', '')}  <{record['session'][:8]}>  {s.get('project', '')}"
              + (f"  · {shown}" if shown else ""))
    for it in items:
        values = ((it.get("fields") or {}).get(folder["id"]) or {})
        shown = ", ".join(f"{k}={v}" for k, v in values.items() if v != "")
        words = choice_words(it.get("choice"))
        print(f"  [{it.get('kind')}] {it.get('title')}  <{it.get('key') or it.get('id')}>  {it.get('project')}"
              + (f"  · {shown}" if shown else "") + (f"  · {words}" if words else ""))
    return 0


def cmd_list(args, home: Path) -> int:
    if args.folder:
        return print_folder(home, args.folder)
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
    for sub in ("config.json", "sessions", "items/open", "session-folders", "signals"):
        p = home / sub
        pattern = "*/*.json" if sub == "signals" else "*.json"
        files = [p] if p.is_file() else (sorted(p.glob(pattern)) if p.is_dir() else [])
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
    cfg = load_config(home, strict=args.action != "list")
    if args.action == "list":
        for p in project_confs(cfg):
            print(f"{p.get('name', '?')}: {p.get('root', '?')}  docs={len(p.get('docs') or {})} links={len(p.get('links') or [])}")
        return 0
    if not args.name or not args.root:
        raise ValueError("project add needs NAME and ROOT")
    proj = next((p for p in project_confs(cfg) if p.get("name") == args.name), None)
    if proj is None:
        proj = {"name": args.name}
        cfg["projects"].append(proj)
    proj["root"] = clean_path(args.root)
    if args.docs_reminder:
        proj["docs_reminder"] = args.docs_reminder == "on"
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
    a.add_argument("--folder", help="put it in this folder at once (id or name)")
    a.add_argument("--set", action="append", metavar="KEY=VALUE", help="a field of that folder; repeatable")
    a.add_argument("--depends-on", action="append", metavar="ID|KEY", help="a need this one waits for; repeatable")
    a.add_argument("--related-to", action="append", metavar="ID|KEY", help="a related need; repeatable")
    a.add_argument("--due", help="due date: YYYY-MM-DD, today, tomorrow, 3d, 2w")
    a.add_argument("--priority", choices=PRIORITIES)
    a.add_argument("--option", action="append", metavar="TEXT",
                   help="an answer the user can choose; repeatable (given: they replace the need's options)")
    a.add_argument("--default", metavar="TEXT",
                   help="the option that applies when the user marks the need done without choosing (or delays it)")

    for name, helptext in (("done", "mark needs done (moved to resolved/)"),
                           ("dismiss", "mark needs dismissed: no longer needed (moved to resolved/)")):
        d = sub.add_parser(name, help=helptext)
        d.add_argument("ref", nargs="+", help="item id or key")
        d.add_argument("--note", help="how it was resolved, e.g. 'yes, go on'")
        if name == "done":
            d.add_argument("--option", metavar="TEXT", help="the option chosen (default: the need's default)")
        d.add_argument("--project", help="limit key lookup to this project")
        d.add_argument("--by", help="who resolves it (default: agent)")

    sh = sub.add_parser("show", help="one need: where it stands, its options and the choice made")
    sh.add_argument("ref", help="item id or key")
    sh.add_argument("--project")
    sh.add_argument("--json", action="store_true")

    de = sub.add_parser("decisions", help="what the user did with this session's needs since its agent was last told")
    de.add_argument("--session", help="session id (default: $WAITING_ON_YOU_SESSION, else a guess from the folder)")
    de.add_argument("--peek", action="store_true", help="show them, but do not count them as told")
    de.add_argument("--json", action="store_true")

    r = sub.add_parser("reopen", help="move a resolved need back to open")
    r.add_argument("ref", help="item id or key")
    r.add_argument("--by")

    mv = sub.add_parser("move", help="put needs in a folder ('inbox' takes them out); Done and Archived resolve them")
    mv.add_argument("ref", nargs="+", help="item id or key")
    mv.add_argument("folder", help="folder id or name, or inbox")
    mv.add_argument("--set", action="append", metavar="KEY=VALUE", help="a field of that folder; repeatable")
    mv.add_argument("--note", help="a note on the need")
    mv.add_argument("--priority", choices=PRIORITIES)
    mv.add_argument("--due", help="YYYY-MM-DD, tomorrow, 3d, 2w, or none")
    mv.add_argument("--project")
    mv.add_argument("--by")

    ms = sub.add_parser("move-session", help="put a whole session in a folder: all its open needs, and the session itself")
    ms.add_argument("session", help="session id or a unique start of it")
    ms.add_argument("folder", help="folder id or name, or inbox")
    ms.add_argument("--set", action="append", metavar="KEY=VALUE", help="a field of that folder; repeatable")
    ms.add_argument("--note", help="a note on the session and its needs")
    ms.add_argument("--priority", choices=PRIORITIES, help="for all its needs")
    ms.add_argument("--due", help="for all its needs: YYYY-MM-DD, tomorrow, 3d, 2w, or none")
    ms.add_argument("--by")

    dl = sub.add_parser("delay", help="move needs to Delayed until a date; they come back by themselves")
    dl.add_argument("ref", nargs="+")
    dl.add_argument("--to", required=True, help="YYYY-MM-DD, tomorrow, 3d, 2w")
    dl.add_argument("--reason")
    dl.add_argument("--project")
    dl.add_argument("--by")

    ar = sub.add_parser("archive", help="move needs to Archived (kept, out of sight)")
    ar.add_argument("ref", nargs="+")
    ar.add_argument("--reason")
    ar.add_argument("--project")
    ar.add_argument("--by")

    ln = sub.add_parser("link", help="link a need to others: --depends-on (it waits for them) or --related-to")
    ln.add_argument("ref")
    ln.add_argument("--depends-on", action="append", metavar="ID|KEY")
    ln.add_argument("--related-to", action="append", metavar="ID|KEY")
    ln.add_argument("--remove", action="store_true", help="take these links out")
    ln.add_argument("--project")
    ln.add_argument("--by")

    ed = sub.add_parser("edit", help="change a need's due date, priority, title, or session")
    ed.add_argument("ref")
    ed.add_argument("--due", help="YYYY-MM-DD, tomorrow, 3d, 2w, or none")
    ed.add_argument("--priority", choices=PRIORITIES)
    ed.add_argument("--title")
    ed.add_argument("--session", help="attach the need to this session (id or a unique start of it)")
    ed.add_argument("--project")
    ed.add_argument("--by")

    fo = sub.add_parser("folder", help="list, add or edit folders")
    fo.add_argument("action", choices=("list", "add", "edit"))
    fo.add_argument("name", nargs="?", help="add: the new folder's name; edit: its id or name")
    fo.add_argument("--id", help="add: the folder id (default: from the name)")
    fo.add_argument("--rename", help="edit: a new name")
    fo.add_argument("--color", help="red, orange, yellow, green, blue, purple, gray, or a VS Code theme colour id")
    fo.add_argument("--icon", help="a codicon name, e.g. folder, rocket, beaker")
    fo.add_argument("--description")
    fo.add_argument("--field", action="append", metavar="KEY[:TYPE[:LABEL]][!]",
                    help="a field; TYPE text, date, number or choice=a|b; ! = required; repeatable")
    fo.add_argument("--no-count", dest="counts", action="store_false", default=None,
                    help="its needs do not count as waiting on you")
    fo.add_argument("--count", dest="counts", action="store_true", help="its needs count (default)")
    fo.add_argument("--until", help="a date field: its needs come back on that date")
    fo.add_argument("--depends-on", action="append", metavar="FOLDER")
    fo.add_argument("--related-to", action="append", metavar="FOLDER")

    li = sub.add_parser("list", help="the tree: projects, sessions, needs")
    li.add_argument("--folder", help="list one folder instead (id or name)")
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
    pr.add_argument("--docs-reminder", choices=("on", "off"),
                    help="off: no reminder to add docs for this project (it shows while the project has none)")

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
        "doctor": cmd_doctor, "move": cmd_move, "move-session": cmd_move_session, "link": cmd_link, "edit": cmd_edit, "folder": cmd_folder,
        "show": cmd_show, "decisions": cmd_decisions,
        "delay": lambda a, h: cmd_move(argparse.Namespace(**vars(a), folder="delayed", set=None), h),
        "archive": lambda a, h: cmd_move(argparse.Namespace(**vars(a), folder="archived", set=None, to=None), h),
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
