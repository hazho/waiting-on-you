# Store format, version 1.3

Version 1.3 adds options with a default on a need, the choice made when it is done or delayed, and signals that tell the agent what the user did (`signals/`). Version 1.2 added session folders: a whole session can be put in a folder (`session-folders/`); a session resumed in another folder takes that folder's project (SessionStart). Version 1.1 added folders, per-folder fields, links, due dates and priorities. Every addition is optional, so a version 1, 1.1 or 1.2 store is a valid 1.3 store.

Any tool can read and write the store. This page is the contract that `src/waiting_on_you.py` (CLI, hooks) and `vscode/model.js` (the VS Code extension) both follow. A new viewer (another editor, a menu bar app, a web page) needs only this page.

## Location

`$WAITING_ON_YOU_HOME`, else `~/.waiting-on-you`.

```
config.json               projects (optional)
sessions/<id>.json        one per agent session
items/open/<id>.json      one per open need
items/resolved/<id>.json  resolved needs (moved here, never deleted)
session-folders/<id>.json 1.2: the folder a whole session is in (hooks never write it)
signals/<session>/<id>.json 1.3: what the user did with a need, for the agent of its session
bin/waiting_on_you.py     the copy of the core that the hooks run
INBOX.md                  written by `waiting-on-you md` (a view, not data)
hook-errors.log           one line per hook error
```

File names are the id with every character outside `A-Za-z0-9_.-` replaced by `_` (at most 120 characters).

## Writing rules

0. **config.json is never overwritten when it cannot be read.** A writer that finds the file present but not valid JSON stops with an error; only a missing file starts empty.

1. **Atomic writes.** Write a temporary file in the same folder (name starts with `.tmp-`), then rename it over the target. Readers skip names that start with `.`.
2. **One writer per session file.** Only the hooks of that session write `sessions/<id>.json`. Viewers only read it (`label` may set its `title`).
3. **Items move, they are never deleted.** Resolving moves the file from `items/open/` to `items/resolved/`; reopening moves it back. Write the new content first, then rename.
4. **Unknown fields are kept.** A writer that updates a file keeps fields it does not know.

## config.json

```json
{
  "version": 1,
  "projects": [
    {
      "name": "Shop",
      "root": "/home/me/code/shop",
      "docs": { "Plans": "docs/plans/*.md", "Notes": "notes/**/*.md" },
      "links": [ { "pattern": "^#(\\d+)$", "url": "https://github.com/me/shop/issues/$1" } ]
    }
  ]
}
```

- `projects` entries that are not objects are skipped by readers (a hand edit can leave one); `"projects": null` reads as empty. A writer refuses a `projects` value that is neither a list nor null, so it never replaces one.
- A session belongs to the project with the deepest `root` that holds its folder. With no match, its folder's name is the project and the folder is the root.
- `docs`: label to glob, relative to `root` (`*` one level, `**` any depth). Viewers list the newest files first.
- `docs_reminder`: `false` stops the "add project docs" reminder for a project without `docs` (view rule 8).
- `links`: the first rule whose `pattern` matches at the start of a ref turns it into a URL; `$1`..`$9` are the groups (a missing group is empty). A ref that is already a URL stays as it is.

### Folders (`folders`, 1.1)

```json
"folders": [
  { "id": "vendor", "name": "Waiting for vendor", "color": "purple", "icon": "package",
    "description": "Parts on order", "counts": true,
    "fields": [ { "key": "eta", "label": "ETA", "type": "date", "required": true },
                { "key": "size", "type": "choice", "choices": ["s", "m", "l"] } ],
    "depends_on": ["delayed"], "related_to": [] }
]
```

- Three folders are built in and always exist: `delayed` (fields `delayed_to`, a required date, and `reason`; `until: "delayed_to"`), `done` (field `note`; `resolves: "done"`) and `archived` (field `reason`; `resolves: "archived"`). An entry with a built-in id may change its `name`, `color`, `icon`, `description`, `depends_on` and `related_to`, and add fields; its rules stay.
- `color`: `red`, `orange`, `yellow`, `green`, `blue`, `purple`, `gray`, or a VS Code theme colour id.
- `fields[].type`: `text`, `date` (`YYYY-MM-DD`), `number` (decimal notation, finite: no `inf`, `nan`, hex or `_`) or `choice` (with `choices`). Entries that are not objects with a `key` are skipped; a `fields` value that is not a list counts as empty. `required: true` means a need cannot enter the folder without it.
- `counts` (default `true` for your folders, `false` for the built-in ones): whether its needs count as waiting on you.
- `until` (a date field): the folder's needs leave the view until that date, then come back and count again, with nothing written.
- `resolves` (built-in only): a need moved there is resolved with that status.
- `depends_on`, `related_to`: other folder ids, for information.

## sessions/<id>.json

| Field | Meaning |
|---|---|
| `id` | the agent's session id |
| `tool` | `claude-code` or `codex` (others later) |
| `project`, `root` | from config.json at the session's first event |
| `cwd` | the session's folder (forward slashes) |
| `label` | `main` at the project root, else the first folder below it (for example a git worktree) |
| `title` | the first line of the first prompt (lines that start with `<` are skipped), or set by `label` |
| `state` | `working`, `waiting` (the turn ended), `permission` (a permission prompt is open), `closed` |
| `since` | when `state` last changed (UTC, `YYYY-MM-DDTHH:MM:SSZ`) |
| `started`, `updated` | first and last event |
| `transcript` | the agent's transcript file, when the tool gives one |
| `permission` | one line: what the open permission prompt asks |
| `last_prompt`, `last_message` | the last prompt (first 1,000 characters) and the last assistant message (first 4,000) |
| `end_reason` | from SessionEnd |
| `history` | 1.2: list of `{ "at": time, "what": text }`: each time the session was resumed in another folder (the last 20) |

### Events to states

| Event (Claude Code / Codex) | Effect |
|---|---|
| SessionStart | `waiting` (not when `source` is `compact`). 1.2: a known session whose `cwd` in the event is another folder (it was resumed there) takes that folder's `project`, `root`, `cwd` and `label`, and a `history` line; its needs keep their `project`. Other events never change these: their `cwd` follows the agent's `cd`. 1.3: tells the agent (see signals) |
| UserPromptSubmit | `working`; `last_prompt`; `title` if empty. 1.3: tells the agent (see signals) |
| Stop | `waiting`; `last_message` (from the event, else the transcript's last assistant text) |
| Notification, `notification_type` `permission_prompt` or `elicitation_dialog` (Claude Code) | `permission` |
| PermissionRequest | `permission` (tool name and its description or command) |
| Interrupt (Codex) | `waiting` |
| SessionEnd | `closed` |

## items/open/<id>.json

| Field | Meaning |
|---|---|
| `id` | `YYYYMMDD-` and 6 hex characters |
| `key` | optional stable key: adding with an open key updates that item instead of adding a copy |
| `project`, `session` | where it belongs (`session` may be empty; it can be set later, which attaches the need to that session: `edit --session`, or Reply in the extension) |
| `kind` | `decision` (choose), `approval` (yes or no), `answer` (a question), `action` (a step only the user can do), `review` (read something) |
| `title` | one line, at most 200 characters |
| `detail` | Markdown |
| `refs` | list of strings: URLs, `#123`, `file.py:10`, ... (see `links`) |
| `created`, `updated`, `by` | times and who added it |
| `status` | `open`, `done`, `dismissed` |
| `note`, `resolved`, `resolved_by` | set when resolved |
| `history` | list of `{ "at": time, "what": text }` |
| `folder` | 1.1: the folder id; empty or missing means the inbox. An open need whose `folder` is a resolving folder (`done`, `archived`; an older version can leave this) is in the inbox. A resolved need is in its `folder` when that folder resolves, else in `done` (status `done`) or `archived` (any other status) |
| `fields` | 1.1: the values for each folder the need has been in: `{ "<folder id>": { "<field key>": value } }` |
| `depends_on`, `related_to` | 1.1: lists of other needs' ids or keys |
| `due` | 1.1: `YYYY-MM-DD`, or empty |
| `priority` | 1.1: `urgent`, `high`, `normal` (default) or `low` |
| `options` | 1.3: the answers the user can choose from: a list of one-line texts (at most 12, each at most 120 characters). Entries that are not text are skipped |
| `default` | 1.3: the option that applies when the user marks the need done without choosing, and for now when it is delayed. A value that is not one of `options` reads as none. Adding with a `default` that is not among the options adds it to them; new `options` drop a default that is not among them |
| `choice` | 1.3: set by the writer that moves the need (below): `{ "option", "how", "until", "at", "by" }`. `how` is `picked` (the user chose the option), `default` (done without a choice) or `for-now` (delayed: the default applies until `until`, the folder's date, or until the user acts). Missing when the need has no choice where it is now |

Moving a need (`waiting-on-you move`, or the extension): put the folder id in `folder`, store the field values under `fields[<folder id>]` (required fields must be set), append to `history`; a folder with `resolves` sets `status` and `resolved` and moves the file to `items/resolved/`; any other folder (or the inbox) sets `status` to `open` and moves the file to `items/open/`.

### The choice (1.3)

Where a need stands for its agent: `done`, `dismissed`, `archived` (any other resolved status), `delayed` (open, in a folder with `until`) or `open` (anywhere else). After each move (resolve, reopen, a folder, the inbox) the writer sets `choice` for where the need stands now:

- `done`: the option chosen (`picked`), else the need's default (`default`), else none. An option can be given only when the need goes to `done`, and only one of its `options`; the writer checks it before it writes anything (for every need of the move). A `picked` choice stays as it is when a need that is already done moves to `done` again with no option (a move within Done), while that option is still one of its `options`. One exception: a move that undoes an earlier move sets the choice again, as it was before that move. It gives the option picked before. When the earlier choice was the default, or none, it gives no option, and a pick that the undone move made does not stay: the need gets its default, or none. (A need that leaves Done loses its choice, see below, so an Undo that puts a need back into Done must give the option picked before.)
- `delayed`: the default (`for-now`, with `until`), else none.
- anywhere else: none (the field is removed; `history` keeps the old one).

## signals/<session>/<id>.json (1.3)

What the user did with a need, for the agent of the need's session. The folder name is the session id and the file name is the need's id (same rule as for other files). There is one file for each need, and it holds the latest signal. Writers of needs write it after each move of a need that has a `session`.

| Field | Meaning |
|---|---|
| `session`, `item`, `key`, `title` | the session, and the need's id, key and title |
| `event` | `done`, `dismissed`, `archived`, `delayed`, or `reopened` (back from one of these into the list) |
| `choice` | the need's `choice`, when it has one |
| `until` | `delayed`: the date it comes back |
| `note` | the note given with this change (`done --note`, `move --note`, the form's note), else the folder's own `note` or `reason` value; at most 300 characters |
| `known` | what the agent knew about the need before this signal: the last event it was told or made itself (`""` when none, or when that was `reopened`) |
| `was` | `reopened`: `known`, the event that no longer stands |
| `pending` | `true` while the agent has not been told |
| `told` | when the agent was told (or made the change itself); empty while it was not |
| `by`, `at` | who made the change, and when |

What the agent knows from a signal file: its `event` when `told` is set (none when that event is `reopened`), else its `known`. Each new signal carries that forward in `known`, so a pending signal that replaces one the agent was told does not hide what the agent was told.

Rules:

1. A move from `open` to `open` (the inbox to a folder that does not delay, for example) writes nothing. A need without a session writes nothing.
2. A move to `done`, `dismissed`, `archived` or `delayed` writes the signal with `pending: true`. When the agent made the change itself, the signal is written as told: `pending: false`, `told` now. The agent made it when the writer runs in the need's own session (`$WAITING_ON_YOU_SESSION` names it; Claude Code sessions have it), or when it adds a need, or updates one by key, straight into a folder (`add --folder`). A writer that acts for the user (the VS Code extension) is never the agent: it does not use `$WAITING_ON_YOU_SESSION`.
3. A move back to `open` writes `reopened`. When the agent knows something about the need (above), the signal is pending, with `was` (not pending when the agent made this change itself, as in rule 2). When it knows nothing, an existing signal is withdrawn: `pending: false`, `told` and `known` empty (there is nothing to take back); with no signal file, nothing is written. Signal files are never deleted.
4. **Telling the agent.** On SessionStart and UserPromptSubmit, the hook prints the session's pending signals to stdout, one line for each need, oldest first. Claude Code and Codex add that output to the agent's context. One message holds at most 15 signals and about 4,000 characters (each line at most 1,000), and the rest wait for the next event. Then the hook sets `pending: false` and `told` on each signal it printed, unless a newer signal replaced the file in the meantime (`at` or `event` changed). Other events print nothing. `waiting-on-you decisions` prints the same text for a session on demand, and also marks the signals told; it does not with `--peek`, or when it only guessed the session from the folder (no `--session` and no `$WAITING_ON_YOU_SESSION`).

## session-folders/<id>.json (1.2)

The folder a whole session is in. Only `waiting-on-you move-session` and the extension write it; hooks never do. The file name is the session id (same rule as for other files).

| Field | Meaning |
|---|---|
| `session` | the session id (a record without one is skipped) |
| `folder` | the folder id; empty means no folder (the session was taken out again). A value that is not text reads as empty |
| `fields` | the values for each folder the session has been in, as for a need. A value that is not an object reads as empty |
| `note` | optional text |
| `updated`, `history` | when it last moved, and a list of `{ "at": time, "what": text }` |

Moving a session: check everything first (the folder exists, its required fields are set, the priority and the due date are valid), and write nothing when a check fails. Then move every open need of the session to the folder with the session's values for that folder (a need is moved as above, so Done and Archived resolve it), apply the note, priority and due date given to each of them, and write the record. Moving to the inbox moves its open needs to the inbox and empties `folder`. A need added to the session later arrives in the inbox, as any new need does.

## The view (what waits on you)

0. **Needs that wait now.** An open need waits on you when it is in no folder, in an unknown folder, in a folder whose `counts` is true, or in a folder with `until` whose date (in the need's `fields`) is today or earlier ("back"). Today is the viewer's local date. Other open needs stay out of the view and the count.
1. **Effective state.** A session in `permission` reads as `working` when its transcript changed more than 5 seconds after `since` (the prompt was answered and no new event came).
2. **Visible sessions.** A session shows when it has open items, or its effective state is `permission`, or it is `waiting` and `updated` is less than 12 hours old (a setting). Closed and old sessions show only with `--all`. 1.2: a session in a folder (its record's `folder` names a known folder) that is `waiting` and recent shows only when that folder has no `until` and `counts`; never for a resolving folder. In a folder with `until`, it stays out until that date (in the record's `fields`); from that date it is *back*: it shows, whatever its state and age. A shown session carries its folder id (empty when none) and whether it is back. It still counts only by its needs and a permission prompt. 1.3: a shown session also carries `decisions`, the number of its pending signals (0 for the "no session" entry).
3. **Orphan items.** An item whose `session` is empty or unknown shows in its project under a "no session" entry.
4. **Count.** Open items plus sessions in `permission`. An idle (`waiting`) session shows but does not count.
5. **Order.** Projects: higher count first, then name (case-insensitive). Sessions: `permission`, `waiting`, `working`, no session, `closed`; then more items first; then the newest `updated` first. Items: priority (`urgent`, `high`, `normal`, `low`), then oldest `created` first; ties keep the file-name order.
6. **Marks (view only).** A need is *blocked* when an entry of `depends_on` names another open need (by id or key), and *overdue* when `due` is before today.
7. **Folder counts.** For each folder: the open needs in it (and how many are back), and for a resolving folder the resolved needs in it; 1.2: also the number of session records whose `folder` is that folder.
8. **Project docs reminder.** A project in the view whose config entry has no `docs` (or which has no entry) shows a reminder, id `docs:<project>`, unless its entry has `docs_reminder: false`. It is listed with the project and does not count.
