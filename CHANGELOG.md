# Changelog

## 0.4.0

- The agent is told what you decided (#21). A need can have options and a default: the option that needs no work, for example "keep" or "leave it as it is". The agent sets them: `add --option keep --option drop --default keep`.
  - **Done** records the default as the need's choice. **Choose an option...** (VS Code) or `done KEY --option drop` records another. In VS Code, a need with options and no default asks for one.
  - **Delay** records the default for now, until the need comes back or you act on it.
  - Dismiss and Archive record no option. A need brought back to the list tells the agent that the earlier answer no longer stands. When the agent was not told yet, nothing is told.
  - Each of these changes waits for the agent of the need's session. The Claude Code and Codex hooks print it on the agent's next prompt (UserPromptSubmit) or when its session starts again (SessionStart), and both tools add that text to the agent's context. A change the agent makes itself is not told back to it. That covers `add --folder`, and in Claude Code (which gives each session `$WAITING_ON_YOU_SESSION`) any change from its own session. A Codex agent is told about its other changes too (`done`, `dismiss`, `delay`, `move`, ...), since Codex gives no session id.
  - The agent keeps what it was told: when the user changes a need again before the agent hears of it, and then brings it back to the list, the agent is still told that the earlier answer no longer stands. A note given with a move (`move --note`, `move-session --note`, the form's Note) goes to the agent. A need moved within Done keeps the option the user picked, and Undo puts the earlier choice back as it was. `decisions` with a session guessed from the folder only shows the decisions; they stay pending.
  - New commands: `decisions` (what this session's agent has not been told yet; `--peek` leaves them untold) and `show KEY` (one need, with its options and choice).
  - VS Code: a need shows its default (`default: keep`), its tooltip and preview list the options and the choice, and a session row in the list shows "N to tell the agent". The notice after Done, Choose or a move has **Tell the agent now**, which opens the session with your answer typed in (Codex: its resume command is copied). The form to Done has an **Option** row, and the form to Delayed says which default applies for now. **Add session to folder...** with Done asks for the option of each need that has no default.
- Store format 1.3 (`docs/SPEC.md`): `options`, `default` and `choice` on a need; `signals/<session>/<need>.json`; a shown session's `decisions`. Older stores need no change.

## 0.3.0

- Put a need or a whole session in a folder through one form (#8). VS Code: **Add to folder...** on a need (Delay and Archive open the same form) and **Add session to folder...** on a session. The form lists Save, the folder, the folder's own fields (`*` when required) and the basic values: note, priority, due date and, for a need, its "depends on" and "related to" links. Pick a row to change it; Save says what is missing.
- A whole session in a folder: every open need of it moves there with the same values. An idle session in Delayed leaves the list until its date, then comes back (even when it has been idle for long); in Done or Archived it stays out. The Folders section lists the sessions in each folder, with **Take session out of its folder**. A need the agent adds later still arrives in the inbox.
- CLI: `move-session SESSION FOLDER [--set K=V] [--note] [--priority] [--due]`, and `move` takes `--note`, `--priority` and `--due`. `list --folder` and `folder list` show the sessions in a folder.
- **Reply** on a need with no session no longer ends in a notice (#13): it offers a new Claude Code chat in the project's folder with "Re ..." typed in (when that folder is not open in this window, the text is copied and the folder can be opened in a new window), or attaches the need to one of the project's open sessions and replies there. New: **Start a chat in this project** on project rows and "no session" rows. CLI: `edit KEY --session SESSION`.
- A chat resumed in another folder takes that folder's project, folder and label when it starts again (#14), with a line in the session's `history`. Only SessionStart does this: later events carry the folder the agent moved to with `cd`. Its needs keep their project.
- Store format 1.2 (`docs/SPEC.md`): `session-folders/<session id>.json`, never written by hooks; a session's `history`. Version 1 and 1.1 stores need no change.
- Fixes from the 0.3.0 review (#20):
  - `move --due` checks the date before it writes any need.
  - `add --key` from a resumed session updates its open need instead of adding a copy.
  - A `"projects"` entry in config.json that is not an object is skipped, and a writer refuses a `"projects"` that is not a list. A resumed session's SessionStart is still written when its project cannot be worked out.
  - Hand-edited session-folder records cannot break `list`, `count`, `watch` or `md`.
  - An empty session id is refused.
  - In VS Code, Undo after the form also puts back the note, priority, due date and links it changed, and a session back from Delayed shows in every layout.

## 0.2.2

- VS Code: the sidebar has three sections again: **Waiting On You**, **Folders (categories)** and **Project Docs** (#15). The extension says once that folders have their own section, with a button that shows it (VS Code can keep a section added by an update hidden until the window reloads).
- A project in the list with no docs set up shows a tip row, "Add project docs for <project>" (#16). It does not count. Its actions: ask the agent (or start a chat in the project's folder when it has none), set the docs up yourself, or turn the tip off (`project add ... --docs-reminder off`). The CLI `list` shows it too.

## 0.2.1

- VS Code: folders are now a **Folders** group at the end of the "Waiting on you" tree, so they show without a second sidebar section (#7). `waitingOnYou.showFolders` hides the group.
- Fixes from the 0.2.0 review (#11): an unreadable `config.json` is never overwritten (it was, on the next new folder or project); a need left in Done or Archived by an older version shows again; `add --folder` checks the folder and its fields before it writes; number fields take only finite decimal numbers; malformed folder `fields` are skipped; folder lookup matches the id before a name; folder icons keep their colour; Undo after Done or Dismiss puts a need back in its folder; Python and JavaScript agree on dates, number formats, labels and `counts`.

## 0.2.0

- Folders (#3): built-in **Delayed** (needs come back by themselves on their date), **Done** and **Archived**, and your own folders with a name, colour, icon, typed fields (text, date, number, choice), a counts / does-not-count rule and links to other folders. CLI: `folder list/add/edit`, `move`, `delay`, `archive`, `list --folder`. VS Code: a Folders view and Move, Delay, Archive and Restore actions.
- Needs get a priority (orders the list), a due date (red when overdue) and links: depends on (shows as blocked) and related to. CLI: `link`, `edit`, and new `add` options.
- Store format 1.1 (`docs/SPEC.md`); version 1 stores need no change.
- CI loads the real extension against a stub of the VS Code API and draws every view, so a runtime error in the UI fails the build.
- VS Code: projects, sessions and needs look different by default (coloured project label and icon, count badge). Each layer's icon, colour, label and description is a setting (`waitingOnYou.style.*`), with `{placeholder}` templates; `waitingOnYou.layout` groups the tree three ways; new command "Customize appearance..." (#2).

## 0.1.0

First public version.

- One store of small JSON files (`~/.waiting-on-you`), written only on your computer.
- Hooks for **Claude Code** and **Codex** record each session's state (working, idle, waiting on a permission prompt, closed), its title and its last message. `waiting-on-you setup claude-code` / `setup codex` add them (a copy of the old settings file is kept; `--remove` takes them out).
- Agents add explicit needs with `waiting-on-you add` (decision, approval, answer, action, review); you or the agent close them with `done` or `dismiss`. Nothing is deleted: resolved needs move to `items/resolved/`.
- Terminal: `list`, `watch` (redraws on change, `--bell`), `open` (resumes a session in its folder), `md` (`INBOX.md` for any editor), `doctor`.
- VS Code: a view with a badge and "N waiting" in the status bar; click a session for its last message; open or reply in Claude Code; Done, Dismiss, Undo; project docs; "Connect Claude Code" and "Connect Codex" buttons.
