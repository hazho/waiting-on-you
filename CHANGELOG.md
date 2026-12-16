# Changelog

## Unreleased

- VS Code: projects, sessions and needs look different by default (coloured project label and icon, count badge). Each layer's icon, colour, label and description is a setting (`waitingOnYou.style.*`), with `{placeholder}` templates; `waitingOnYou.layout` groups the tree three ways; new command "Customize appearance..." (#2).

## 0.1.0

First public version.

- One store of small JSON files (`~/.waiting-on-you`), written only on your computer.
- Hooks for **Claude Code** and **Codex** record each session's state (working, idle, waiting on a permission prompt, closed), its title and its last message. `waiting-on-you setup claude-code` / `setup codex` add them (a copy of the old settings file is kept; `--remove` takes them out).
- Agents add explicit needs with `waiting-on-you add` (decision, approval, answer, action, review); you or the agent close them with `done` or `dismiss`. Nothing is deleted: resolved needs move to `items/resolved/`.
- Terminal: `list`, `watch` (redraws on change, `--bell`), `open` (resumes a session in its folder), `md` (`INBOX.md` for any editor), `doctor`.
- VS Code: a view with a badge and "N waiting" in the status bar; click a session for its last message; open or reply in Claude Code; Done, Dismiss, Undo; project docs; "Connect Claude Code" and "Connect Codex" buttons.
