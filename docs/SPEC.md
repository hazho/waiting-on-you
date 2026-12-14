# Store format, version 1

Any tool can read and write the store. This page is the contract that `src/waiting_on_you.py` (CLI, hooks) and `vscode/model.js` (the VS Code extension) both follow. A new viewer (another editor, a menu bar app, a web page) needs only this page.

## Location

`$WAITING_ON_YOU_HOME`, else `~/.waiting-on-you`.

```
config.json               projects (optional)
sessions/<id>.json        one per agent session
items/open/<id>.json      one per open need
items/resolved/<id>.json  resolved needs (moved here, never deleted)
bin/waiting_on_you.py     the copy of the core that the hooks run
INBOX.md                  written by `waiting-on-you md` (a view, not data)
hook-errors.log           one line per hook error
```

File names are the id with every character outside `A-Za-z0-9_.-` replaced by `_` (at most 120 characters).

## Writing rules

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

- A session belongs to the project with the deepest `root` that holds its folder. With no match, its folder's name is the project and the folder is the root.
- `docs`: label to glob, relative to `root` (`*` one level, `**` any depth). Viewers list the newest files first.
- `links`: the first rule whose `pattern` matches at the start of a ref turns it into a URL; `$1`..`$9` are the groups (a missing group is empty). A ref that is already a URL stays as it is.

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

### Events to states

| Event (Claude Code / Codex) | Effect |
|---|---|
| SessionStart | `waiting` (not when `source` is `compact`) |
| UserPromptSubmit | `working`; `last_prompt`; `title` if empty |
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
| `project`, `session` | where it belongs (`session` may be empty) |
| `kind` | `decision` (choose), `approval` (yes or no), `answer` (a question), `action` (a step only the user can do), `review` (read something) |
| `title` | one line, at most 200 characters |
| `detail` | Markdown |
| `refs` | list of strings: URLs, `#123`, `file.py:10`, ... (see `links`) |
| `created`, `updated`, `by` | times and who added it |
| `status` | `open`, `done`, `dismissed` |
| `note`, `resolved`, `resolved_by` | set when resolved |
| `history` | list of `{ "at": time, "what": text }` |

## The view (what waits on you)

1. **Effective state.** A session in `permission` reads as `working` when its transcript changed more than 5 seconds after `since` (the prompt was answered and no new event came).
2. **Visible sessions.** A session shows when it has open items, or its effective state is `permission`, or it is `waiting` and `updated` is less than 12 hours old (a setting). Closed and old sessions show only with `--all`.
3. **Orphan items.** An item whose `session` is empty or unknown shows in its project under a "no session" entry.
4. **Count.** Open items plus sessions in `permission`. An idle (`waiting`) session shows but does not count.
5. **Order.** Projects: higher count first, then name (case-insensitive). Sessions: `permission`, `waiting`, `working`, no session, `closed`; then more items first; then the newest `updated` first. Items: oldest `created` first.
