"""Write a small store and the view the Python side builds from it, for the extension's parity test.

Usage: python tests/parity_fixture.py DIR   (writes DIR/store/... and DIR/expected.json)
The JavaScript test (vscode/test/model.test.js) builds its own view from DIR/store and compares.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import waiting_on_you as woy  # noqa: E402


def write(base: Path) -> dict:
    os.environ.pop("WAITING_ON_YOU_SESSION", None)  # the changes below are the user's: their signals wait for the agent
    home = base / "store"
    work = base / "work"
    (work / "alpha" / "wt-1").mkdir(parents=True, exist_ok=True)
    (work / "beta").mkdir(parents=True, exist_ok=True)
    woy.save_config(home, {"projects": [{"name": "Alpha", "root": str(work / "alpha")}],
                           "folders": [{"id": "vendor", "name": "Vendor", "color": "purple"},
                                       {"id": "someday", "name": "Someday", "counts": False}]})

    def hook(event, sid, cwd, tool="claude-code", **extra):
        woy.handle_hook(dict({"hook_event_name": event, "session_id": sid, "cwd": str(cwd)}, **extra),
                        home, env={}, tool=tool)

    hook("Stop", "a-idle", work / "alpha", last_assistant_message="ok")
    hook("UserPromptSubmit", "a-busy", work / "alpha", prompt="build it")
    hook("Notification", "a-perm", work / "alpha" / "wt-1", notification_type="permission_prompt", message="Bash")
    hook("SessionEnd", "a-gone", work / "alpha")
    hook("PermissionRequest", "b-codex", work / "beta", tool="codex", tool_name="Bash", tool_input={"command": "ls"})
    hook("Stop", "b-old", work / "beta")
    old = woy.read_json(woy.session_path(home, "b-old"))
    old["updated"] = "2020-01-01T00:00:00Z"
    woy.write_json(woy.session_path(home, "b-old"), old)
    woy.add_item(home, kind="approval", title="Ship it?", session="a-busy", cwd=str(work / "alpha"))
    woy.add_item(home, kind="action", title="No session", session="", project="Alpha", cwd=str(work / "alpha"))
    alpha = str(work / "alpha")

    def need(title, **kw):
        return woy.add_item(home, kind="action", title=title, session="a-busy", cwd=alpha, **kw)[0]

    need("Urgent fix", priority="urgent")
    need("Later", folder="delayed", values={"delayed_to": "2999-01-01"})
    need("Back today", folder="delayed", values={"delayed_to": "2000-01-01", "reason": "was waiting"})
    need("Parts", folder="vendor")
    need("Maybe", folder="someday")
    woy.move_item(home, need("Finished")["id"], "done", {"note": "ok"})  # a signal for a-busy's agent
    pick = need("Drop the old table?", options=["keep", "drop"], default="keep")
    woy.resolve_item(home, pick["id"], "done", by="you")  # done with the default: a signal
    hold = need("Ship today?", options=["wait", "ship"], default="wait")
    woy.move_item(home, hold["id"], "delayed", {"delayed_to": "2999-01-01"}, by="you")  # the default for now: a signal
    woy.move_session(home, "a-idle", "delayed", {"delayed_to": "2999-01-01"})  # idle and delayed: hidden
    woy.move_session(home, "b-old", "delayed", {"delayed_to": "2000-01-01"})   # idle for long, but back: shown
    expected = woy.summarize(woy.build_view(home))
    (base / "expected.json").write_text(json.dumps(expected, indent=1), encoding="utf-8")
    return expected


if __name__ == "__main__":
    out = write(Path(sys.argv[1]))
    print(json.dumps(out))
