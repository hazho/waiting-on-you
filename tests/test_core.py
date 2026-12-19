"""Unit tests for waiting_on_you.py (standard library unittest). Run: python -m unittest discover -s tests -v"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import waiting_on_you as woy  # noqa: E402


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "store"
        self.work = Path(self.tmp.name) / "work"
        (self.work / "proj" / "wt-7").mkdir(parents=True)
        self.root = str(self.work / "proj")
        cfg = {"projects": [{"name": "Proj", "root": self.root,
                             "links": [{"pattern": r"^#(\d+)$", "url": "https://issues.example/$1"}]}]}
        woy.save_config(self.home, cfg)
        self.env = mock.patch.dict(os.environ, {"WAITING_ON_YOU_HOME": str(self.home)}, clear=False)
        self.env.start()
        os.environ.pop("WAITING_ON_YOU_SESSION", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def hook(self, event, sid="s1", cwd=None, tool="claude-code", **extra):
        payload = {"hook_event_name": event, "session_id": sid, "cwd": cwd or self.root}
        payload.update(extra)
        return woy.handle_hook(payload, self.home, env={}, tool=tool)


class PathRules(unittest.TestCase):
    def test_windows_paths(self):
        with mock.patch.object(woy, "WINDOWS", True):
            self.assertEqual(woy.clean_path("/d/Work/x/"), "d:/Work/x")
            self.assertEqual(woy.clean_path("D:\\Work\\wt-12"), "D:/Work/wt-12")
            self.assertTrue(woy.is_under("d:\\work\\WT-12", "D:/Work"))
            self.assertTrue(woy.is_under("/d/Work", "D:/Work"))
            self.assertFalse(woy.is_under("D:/Work2", "D:/Work"))
            proj = {"name": "Work", "root": "D:/Work"}
            self.assertEqual(woy.session_label(proj, "D:\\Work\\wt-12\\app"), "wt-12")
            self.assertEqual(woy.session_label(proj, "d:/work"), "main")

    def test_posix_paths_stay(self):
        with mock.patch.object(woy, "WINDOWS", False):
            self.assertEqual(woy.clean_path("/a/b/"), "/a/b")
            self.assertTrue(woy.is_under("/a/b/c", "/a/b"))
            self.assertFalse(woy.is_under("/A/b/c", "/a/b"))

    def test_find_project_deepest_root_and_fallback(self):
        cfg = {"projects": [{"name": "Outer", "root": "/w"}, {"name": "Inner", "root": "/w/inner"}]}
        with mock.patch.object(woy, "WINDOWS", False):
            self.assertEqual(woy.find_project(cfg, "/w/inner/x")["name"], "Inner")
            self.assertEqual(woy.find_project(cfg, "/w/other")["name"], "Outer")
            self.assertEqual(woy.find_project(cfg, "/elsewhere/tool")["name"], "tool")

    def test_links(self):
        proj = {"links": [{"pattern": r"^#(\d+)$", "url": "https://kb/task/$1"},
                          {"pattern": r"^(\w+) PR (\d+)$", "url": "https://gh/$1/pull/$2"},
                          {"pattern": r"^x(\d)$", "url": "https://x/$1/$5"}]}
        self.assertEqual(woy.resolve_link("#12", proj), "https://kb/task/12")
        self.assertEqual(woy.resolve_link("api PR 48", proj), "https://gh/api/pull/48")
        self.assertEqual(woy.resolve_link("https://x.y/z", None), "https://x.y/z")
        self.assertEqual(woy.resolve_link("x3", proj), "https://x/3/")  # a missing group is empty, no crash
        self.assertIsNone(woy.resolve_link("docs/x.md:3", proj))

    def test_first_line_skips_tags(self):
        self.assertEqual(woy.first_line("<command-name>/x</command-name>\n\n  start the day\nmore"), "start the day")


class Hooks(StoreCase):
    def test_session_lifecycle(self):
        env_file = Path(self.tmp.name) / "envfile"
        s = woy.handle_hook({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": self.root,
                             "source": "startup", "transcript_path": "/nope.jsonl"},
                            self.home, env={"CLAUDE_ENV_FILE": str(env_file)})
        self.assertEqual((s["project"], s["label"], s["state"], s["tool"]), ("Proj", "main", "waiting", "claude-code"))
        self.assertIn("export WAITING_ON_YOU_SESSION='s1'", env_file.read_text())

        s = self.hook("UserPromptSubmit", prompt="start the day\nplease")
        self.assertEqual((s["state"], s["title"]), ("working", "start the day"))
        s = self.hook("UserPromptSubmit", prompt="second prompt")
        self.assertEqual(s["title"], "start the day")

        s = self.hook("Notification", notification_type="permission_prompt",
                      message="Claude needs your permission to use Bash")
        self.assertEqual(s["state"], "permission")
        self.assertIn("permission", s["permission"])
        s = self.hook("Notification", notification_type="idle_prompt", message="Claude is waiting for your input")
        self.assertEqual(s["state"], "permission")  # idle notices change nothing

        s = self.hook("Stop", last_assistant_message="Seven things wait on you.")
        self.assertEqual((s["state"], s["last_message"]), ("waiting", "Seven things wait on you."))
        self.assertNotIn("permission", s)

        s = self.hook("SessionEnd", reason="exit")
        self.assertEqual((s["state"], s["end_reason"]), ("closed", "exit"))
        self.assertIsNone(self.hook("PreToolUse"))

    def test_codex_events(self):
        s = self.hook("SessionStart", sid="cx", tool="codex", source="startup")
        self.assertEqual(s["tool"], "codex")
        self.hook("UserPromptSubmit", sid="cx", tool="codex", prompt="fix the build", turn_id="t1")
        s = self.hook("PermissionRequest", sid="cx", tool="codex", tool_name="Bash",
                      tool_input={"command": "rm -rf build", "description": None})
        self.assertEqual((s["state"], s["permission"]), ("permission", "Bash: rm -rf build"))
        s = self.hook("PermissionRequest", sid="cx", tool="codex", tool_name="apply_patch",
                      tool_input={"description": "Edit 2 files"})
        self.assertEqual(s["permission"], "apply_patch: Edit 2 files")
        s = self.hook("Interrupt", sid="cx", tool="codex")
        self.assertEqual(s["state"], "waiting")
        self.assertNotIn("permission", s)
        s = self.hook("Stop", sid="cx", tool="codex", last_assistant_message="Done.")
        self.assertEqual((s["state"], s["last_message"], s["tool"]), ("waiting", "Done.", "codex"))

    def test_worktree_label(self):
        s = self.hook("SessionStart", sid="c1", cwd=str(self.work / "proj" / "wt-7"))
        self.assertEqual((s["project"], s["label"]), ("Proj", "wt-7"))

    def test_resumed_in_another_folder(self):
        moved = self.work / "moved-proj"
        moved.mkdir()
        self.hook("SessionStart", sid="r1", source="startup")
        need = woy.add_item(self.home, kind="action", title="Keep my project", session="r1", cwd=self.root)[0]
        # a prompt from a folder the agent moved to with cd changes nothing
        s = self.hook("UserPromptSubmit", sid="r1", cwd=str(self.work), prompt="go")
        self.assertEqual((s["project"], s["cwd"], s["label"]), ("Proj", woy.clean_path(self.root), "main"))
        # resumed in another folder: the session takes that folder's project, root, cwd and label
        s = self.hook("SessionStart", sid="r1", source="resume", cwd=str(moved))
        self.assertEqual((s["project"], s["root"], s["cwd"], s["label"]),
                         ("moved-proj", woy.clean_path(str(moved)), woy.clean_path(str(moved)), "main"))
        self.assertIn("resumed in", s["history"][-1]["what"])
        self.assertIn("was Proj", s["history"][-1]["what"])
        self.assertEqual(woy.find_item(self.home, need["id"])["project"], "Proj")  # needs keep their project
        # resumed in a worktree of the first project: back to Proj, labelled by the worktree
        s = self.hook("SessionStart", sid="r1", source="resume", cwd=str(self.work / "proj" / "wt-7"))
        self.assertEqual((s["project"], s["label"]), ("Proj", "wt-7"))
        self.assertEqual(len(s["history"]), 2)
        s = self.hook("SessionStart", sid="r1", source="resume", cwd=str(self.work / "proj" / "wt-7"))
        self.assertEqual(len(s["history"]), 2)  # same folder: nothing to change

    def test_compact_keeps_state(self):
        self.hook("UserPromptSubmit", prompt="go")
        s = self.hook("SessionStart", source="compact")
        self.assertEqual(s["state"], "working")

    def test_stop_reads_transcript_tail(self):
        tr = Path(self.tmp.name) / "t.jsonl"
        rows = [{"type": "user", "message": {"content": "hi"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "first"}]}},
                {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "the last words"}]}},
                {"type": "system"}]
        tr.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n[1]\n", encoding="utf-8")
        s = self.hook("Stop", transcript_path=str(tr))
        self.assertEqual(s["last_message"], "the last words")

    def test_stale_permission_reads_as_working(self):
        tr = Path(self.tmp.name) / "t.jsonl"
        tr.write_text("{}\n")
        s = self.hook("Notification", notification_type="permission_prompt", message="perm",
                      transcript_path=str(tr))
        self.assertEqual(woy.effective_state(s), "permission")
        later = time.time() + 60
        os.utime(tr, (later, later))
        self.assertEqual(woy.effective_state(s), "working")

    def test_cli_hook_never_fails(self):
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"{not json"))):
            self.assertEqual(woy.main(["hook"]), 0)
        self.assertIn("JSONDecodeError", (self.home / "hook-errors.log").read_text())
        with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b""))):
            self.assertEqual(woy.main(["hook"]), 0)
        payload = json.dumps({"hook_event_name": "Stop", "session_id": "argv", "cwd": self.root,
                              "last_assistant_message": "from argv"})
        self.assertEqual(woy.main(["hook", "--tool", "codex", payload]), 0)
        self.assertEqual(woy.find_session(self.home, "argv")["tool"], "codex")


class Items(StoreCase):
    def test_add_upsert_resolve_reopen(self):
        self.hook("UserPromptSubmit", prompt="work")
        item, created = woy.add_item(self.home, kind="approval", title="Yes on   4 changes", refs=["#12"],
                                     key="12-approval", cwd=self.root)
        self.assertTrue(created)
        self.assertEqual((item["session"], item["project"], item["title"]), ("s1", "Proj", "Yes on 4 changes"))
        again, created = woy.add_item(self.home, kind="approval", title="Yes on 5 changes",
                                      key="12-approval", cwd=self.root)
        self.assertFalse(created)
        self.assertEqual(again["id"], item["id"])
        self.assertEqual(len(woy.load_items(self.home)), 1)
        self.assertEqual(again["refs"], ["#12"])  # kept when not given again

        done = woy.resolve_item(self.home, "12-approval", note="yes")
        self.assertEqual((done["status"], done["note"]), ("done", "yes"))
        self.assertEqual(woy.load_items(self.home), [])
        self.assertEqual(len(woy.load_items(self.home, "resolved")), 1)
        with self.assertRaises(LookupError):
            woy.resolve_item(self.home, "12-approval")

        back = woy.reopen_item(self.home, item["id"])
        self.assertEqual(back["status"], "open")
        self.assertEqual(len(woy.load_items(self.home)), 1)
        self.assertEqual(woy.load_items(self.home, "resolved"), [])

        fresh, created = woy.add_item(self.home, kind="decision", title="Other", cwd=self.root)
        woy.resolve_item(self.home, fresh["id"], status="dismissed")
        self.assertEqual(woy.find_item(self.home, fresh["id"], "resolved")["status"], "dismissed")

    def test_add_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            woy.add_item(self.home, kind="wish", title="x")
        with self.assertRaises(ValueError):
            woy.add_item(self.home, kind="action", title="   ")

    def test_session_from_env_then_guess(self):
        self.hook("Stop", sid="idle", last_assistant_message="x")
        self.hook("UserPromptSubmit", sid="busy", prompt="go")
        wt = str(self.work / "proj" / "wt-7")
        self.hook("UserPromptSubmit", sid="wt", cwd=wt, prompt="go")
        self.assertEqual(woy.guess_session(self.home, self.root), "busy")
        self.assertEqual(woy.guess_session(self.home, wt + "/sub"), "wt")
        with mock.patch.dict(os.environ, {"WAITING_ON_YOU_SESSION": "idle"}):
            item, _ = woy.add_item(self.home, kind="answer", title="Q?", cwd=self.root)
        self.assertEqual(item["session"], "idle")
        self.hook("SessionEnd", sid="busy")
        self.assertEqual(woy.guess_session(self.home, self.root), "idle")

    def test_no_session_and_unknown_project(self):
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        item, _ = woy.add_item(self.home, kind="action", title="Put the key on the server", cwd=str(other))
        self.assertEqual((item["session"], item["project"]), ("", "elsewhere"))

    def test_find_session_by_prefix(self):
        self.hook("Stop", sid="abc123")
        self.hook("Stop", sid="abd456")
        self.assertEqual(woy.find_session(self.home, "abc")["id"], "abc123")
        with self.assertRaises(LookupError):
            woy.find_session(self.home, "ab")
        with self.assertRaises(LookupError):
            woy.find_session(self.home, "zz")

    def test_attach_a_need_to_a_session(self):
        self.hook("Stop", sid="abc123")
        item, _ = woy.add_item(self.home, kind="answer", title="Which port?", session="", project="Proj", cwd=self.root)
        self.assertEqual(item["session"], "")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(woy.main(["edit", item["id"], "--session", "abc"]), 0)
        self.assertEqual(woy.find_item(self.home, item["id"])["session"], "abc123")
        with self.assertRaises(LookupError):
            woy.edit_item(self.home, item["id"], session="zz")
        view = woy.build_view(self.home)
        entry = next(e for p in view["projects"] for e in p["sessions"] if e["session"].get("id") == "abc123")
        self.assertEqual([i["id"] for i in entry["items"]], [item["id"]])


class View(StoreCase):
    def test_visibility_and_counts(self):
        self.hook("Stop", sid="idle", last_assistant_message="done for now")
        self.hook("UserPromptSubmit", sid="busy", prompt="go")
        self.hook("Notification", sid="perm", notification_type="permission_prompt", message="Bash(ssh x)")
        self.hook("SessionEnd", sid="gone")
        woy.add_item(self.home, kind="approval", title="Yes?", session="busy", cwd=self.root)
        woy.add_item(self.home, kind="action", title="Orphan", session="missing", cwd=self.root)
        view = woy.build_view(self.home)
        self.assertEqual(view["count"], 3)  # 2 items + 1 permission
        proj = view["projects"][0]
        order = [(e["session"].get("id"), e["state"]) for e in proj["sessions"]]
        self.assertEqual(order[0], ("perm", "permission"))
        ids = [i for i, _ in order]
        self.assertIn("idle", ids)  # recent idle shows but does not count
        self.assertIn("busy", ids)  # has an item
        self.assertIn("", ids)  # orphan group
        self.assertNotIn("gone", ids)
        self.assertIn("gone", [e["session"].get("id") for e in woy.build_view(self.home, show_all=True)
                               ["projects"][0]["sessions"]])

        old = woy.read_json(woy.session_path(self.home, "idle"))
        old["updated"] = "2020-01-01T00:00:00Z"
        woy.write_json(woy.session_path(self.home, "idle"), old)
        ids = [e["session"].get("id") for e in woy.build_view(self.home)["projects"][0]["sessions"]]
        self.assertNotIn("idle", ids)

        text = woy.render_text(woy.build_view(self.home))
        self.assertIn("Waiting On You: 3 waiting", text)
        self.assertIn("PERMISSION", text)
        md = woy.render_markdown(woy.build_view(self.home), woy.load_config(self.home))
        self.assertIn("vscode://anthropic.claude-code/open?session=perm", md)

    def test_codex_session_has_no_vscode_link(self):
        self.hook("PermissionRequest", sid="cx", tool="codex", tool_name="Bash", tool_input={"command": "ls"})
        md = woy.render_markdown(woy.build_view(self.home), woy.load_config(self.home))
        self.assertNotIn("session=cx", md)
        self.assertIn("Bash: ls", md)

    def test_watch_signature_and_keys(self):
        sig = woy.store_signature(self.home)
        self.hook("Notification", sid="p", notification_type="permission_prompt", message="perm")
        self.assertNotEqual(sig, woy.store_signature(self.home))
        keys = woy.waiting_keys(woy.build_view(self.home))
        self.assertEqual(len(keys), 1)
        item, _ = woy.add_item(self.home, kind="review", title="Read it", session="p", cwd=self.root)
        self.assertIn(f"item:{item['id']}", woy.waiting_keys(woy.build_view(self.home)))

    def test_cli_round_trip(self):
        self.hook("UserPromptSubmit", prompt="go")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["add", "--kind", "review", "--title", "Read PR 48",
                                       "--ref", "#24", "--key", "pr48", "--session", "s1"]), 0)
            self.assertEqual(woy.main(["count"]), 0)
            self.assertEqual(woy.main(["list", "--json"]), 0)
            self.assertEqual(woy.main(["md"]), 0)
            self.assertEqual(woy.main(["label", "Main window", "--session", "s1"]), 0)
            self.assertEqual(woy.main(["open", "s1", "--print"]), 0)
            self.assertEqual(woy.main(["done", "pr48", "--note", "read"]), 0)
            self.assertEqual(woy.main(["project", "add", "Two", "/tmp/two", "--doc", "Plans=plans/*.md",
                                       "--link", r"^#(\d+)$=>https://x/$1"]), 0)
        text = out.getvalue()
        self.assertIn("added", text)
        self.assertIn("\n1\n", text)
        self.assertIn("claude --resume s1", text)
        md = (self.home / "INBOX.md").read_text(encoding="utf-8")
        self.assertIn("[#24](https://issues.example/24)", md)
        self.assertIn("done", text)
        cfg = woy.load_config(self.home)
        two = [p for p in cfg["projects"] if p["name"] == "Two"][0]
        self.assertEqual(two["docs"], {"Plans": "plans/*.md"})
        self.assertEqual(woy.read_json(woy.session_path(self.home, "s1"))["title"], "Main window")
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["done", "nothing-like-this"]), 1)


class Setup(StoreCase):
    def settings_file(self, data=None, name="settings.json"):
        path = Path(self.tmp.name) / "agent" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if data is not None:
            path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_claude_merge_keeps_other_hooks_and_backs_up(self):
        other = {"type": "command", "command": "echo other"}
        path = self.settings_file({"model": "x", "hooks": {"Stop": [{"hooks": [other]}],
                                                           "PreToolUse": [{"matcher": "Bash", "hooks": [other]}]}})
        msg = woy.setup_tool(self.home, "claude-code", settings_file=path, python="/usr/bin/python3")
        self.assertIn("5 events connected", msg)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "x")
        self.assertEqual(woy.connected_events(data, "claude-code"), list(woy.HOOK_EVENTS["claude-code"]))
        stop_cmds = [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]
        self.assertIn("echo other", stop_cmds)
        ours = [c for c in stop_cmds if woy.is_our_hook(c)][0]
        script = self.home / "bin" / "waiting_on_you.py"
        self.assertEqual(ours, f'"/usr/bin/python3" -I "{woy.clean_path(str(script))}" hook || true')
        self.assertTrue(script.exists())
        self.assertEqual(len(list(path.parent.glob("settings.json.bak-waiting-on-you-*"))), 1)

        # a second run changes nothing and makes no second copy of our hook
        self.assertIn("nothing to change", woy.setup_tool(self.home, "claude-code", settings_file=path,
                                                          python="/usr/bin/python3"))
        # a new Python path replaces ours in place
        woy.setup_tool(self.home, "claude-code", settings_file=path, python="/opt/py")
        data = json.loads(path.read_text(encoding="utf-8"))
        cmds = [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]
        self.assertEqual(sum(woy.is_our_hook(c) for c in cmds), 1)
        self.assertTrue(any(c.startswith('"/opt/py"') for c in cmds))

        woy.setup_tool(self.home, "claude-code", settings_file=path, remove=True)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(woy.connected_events(data, "claude-code"), [])
        self.assertEqual(data["hooks"]["Stop"], [{"hooks": [other]}])
        self.assertNotIn("SessionStart", data["hooks"])
        self.assertEqual(data["hooks"]["PreToolUse"], [{"matcher": "Bash", "hooks": [other]}])

    def test_codex_new_file_and_dry_run(self):
        path = self.settings_file(name="hooks.json")
        msg = woy.setup_tool(self.home, "codex", settings_file=path, python="py", dry_run=True)
        self.assertIn("would change 6 events", msg)
        self.assertFalse(path.exists())
        with mock.patch.object(woy, "WINDOWS", True):
            woy.setup_tool(self.home, "codex", settings_file=path, python="C:\\Py\\python.exe")
        data = json.loads(path.read_text(encoding="utf-8"))
        end = data["hooks"]["SessionEnd"][0]["hooks"][0]
        self.assertEqual(end["timeout"], 3)
        self.assertIn("--tool codex || true", end["command"])
        self.assertTrue(end["commandWindows"].startswith('"C:/Py/python.exe" -I'))
        self.assertFalse(end["commandWindows"].endswith("|| true"))
        self.assertEqual(data["hooks"]["Stop"][0]["hooks"][0]["timeout"], 5)

    def test_bad_settings_file(self):
        path = self.settings_file()
        path.write_text("[1, 2]", encoding="utf-8")
        with self.assertRaises(ValueError):
            woy.setup_tool(self.home, "claude-code", settings_file=path, python="p")

    def test_doctor_runs(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(Path(self.tmp.name) / "c"),
                                          "CODEX_HOME": str(Path(self.tmp.name) / "x")}):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(woy.main(["doctor"]), 0)
        self.assertIn("claude-code: not connected", out.getvalue())
        self.assertIn("codex: not connected", out.getvalue())


class Folders(StoreCase):
    def need(self, title, **kw):
        kw.setdefault("cwd", self.root)
        kw.setdefault("session", "s1")
        return woy.add_item(self.home, kind=kw.pop("kind", "action"), title=title, **kw)[0]

    def setUp(self):
        super().setUp()
        self.hook("UserPromptSubmit", prompt="go")

    def test_builtins_and_overrides(self):
        cfg = {"folders": [{"id": "delayed", "name": "Later", "color": "orange", "counts": True,
                            "fields": [{"key": "who", "type": "text"}]},
                           {"id": "vendor", "name": "Waiting for vendor", "color": "purple"}]}
        folders = woy.load_folders(cfg)
        self.assertEqual([f["id"] for f in folders], ["delayed", "done", "archived", "vendor"])
        delayed = folders[0]
        self.assertEqual((delayed["name"], delayed["color"], delayed["counts"]), ("Later", "orange", False))
        self.assertEqual([f["key"] for f in delayed["fields"]], ["delayed_to", "reason", "who"])
        self.assertTrue(folders[3]["counts"])
        self.assertEqual(woy.find_folder(folders, "waiting FOR vendor")["id"], "vendor")

    def test_dates(self):
        self.assertEqual(woy.parse_date("tomorrow", "2026-12-31"), "2027-01-01")
        self.assertEqual(woy.parse_date("3d", "2026-12-30"), "2027-01-02")
        self.assertEqual(woy.parse_date("2w", "2026-12-01"), "2026-12-15")
        self.assertEqual(woy.parse_date("2026-02-03"), "2026-02-03")
        with self.assertRaises(ValueError):
            woy.parse_date("next friday")

    def test_delay_hides_until_the_date(self):
        a = self.need("Later one")
        b = self.need("Back already")
        with self.assertRaises(ValueError):
            woy.move_item(self.home, a["id"], "delayed")  # Delayed to is required
        woy.move_item(self.home, a["id"], "Delayed", {"delayed_to": "2999-01-01", "reason": "after the release"})
        woy.move_item(self.home, b["id"], "delayed", {"delayed_to": "2000-01-01"})
        view = woy.build_view(self.home)
        ids = [i["id"] for p in view["projects"] for e in p["sessions"] for i in e["items"]]
        self.assertEqual(ids, [b["id"]])
        self.assertEqual(view["count"], 1)
        back = [i for p in view["projects"] for e in p["sessions"] for i in e["items"]][0]
        self.assertTrue(back["_flags"]["back"])
        delayed = next(f for f in view["folders"] if f["id"] == "delayed")
        self.assertEqual((delayed["count"], delayed["back"]), (2, 1))
        stored = woy.find_item(self.home, a["id"])
        self.assertEqual(stored["fields"]["delayed"], {"delayed_to": "2999-01-01", "reason": "after the release"})
        self.assertIn("moved to Delayed", stored["history"][-1]["what"])

    def test_done_archived_and_back_to_inbox(self):
        a = self.need("Finish it")
        woy.move_item(self.home, a["id"], "done", {"note": "shipped"})
        self.assertEqual(woy.load_items(self.home), [])
        resolved = woy.find_item(self.home, a["id"], "resolved")
        self.assertEqual((resolved["status"], resolved["folder"], resolved["note"]), ("done", "done", "shipped"))
        woy.move_item(self.home, a["id"], "archived", {"reason": "old"})
        self.assertEqual(woy.find_item(self.home, a["id"], "resolved")["status"], "archived")
        woy.move_item(self.home, a["id"], "inbox")
        back = woy.find_item(self.home, a["id"])
        self.assertEqual((back["status"], back["folder"]), ("open", ""))
        # resolve_item and reopen_item keep the folder in step
        woy.resolve_item(self.home, a["id"], status="dismissed")
        self.assertEqual(woy.find_item(self.home, a["id"], "resolved")["folder"], "archived")
        woy.reopen_item(self.home, a["id"])
        self.assertEqual(woy.find_item(self.home, a["id"])["folder"], "")
        _, items = woy.folder_items(self.home, "done")
        self.assertEqual(items, [])

    def test_custom_folder_fields_and_counting(self):
        woy.save_folder(self.home, "vendor", create=True, name="Waiting for vendor", color="purple",
                        fields=[woy.parse_field_spec("eta:date:ETA!"), woy.parse_field_spec("size:choice=s|m|l"),
                                woy.parse_field_spec("cost:number")])
        woy.save_folder(self.home, "someday", create=True, name="Someday", counts=False)
        with self.assertRaises(ValueError):
            woy.save_folder(self.home, "vendor", create=True, name="again")
        a = self.need("Parts")
        with self.assertRaises(ValueError):
            woy.move_item(self.home, a["id"], "vendor", {"size": "xl", "eta": "3d"})
        woy.move_item(self.home, a["id"], "vendor", {"size": "m", "eta": "2026-12-20", "cost": "12.5"})
        stored = woy.find_item(self.home, a["id"])
        self.assertEqual(stored["fields"]["vendor"], {"size": "m", "eta": "2026-12-20", "cost": 12.5})
        b = self.need("Maybe later")
        woy.move_item(self.home, b["id"], "someday")
        view = woy.build_view(self.home)
        ids = [i["id"] for p in view["projects"] for e in p["sessions"] for i in e["items"]]
        self.assertEqual(ids, [a["id"]])  # vendor counts, someday does not
        self.assertEqual(view["count"], 1)
        with self.assertRaises(ValueError):
            woy.parse_field_spec("bad key:text")
        with self.assertRaises(ValueError):
            woy.save_folder(self.home, "someday", create=False, until="nope")

    def test_links_priority_due(self):
        a = self.need("Deploy", key="deploy")
        b = self.need("Write notes", depends_on=["deploy"], related_to=["x"], priority="high", due="2000-01-01")
        c = self.need("Urgent fix", priority="urgent")
        view = woy.build_view(self.home)
        items = [i for p in view["projects"] for e in p["sessions"] for i in e["items"]]
        self.assertEqual([i["id"] for i in items], [c["id"], b["id"], a["id"]])  # urgent, high, normal
        flags = items[1]["_flags"]
        self.assertEqual((flags["blocked_by"], flags["overdue"]), ([a["id"]], True))
        woy.resolve_item(self.home, "deploy")
        view = woy.build_view(self.home)
        flags = [i for p in view["projects"] for e in p["sessions"] for i in e["items"] if i["id"] == b["id"]][0]["_flags"]
        self.assertEqual(flags["blocked_by"], [])  # the dependency is done
        woy.link_item(self.home, b["id"], related_to=["x"], remove=True)
        woy.link_item(self.home, b["id"], depends_on=[b["id"]])  # never on itself
        stored = woy.find_item(self.home, b["id"])
        self.assertEqual((stored["related_to"], stored["depends_on"]), ([], ["deploy"]))
        woy.edit_item(self.home, b["id"], due="none", priority="low", title="  Write   notes  ")
        stored = woy.find_item(self.home, b["id"])
        self.assertEqual((stored["due"], stored["priority"], stored["title"]), ("", "low", "Write notes"))
        with self.assertRaises(ValueError):
            woy.add_item(self.home, kind="action", title="x", priority="soon", cwd=self.root)

    def test_cli(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["add", "--kind", "decision", "--title", "Pick a vendor", "--key", "pick",
                                       "--session", "s1", "--priority", "high", "--due", "2999-01-01"]), 0)
            self.assertEqual(woy.main(["folder", "add", "Waiting for vendor", "--color", "purple",
                                       "--field", "eta:date:ETA!", "--depends-on", "delayed"]), 0)
            self.assertEqual(woy.main(["move", "pick", "waiting-for-vendor", "--set", "eta=2026-12-20"]), 0)
            self.assertEqual(woy.main(["folder", "edit", "waiting-for-vendor", "--rename", "Vendor", "--no-count"]), 0)
            self.assertEqual(woy.main(["delay", "pick", "--to", "2999-01-01", "--reason", "holiday"]), 0)
            self.assertEqual(woy.main(["folder", "list"]), 0)
            self.assertEqual(woy.main(["list", "--folder", "delayed"]), 0)
            self.assertEqual(woy.main(["link", "pick", "--related-to", "other"]), 0)
            self.assertEqual(woy.main(["edit", "pick", "--priority", "urgent"]), 0)
            self.assertEqual(woy.main(["archive", "pick", "--reason", "not needed"]), 0)
            self.assertEqual(woy.main(["list"]), 0)
        text = out.getvalue()
        self.assertIn("pick", text)
        self.assertIn("folder waiting-for-vendor: Vendor", text)
        self.assertIn("delayed_to=2999-01-01, reason=holiday", text)
        self.assertIn("vendor", text.lower())
        self.assertIn("Archived 1", text)
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["move", "pick", "nowhere"]), 1)
            self.assertEqual(woy.main(["delay", "nothing", "--to", "tomorrow"]), 1)


class ReviewFixes(StoreCase):
    def test_unreadable_config_is_never_overwritten(self):
        cfg = self.home / "config.json"
        cfg.write_text('{"projects": [],}', encoding="utf-8")
        with self.assertRaises(ValueError):
            woy.save_folder(self.home, "x", create=True, name="X")
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["project", "add", "P", "/p"]), 1)
            self.assertEqual(woy.main(["folder", "add", "X"]), 1)
        self.assertEqual(cfg.read_text(encoding="utf-8"), '{"projects": [],}')
        self.assertEqual(woy.load_config(self.home)["projects"], [])  # readers still work

    def test_stale_folder_does_not_hide_a_need(self):
        self.hook("UserPromptSubmit", prompt="go")
        item, _ = woy.add_item(self.home, kind="action", title="Reopened by 0.1.0", session="s1", cwd=self.root)
        stored = woy.find_item(self.home, item["id"])
        stored["folder"] = "done"  # what an older version leaves after reopening
        woy.write_json(woy.item_path(self.home, "open", item["id"]), stored)
        view = woy.build_view(self.home)
        self.assertIn(item["id"], [i["id"] for p in view["projects"] for e in p["sessions"] for i in e["items"]])
        self.assertEqual(next(f for f in view["folders"] if f["id"] == "done")["count"], 0)
        self.assertEqual(woy.folder_of({"status": "done", "folder": "vendor"}), "done")
        self.assertEqual(woy.folder_of({"status": "dismissed"}), "archived")

    def test_add_with_folder_checks_first(self):
        with self.assertRaises(ValueError):
            woy.add_item(self.home, kind="action", title="T", folder="delayed", cwd=self.root)
        with self.assertRaises(LookupError):
            woy.add_item(self.home, kind="action", title="T", folder="nowhere", cwd=self.root)
        self.assertEqual(woy.load_items(self.home), [])

    def test_numbers_dates_labels_lookup_fields(self):
        num = {"key": "n", "type": "number"}
        for bad in ("inf", "nan", "1e400", "0x10", "1_000", "Infinity"):
            with self.assertRaises(ValueError):
                woy.parse_field(num, bad)
        self.assertEqual((woy.parse_field(num, "12.5"), woy.parse_field(num, "1e3")), (12.5, 1000))
        for bad in ("20261216", "99999999w"):
            with self.assertRaises(ValueError):
                woy.parse_date(bad)
        self.assertEqual(woy.parse_field_spec("myKey")["label"], "MyKey")
        folders = woy.load_folders({"folders": [{"id": "later", "name": "someday"},
                                                {"id": "someday", "name": "Someday", "fields": {"key": "x"}, "counts": None}]})
        someday = woy.find_folder(folders, "someday")
        self.assertEqual((someday["id"], someday["fields"]), ("someday", []))
        self.assertEqual(woy.item_state({"folder": "someday", "status": "open"}, {f["id"]: f for f in folders}, "2026-01-01"),
                         (True, False))  # counts: null counts, as in JavaScript

class DocsReminder(StoreCase):
    def test_reminder_for_projects_without_docs(self):
        other = Path(self.tmp.name) / "blog"
        other.mkdir()
        self.hook("Stop", sid="p1")                       # Proj: configured, no docs
        self.hook("Stop", sid="b1", cwd=str(other))       # blog: not configured
        view = woy.build_view(self.home)
        reminders = {p["name"]: [r["id"] for r in p["reminders"]] for p in view["projects"]}
        self.assertEqual(reminders, {"Proj": ["docs:Proj"], "blog": ["docs:blog"]})
        self.assertEqual(view["count"], 0)  # a reminder does not count
        self.assertIn("[tip] Add project docs for blog", woy.render_text(view))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["project", "add", "Proj", self.root, "--doc", "Plans=plans/*.md"]), 0)
            self.assertEqual(woy.main(["project", "add", "blog", str(other), "--docs-reminder", "off"]), 0)
        view = woy.build_view(self.home)
        self.assertEqual({p["name"]: p["reminders"] for p in view["projects"]}, {"Proj": [], "blog": []})
        self.assertIs(next(c for c in woy.load_config(self.home)["projects"] if c["name"] == "blog")["docs_reminder"], False)

class SessionFolders(StoreCase):
    def need(self, title, sid="s1"):
        return woy.add_item(self.home, kind="action", title=title, session=sid, cwd=self.root)[0]

    def entries(self, view):
        return {e["session"].get("id"): e for p in view["projects"] for e in p["sessions"]}

    def age(self, sid):
        path = woy.session_path(self.home, sid)
        old = woy.read_json(path)
        old["updated"] = "2020-01-01T00:00:00Z"
        woy.write_json(path, old)

    def test_move_session_moves_its_needs(self):
        self.hook("Stop", sid="s1")
        self.hook("Stop", sid="s2")
        a, b, c = self.need("One"), self.need("Two"), self.need("Other", sid="s2")
        record, moved = woy.move_session(self.home, "s1", "Delayed", {"delayed_to": "2999-01-01"}, note="after the trip",
                                         priority="high", due="2999-02-01")
        self.assertEqual(sorted(moved), sorted([a["id"], b["id"]]))
        self.assertEqual((record["folder"], record["note"]), ("delayed", "after the trip"))
        for ref in moved:
            it = woy.find_item(self.home, ref)
            self.assertEqual((it["folder"], it["fields"]["delayed"]["delayed_to"], it["priority"], it["due"], it["note"]),
                             ("delayed", "2999-01-01", "high", "2999-02-01", "after the trip"))
        self.assertEqual(woy.find_item(self.home, c["id"])["folder"], "")
        view = woy.build_view(self.home)
        self.assertNotIn("s1", self.entries(view))  # idle and its needs delayed: out of the list
        self.assertIn("s2", self.entries(view))
        delayed = next(f for f in view["folders"] if f["id"] == "delayed")
        self.assertEqual((delayed["count"], delayed["back"], delayed["sessions"]), (2, 0, 1))
        self.assertEqual(woy.summarize(view)["folders"]["delayed"], [2, 0, 1])
        _, moved = woy.move_session(self.home, "s1", "inbox")  # out of the folder: its needs are in the inbox again
        self.assertEqual({woy.find_item(self.home, r)["folder"] for r in moved}, {""})
        self.assertEqual(woy.load_session_folders(self.home)["s1"]["folder"], "")
        self.assertIn("s1", self.entries(woy.build_view(self.home)))

    def test_idle_session_comes_back(self):
        self.hook("Stop", sid="s3")
        woy.move_session(self.home, "s3", "delayed", {"delayed_to": "2999-01-01"})
        self.assertNotIn("s3", self.entries(woy.build_view(self.home)))  # recent, but delayed
        woy.move_session(self.home, "s3", "delayed", {"delayed_to": "2000-01-01"})
        self.age("s3")
        view = woy.build_view(self.home)
        entry = self.entries(view)["s3"]  # back, though idle for long
        self.assertEqual((entry["folder"], entry["back"]), ("delayed", True))
        self.assertEqual(view["count"], 0)  # shown, not counted
        self.assertIn("(back from delayed)", woy.render_text(view))
        self.assertEqual(woy.summarize(view)["projects"][0]["sessions"][0]["back"], True)
        woy.move_session(self.home, "s3", "inbox")
        self.assertNotIn("s3", self.entries(woy.build_view(self.home)))  # out of the folder and idle for long

    def test_checks_before_writing_and_cli(self):
        self.hook("Stop", sid="s2")
        c = self.need("Other", sid="s2")
        with self.assertRaises(ValueError):
            woy.move_session(self.home, "s2", "delayed")  # Delayed to is required
        with self.assertRaises(ValueError):
            woy.move_session(self.home, "s2", "archived", due="someday")
        with self.assertRaises(LookupError):
            woy.move_session(self.home, "s2", "nowhere")
        self.assertEqual(woy.find_item(self.home, c["id"])["folder"], "")
        self.assertEqual(woy.load_session_folders(self.home), {})
        woy.move_session(self.home, "s2", "done", {"note": "all done"})
        self.assertEqual(woy.load_items(self.home), [])  # Done resolves the needs
        self.assertEqual(woy.find_item(self.home, c["id"], "resolved")["status"], "done")
        self.assertNotIn("s2", self.entries(woy.build_view(self.home)))  # idle, in Done
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["move-session", "s2", "archived", "--note", "old"]), 0)
            self.assertEqual(woy.main(["list", "--folder", "archived"]), 0)
            self.assertEqual(woy.main(["folder", "list"]), 0)
            self.assertEqual(woy.main(["move", c["id"], "inbox", "--note", "back", "--priority", "low"]), 0)
        text = out.getvalue()
        self.assertIn("session s2 -> archived (0 needs moved)", text)
        self.assertIn("[session]", text)
        self.assertIn("0 needs, 1 session", text)
        moved = woy.find_item(self.home, c["id"])
        self.assertEqual((moved["note"], moved["priority"]), ("back", "low"))


class ReviewFixes030(StoreCase):
    """Fixes from the 0.3.0 review (issue #20)."""

    def test_move_checks_the_due_date_first(self):
        self.hook("Stop", sid="s1")
        a = woy.add_item(self.home, kind="action", title="A", session="s1", cwd=self.root)[0]
        b = woy.add_item(self.home, kind="action", title="B", session="s1", cwd=self.root)[0]
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["move", a["id"], b["id"], "archived", "--due", "2026-13-01"]), 1)
        self.assertEqual([woy.find_item(self.home, r)["status"] for r in (a["id"], b["id"])], ["open", "open"])

    def test_key_after_a_resume_in_another_project(self):
        moved = self.work / "moved-proj"
        moved.mkdir()
        self.hook("SessionStart", sid="r1", source="startup")
        first, _ = woy.add_item(self.home, kind="approval", title="Deploy?", key="deploy-ok", session="r1", cwd=self.root)
        self.hook("SessionStart", sid="r1", source="resume", cwd=str(moved))
        again, created = woy.add_item(self.home, kind="approval", title="Deploy now?", key="deploy-ok", session="r1",
                                      cwd=str(moved))
        self.assertFalse(created)
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(len(woy.load_items(self.home)), 1)

    def test_broken_projects_in_config(self):
        env_file = Path(self.tmp.name) / "envfile"
        self.hook("SessionStart", sid="r2", source="startup")
        cfg = self.home / "config.json"
        cfg.write_text(json.dumps({"projects": [None, "x", {"name": "Proj", "root": self.root}]}), encoding="utf-8")
        s = woy.handle_hook({"hook_event_name": "SessionStart", "session_id": "r2", "source": "resume",
                             "cwd": str(self.work / "proj" / "wt-7")}, self.home, env={"CLAUDE_ENV_FILE": str(env_file)})
        self.assertEqual((s["project"], s["label"]), ("Proj", "wt-7"))
        self.assertIn("WAITING_ON_YOU_SESSION='r2'", env_file.read_text())
        self.assertEqual([p["name"] for p in woy.build_view(self.home)["projects"]], ["Proj"])
        cfg.write_text('{"projects": null}', encoding="utf-8")
        self.assertEqual(woy.build_view(self.home)["projects"][0]["name"], "Proj")  # read as empty, no crash
        cfg.write_text('{"projects": {"a": 1}}', encoding="utf-8")
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["project", "add", "X", self.root]), 1)  # a writer never replaces it
        self.assertEqual(cfg.read_text(encoding="utf-8"), '{"projects": {"a": 1}}')

    def test_a_failed_move_to_the_new_project_keeps_the_event(self):
        env_file = Path(self.tmp.name) / "envfile"
        self.hook("UserPromptSubmit", sid="r3", prompt="go")
        with mock.patch.object(woy, "find_project", side_effect=RuntimeError("boom")):
            s = woy.handle_hook({"hook_event_name": "SessionStart", "session_id": "r3", "source": "resume",
                                 "cwd": str(self.work)}, self.home, env={"CLAUDE_ENV_FILE": str(env_file)})
        self.assertEqual((s["state"], s["project"]), ("waiting", "Proj"))
        self.assertEqual(woy.read_json(woy.session_path(self.home, "r3"))["state"], "waiting")
        self.assertIn("WAITING_ON_YOU_SESSION='r3'", env_file.read_text())
        self.assertIn("RuntimeError: boom", (self.home / "hook-errors.log").read_text(encoding="utf-8"))

    def test_hand_edited_session_folder_records(self):
        self.hook("Stop", sid="s1")
        folders = self.home / "session-folders"
        woy.write_json(folders / "s1.json", {"session": "s1", "folder": ["x"], "fields": [1]})
        woy.write_json(folders / "b.json", {"session": "s2", "folder": "delayed", "fields": {"delayed": ["x"]}})
        woy.write_json(folders / "c.json", {"folder": "delayed"})
        view = woy.build_view(self.home)
        entry = next(e for p in view["projects"] for e in p["sessions"] if e["session"].get("id") == "s1")
        self.assertEqual(entry["folder"], "")
        self.assertEqual(woy.summarize(view)["folders"]["delayed"], [0, 0, 1])
        woy.render_text(view)
        record, _ = woy.move_session(self.home, "s1", "delayed", {"delayed_to": "2999-01-01"})
        self.assertEqual(record["fields"], {"delayed": {"delayed_to": "2999-01-01"}})

    def test_empty_session_ref_is_refused(self):
        self.hook("Stop", sid="only")
        item, _ = woy.add_item(self.home, kind="action", title="X", session="", project="Proj", cwd=self.root)
        for ref in ("", "  "):
            with self.assertRaises(LookupError):
                woy.find_session(self.home, ref)
        with self.assertRaises(LookupError):
            woy.edit_item(self.home, item["id"], session="")
        self.assertEqual(woy.find_item(self.home, item["id"])["session"], "")


class Decisions(StoreCase):
    """Options with a default; Done and Delayed record a choice; the agent of the need's session is told (#21)."""

    def need(self, key="drop", **kw):
        kw.setdefault("options", ["keep", "drop"])
        kw.setdefault("default", "keep")
        return woy.add_item(self.home, kind="decision", title="Drop the old table?", key=key, session="s1",
                            cwd=self.root, **kw)[0]

    def signal(self, item, sid="s1"):
        return woy.read_json(woy.signal_path(self.home, sid, item["id"]))

    def tell(self, sid="s1"):
        out = io.StringIO()
        n = woy.tell_agent(self.home, sid, out)
        return n, out.getvalue()

    def test_options_and_default_on_add(self):
        self.hook("Stop")
        it = self.need(options=["keep", " drop  it ", "keep"], default="rename")
        self.assertEqual((it["options"], it["default"]), (["keep", "drop it", "rename"], "rename"))
        it = self.need(options=["a", "b"], default=None)  # same key: new options; the old default is not among them
        self.assertEqual((it["options"], it["default"]), (["a", "b"], ""))
        it = self.need(options=None, default="b")
        self.assertEqual((it["options"], it["default"]), (["a", "b"], "b"))
        with self.assertRaises(ValueError):
            self.need(key="many", options=[str(i) for i in range(woy.MAX_OPTIONS + 1)])
        self.assertIsNone(woy.find_item(self.home, "many"))
        plain = woy.add_item(self.home, kind="action", title="No options", session="s1", cwd=self.root)[0]
        self.assertEqual((plain["options"], plain["default"]), ([], ""))
        self.assertIn("options: a / b (default)", woy.render_text(woy.build_view(self.home)))
        # a hand edit: entries that are not text are skipped, a default that is not an option is none
        self.assertEqual(woy.item_options({"options": ["x", 3, None, "x", ""]}), ["x"])
        self.assertEqual(woy.item_default({"options": ["x"], "default": "y"}), "")

    def test_done_applies_the_default_and_tells_the_agent(self):
        self.hook("Stop")
        it = self.need()
        done = woy.resolve_item(self.home, "drop", by="you")
        self.assertEqual((done["choice"]["option"], done["choice"]["how"]), ("keep", "default"))
        self.assertIn('done by you (option "keep", the default)', done["history"][-1]["what"])
        sig = self.signal(it)
        self.assertEqual((sig["event"], sig["pending"], sig["told"], sig["choice"]["option"]), ("done", True, "", "keep"))
        view = woy.build_view(self.home)
        self.assertEqual(view["projects"][0]["sessions"][0]["decisions"], 1)
        self.assertEqual(woy.summarize(view)["projects"][0]["sessions"][0]["decisions"], 1)
        self.assertIn("(1 to tell the agent)", woy.render_text(view))
        n, text = self.tell()
        self.assertEqual(n, 1)
        self.assertIn('- "Drop the old table?" (drop): done. The user marked it done without choosing, '
                      'so the default "keep" applies.', text)
        self.assertEqual((self.signal(it)["pending"], bool(self.signal(it)["told"])), (False, True))
        self.assertEqual(self.tell(), (0, ""))  # told once
        self.assertEqual(woy.build_view(self.home)["projects"][0]["sessions"][0]["decisions"], 0)

    def test_an_option_picked_and_the_cli(self):
        self.hook("Stop")
        self.need()
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=err):
            self.assertEqual(woy.main(["done", "drop", "--option", "rename"]), 1)
        self.assertIn("not an option", err.getvalue())
        self.assertIsNotNone(woy.find_item(self.home, "drop"))  # nothing was written
        with self.assertRaises(ValueError):
            woy.resolve_item(self.home, "drop", "dismissed", option="keep")
        with self.assertRaises(ValueError):
            woy.move_item(self.home, "drop", "archived", option="keep")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["done", "drop", "--option", "drop", "--note", "it is unused", "--by", "you"]), 0)
            self.assertEqual(woy.main(["show", "drop"]), 0)
            self.assertEqual(woy.main(["list", "--folder", "done"]), 0)
        self.assertIn('option "drop", chosen', out.getvalue())
        self.assertIn("options: keep (default) / drop", out.getvalue())
        self.assertEqual(woy.find_item(self.home, "drop", "resolved")["choice"]["how"], "picked")
        self.assertIn('(drop): done. The user chose "drop". Note: "it is unused"', self.tell()[1])

    def test_delayed_applies_the_default_for_now(self):
        self.hook("Stop")
        it = self.need()
        moved = woy.move_item(self.home, "drop", "delayed", {"delayed_to": "2999-01-01", "reason": "after the freeze"}, by="you")
        self.assertEqual(moved["choice"], {"option": "keep", "how": "for-now", "until": "2999-01-01",
                                           "at": moved["updated"], "by": "you"})
        self.assertIn('delayed until 2999-01-01. For now (until then, or until the user acts on it) the default "keep" '
                      'applies. Note: "after the freeze"', self.tell()[1])
        # back in the list after the agent was told: it is told the earlier answer no longer stands
        back = woy.move_item(self.home, "drop", "inbox", by="you")
        self.assertNotIn("choice", back)
        sig = self.signal(it)
        self.assertEqual((sig["event"], sig["was"], sig["pending"]), ("reopened", "delayed", True))
        self.assertIn("back in the user's list", self.tell()[1])
        # done, then taken back before the agent was told: withdrawn, nothing to tell
        woy.resolve_item(self.home, "drop", by="you")
        woy.reopen_item(self.home, "drop", by="you")
        sig = self.signal(it)
        self.assertEqual((sig["event"], sig["pending"], sig["told"]), ("reopened", False, ""))
        self.assertEqual(self.tell(), (0, ""))
        # delayed with no default: no choice, but the agent is told it is not now
        woy.add_item(self.home, kind="action", title="Add the key", key="key", session="s1", cwd=self.root)
        woy.move_item(self.home, "key", "delayed", {"delayed_to": "2999-01-01"}, by="you")
        self.assertNotIn("choice", woy.find_item(self.home, "key"))
        self.assertIn("(key): delayed until 2999-01-01. Not now: it comes back to the user on that date.", self.tell()[1])

    def test_dismissed_archived_and_the_agents_own_changes(self):
        self.hook("Stop")
        a, b, c = self.need(key="a"), self.need(key="b"), self.need(key="c")
        woy.resolve_item(self.home, "a", "dismissed", by="you")
        woy.move_item(self.home, "b", "archived", {"reason": "old"}, by="you")
        self.assertEqual((self.signal(a)["event"], self.signal(b)["event"]), ("dismissed", "archived"))
        self.assertNotIn("choice", woy.find_item(self.home, "a", "resolved"))
        text = self.tell()[1]
        self.assertIn("(a): dismissed: no longer needed; do nothing more about it.", text)
        self.assertIn('(b): archived: put away; do nothing more about it. Note: "old"', text)
        # the session's own agent marks its need done: it knows, so its signal is written as told
        with mock.patch.dict(os.environ, {"WAITING_ON_YOU_SESSION": "s1"}):
            woy.resolve_item(self.home, "c")
        self.assertEqual((self.signal(c)["event"], self.signal(c)["pending"], bool(self.signal(c)["told"])), ("done", False, True))
        # ... so when the user brings it back, the agent is told its done no longer stands
        woy.reopen_item(self.home, "c", by="you")
        self.assertEqual((self.signal(c)["event"], self.signal(c)["was"], self.signal(c)["pending"]), ("reopened", "done", True))
        # a need the agent adds straight into a folder is its own change too
        d = self.need(key="d", folder="delayed", values={"delayed_to": "2999-01-01"})
        self.assertEqual(d["choice"]["how"], "for-now")
        self.assertEqual((self.signal(d)["pending"], bool(self.signal(d)["told"])), (False, True))
        # a need with no session has no agent to tell
        e = woy.add_item(self.home, kind="action", title="Orphan", session="", project="Proj", cwd=self.root)[0]
        woy.resolve_item(self.home, e["id"], by="you")
        self.assertEqual(sorted(p.name for p in (self.home / "signals").iterdir()), ["s1"])

    def test_what_the_agent_knew_survives_an_untold_signal(self):
        self.hook("Stop")
        it = self.need()
        woy.resolve_item(self.home, "drop", by="you")
        self.tell()  # the agent knows: done, "keep"
        woy.reopen_item(self.home, "drop", by="you")  # pending: reopened
        woy.resolve_item(self.home, "drop", by="you", option="drop")  # pending: done, "drop" (overwrites it)
        self.assertEqual(self.signal(it)["known"], "done")
        woy.move_item(self.home, "drop", "inbox", by="you")  # Undo: back in the list
        sig = self.signal(it)
        self.assertEqual((sig["event"], sig["was"], sig["pending"]), ("reopened", "done", True))
        self.assertIn('what you knew before ("done") no longer stands', self.tell()[1])
        # told that it is back: a done, then taken back again, is withdrawn
        woy.resolve_item(self.home, "drop", by="you")
        woy.move_item(self.home, "drop", "inbox", by="you")
        self.assertEqual((self.signal(it)["pending"], self.signal(it)["known"]), (False, ""))
        # told done; delayed and back before the next prompt: still told that done no longer stands
        woy.resolve_item(self.home, "drop", by="you")
        self.tell()
        woy.move_item(self.home, "drop", "delayed", {"delayed_to": "2999-01-01"}, by="you")
        woy.move_item(self.home, "drop", "inbox", by="you")
        self.assertEqual((self.signal(it)["was"], self.signal(it)["pending"]), ("done", True))

    def test_a_picked_option_and_a_note_go_with_the_move(self):
        self.hook("Stop")
        it = self.need()
        woy.resolve_item(self.home, "drop", by="you", option="drop")
        moved = woy.move_item(self.home, "drop", "done", {"note": "and the backups"}, by="you")  # within Done
        self.assertEqual((moved["choice"]["option"], moved["choice"]["how"]), ("drop", "picked"))
        self.assertEqual(self.signal(it)["note"], "and the backups")
        woy.move_item(self.home, "drop", "inbox", by="you")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(woy.main(["move", "drop", "archived", "--note", "a copy of #12", "--by", "you"]), 0)
        self.assertEqual((self.signal(it)["event"], self.signal(it)["note"]), ("archived", "a copy of #12"))
        b = self.need(key="b")
        woy.move_session(self.home, "s1", "delayed", {"delayed_to": "2999-01-01"}, note="after the freeze", by="you")
        self.assertEqual(self.signal(b)["note"], "after the freeze")

    def test_a_pick_stays_only_within_done(self):
        self.hook("Stop")
        it = self.need()

        def stale_pick():  # an open need with a pick left by an older writer (0.3.0 keeps fields it does not know)
            path = woy.item_path(self.home, "open", it["id"])
            data = woy.read_json(path)
            data["choice"] = {"option": "drop", "how": "picked", "at": "2026-01-01T00:00:00Z", "by": "you"}
            woy.write_json(path, data)

        stale_pick()
        done = woy.resolve_item(self.home, "drop", by="you")
        self.assertEqual((done["choice"]["option"], done["choice"]["how"]), ("keep", "default"))
        # within Done a pick stays; keep=False (an Undo that puts back a default choice) gives the default
        woy.move_item(self.home, "drop", "done", by="you", option="drop")
        self.assertEqual(woy.move_item(self.home, "drop", "done", by="you")["choice"]["how"], "picked")
        self.assertEqual(woy.move_item(self.home, "drop", "done", by="you", keep=False)["choice"]["how"], "default")
        # from the list, a move to Done with a stale pick gives the default too
        woy.move_item(self.home, "drop", "inbox", by="you")
        stale_pick()
        self.assertEqual(woy.move_item(self.home, "drop", "done", by="you")["choice"]["how"], "default")

    def test_checks_before_writing_and_a_guessed_session(self):
        self.hook("Stop")
        self.need(key="a")
        woy.add_item(self.home, kind="decision", title="Other", key="b", session="s1", cwd=self.root, options=["x", "y"])
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(woy.main(["done", "a", "b", "--option", "keep"]), 1)  # b does not offer it
        self.assertIsNotNone(woy.find_item(self.home, "a"))  # a was not resolved either
        with self.assertRaises(ValueError):
            woy.move_session(self.home, "s1", "done", picks={woy.find_item(self.home, "b")["id"]: "keep"})
        self.assertEqual(len(woy.load_items(self.home, "open")), 2)
        record, moved = woy.move_session(self.home, "s1", "done", picks={woy.find_item(self.home, "b")["id"]: "y"}, by="you")
        self.assertEqual(sorted(woy.find_item(self.home, k, "resolved")["choice"]["option"] for k in ("a", "b")), ["keep", "y"])
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(woy, "guess_session", return_value="s1"):
            self.assertEqual(woy.main(["decisions"]), 0)
        self.assertIn("guessed from this folder", out.getvalue())
        self.assertEqual(len(woy.pending_signals(self.home, "s1")), 2)  # only peeked at
        # a hand-edited signal with a huge title, key, note and option still gives a short line
        long_sig = {"session": "s1", "item": "x", "key": "k" * 5000, "title": "t" * 5000, "event": "done", "pending": True,
                    "note": "n" * 5000, "choice": {"option": "o" * 5000, "how": "picked"}, "at": "2026-01-01T00:00:00Z"}
        self.assertEqual(len(woy.signal_line(long_sig)), woy.MAX_TOLD_LINE)  # cut at the cap
        text, shown = woy.tell_text([long_sig] * 10, woy.MAX_TOLD, woy.MAX_TOLD_CHARS)
        self.assertLessEqual(len(text), woy.MAX_TOLD_CHARS)

    def test_the_hook_tells_the_agent_on_its_next_prompt(self):
        self.hook("Stop")
        self.need()
        woy.resolve_item(self.home, "drop", by="you")

        def run(event, **extra):
            payload = json.dumps(dict({"hook_event_name": event, "session_id": "s1", "cwd": self.root}, **extra))
            out = io.StringIO()
            with redirect_stdout(out), mock.patch.dict(os.environ, {"CLAUDE_ENV_FILE": ""}):
                self.assertEqual(woy.main(["hook", payload]), 0)
            return out.getvalue()

        self.assertEqual(run("Stop"), "")  # only SessionStart and UserPromptSubmit print
        text = run("UserPromptSubmit", prompt="go on")
        self.assertTrue(text.startswith("Waiting On You: the user acted on needs you recorded"))
        self.assertIn('the default "keep" applies', text)
        self.assertEqual(run("UserPromptSubmit", prompt="and now"), "")
        woy.reopen_item(self.home, "drop", by="you")
        self.assertIn("back in the user's list", run("SessionStart", source="resume"))
        self.assertFalse((self.home / "hook-errors.log").exists())

    def test_one_message_has_a_limit_and_decisions_shows_the_rest(self):
        self.hook("Stop")
        for i in range(woy.MAX_TOLD + 2):
            woy.resolve_item(self.home, self.need(key=f"k{i}")["id"], by="you")
        n, text = self.tell()
        self.assertEqual(n, woy.MAX_TOLD)
        self.assertIn("(2 more: run `waiting-on-you decisions`.)", text)
        self.assertLessEqual(len(text), woy.MAX_TOLD_CHARS)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(woy.main(["decisions", "--session", "s1", "--peek"]), 0)
            self.assertEqual(woy.main(["decisions", "--session", "s1"]), 0)
            self.assertEqual(woy.main(["decisions", "--session", "s1", "--json"]), 0)
        self.assertEqual(out.getvalue().count('- "Drop the old table?"'), 4)  # twice the 2 left: peek, then told
        self.assertTrue(out.getvalue().rstrip().endswith("[]"))
        self.assertEqual(woy.pending_signals(self.home, "s1"), [])
        with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()), \
                mock.patch.object(woy, "guess_session", return_value=None):
            self.assertEqual(woy.main(["decisions"]), 1)


class Parity(unittest.TestCase):
    """The fixture the extension's tests read (tests/parity_fixture.py) gives the view the Python side expects."""

    def test_fixture_view(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import parity_fixture
        with tempfile.TemporaryDirectory() as tmp:
            expected = parity_fixture.write(Path(tmp))
            self.assertEqual(expected["count"], 7)
            self.assertEqual(expected["folders"], {"delayed": [3, 1, 2], "done": [2, 0, 0], "archived": [0, 0, 0],
                                                   "vendor": [1, 0, 0], "someday": [1, 0, 0]})
            states = [e["state"] for e in expected["projects"][0]["sessions"]]
            self.assertEqual(states[0], "permission")
            sessions = {e["id"]: e for p in expected["projects"] for e in p["sessions"]}
            self.assertNotIn("a-idle", sessions)  # idle, delayed to 2999
            self.assertEqual((sessions["b-old"]["folder"], sessions["b-old"]["back"]), ("delayed", True))
            self.assertEqual(sessions["a-busy"]["decisions"], 3)  # Finished, the default, the delayed one


if __name__ == "__main__":
    unittest.main()
