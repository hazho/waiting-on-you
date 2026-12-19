# Waiting On You
## (the result of working on parts of [AZ-MiniCloud](https://www.az-ecosys.com/) ecosystems)

**What your AI coding agents wait on you for, in which session, of which project.**

You run several agent sessions: one per window, worktree or project. Each one stops now and then for you: a permission prompt, a question, a decision, a key only you have. Those stops get buried in long chats, and you end up asking each agent "what do you need from me?".

Waiting On You keeps them in one list that is always on screen.

```
WAITING ON YOU                                         (badge 4)
v Shop                                                  3
  v wt-checkout: fix the refund bug      needs permission 1m
        Bash: npm run migrate -- --prod
  v main: plan the release                         idle 4m
        approval  Ship 2.3 today, or wait for the fix?
        action    Add the new Stripe key to the staging vault
v Blog                                                  1
  v main: draft the launch post             idle 12m · Codex
        review    Read the draft in posts/launch.md

Status bar, every window:   (bell) 4 waiting
```

- **Works with** Claude Code and Codex (hooks), and with any agent that can run a shell command.
- **Shows in** VS Code and its forks (Cursor, Windsurf, VSCodium, ...), any terminal (`waiting-on-you watch`), and any editor (`INBOX.md`).
- **Stays on your computer.** No server, no account, no network calls. The store is a folder of small JSON files.
- **No dependencies.** One Python file (standard library, Python 3.9+) and a plain-JavaScript extension.

## How it knows

Two feeders fill one store (`~/.waiting-on-you`), and the hook carries your answers back:

1. **Hooks, with no work by the agent.** Claude Code and Codex call the hook at each session event. It records the session's state (working, idle, waiting on a permission prompt, closed), its first prompt as a title, and its last message.
2. **Explicit needs, from the agent.** When an agent needs something only you can give, it runs `waiting-on-you add`. The need stays until you or the agent mark it done, across turns and sessions.
3. **Your answers, back to the agent.** A need can have options and a default: the option that needs no work, for example "keep". When you mark the need **Done**, the default applies. When you **Delay** it, the default applies for now. **Choose an option** picks another. The hook gives what you did to the agent with your next prompt in that session, so you do not have to type it.

**What counts as waiting on you:** open needs, and sessions on a permission prompt. A session that only ended its turn shows as idle for 12 hours, but does not count.

## Install

### VS Code (and Cursor, Windsurf, VSCodium)

1. Install it:
   - **Cursor, Windsurf, VSCodium:** search **Waiting On You** in the Extensions view ([Open VSX](https://open-vsx.org/extension/hazho/waiting-on-you)).
   - **VS Code:** download `waiting-on-you-<version>.vsix` from the [latest release](https://github.com/hazho/waiting-on-you/releases) and run `code --install-extension waiting-on-you-<version>.vsix` (it is not in the VS Code Marketplace yet).
2. Open the **Waiting On You** view in the activity bar and click **Connect Claude Code** or **Connect Codex**. This adds the hooks once, for all projects. It needs Python 3.9 or later.

### Terminal only (any IDE, or none)

```sh
pipx install waiting-on-you        # or: uv tool install waiting-on-you
waiting-on-you setup claude-code   # and/or: waiting-on-you setup codex
waiting-on-you watch               # keep it open in a terminal pane
```

`woy` is a short name for the same command.

No pipx? The whole tool is one file: download [`src/waiting_on_you.py`](src/waiting_on_you.py) and run `python3 waiting_on_you.py setup claude-code`.

### What `setup` changes

It adds one hook command to each event in `~/.claude/settings.json` (Claude Code: SessionStart, UserPromptSubmit, Stop, Notification, SessionEnd) or `~/.codex/hooks.json` (Codex: the same, with PermissionRequest and Interrupt in place of Notification). It keeps your other settings and hooks, and saves a copy of the old file next to it. `--dry-run` shows the change; `--remove` takes it out again. Codex asks you to review and trust new hooks once before they run.

The hooks run a copy of the core at `~/.waiting-on-you/bin/waiting_on_you.py`. A hook always exits 0 and never blocks a session; errors go to `~/.waiting-on-you/hook-errors.log`. `waiting-on-you doctor` checks the setup.

On SessionStart and UserPromptSubmit, the hook also prints what you did with the session's needs since its agent was last told (for example `"Drop the old table?" (drop-orders-v1): done. The user marked it done without choosing, so the default "keep" applies.`). Claude Code and Codex add that text to the agent's context. Other events print nothing.

## Tell your agent

Paste this into your `CLAUDE.md` or `AGENTS.md` (also in [docs/AGENTS-snippet.md](docs/AGENTS-snippet.md)):

```markdown
## Waiting On You
When you need something only the user can give (a decision, a yes, an answer,
a key or a login, a review), record it, then go on with other work:

    waiting-on-you add --kind <decision|approval|answer|action|review> \
      --title "<one line: what the user must do>" --key <stable-key> \
      [--ref <URL, #issue or file:line>] [--detail @notes.md]

Use the same --key to update it later. When the user answers, or it is no
longer needed: `waiting-on-you done <key> --note "<the answer>"`
(or `waiting-on-you dismiss <key>`).

When the user must choose, give the options, and as --default the one that
needs no work (for example "keep" or "leave it as it is"):

    waiting-on-you add --kind decision --title "Drop the old orders_v1 table?" \
      --key drop-orders-v1 --option keep --option drop --default keep

Marking the need done without choosing means the default. Delaying it means the
default for now. What the user did comes to you in a "Waiting On You:" message
with your next prompt. To check sooner: `waiting-on-you decisions` (this
session) or `waiting-on-you show <key>`. Do not act on a need that is still open.
```

The Claude Code hook gives each session `$WAITING_ON_YOU_SESSION`, so `add` knows which session asks. Without it, `add` takes the most likely open session in the same folder.

## Use

| Command | What it does |
|---|---|
| `list [--all] [--json]` | the tree: projects, sessions, needs |
| `watch [--bell]` | the same tree, redrawn when something changes |
| `count` | the number waiting on you (for a prompt or a status bar) |
| `add --kind K --title T [--key] [--ref] [--detail] [--option O]... [--default O]` | add a need, or update the open one with the same key; `--option` (repeatable) gives the answers to choose from, `--default` the one that applies when the need is marked done without a choice |
| `done KEY [--note] [--option O]` / `dismiss KEY` / `reopen KEY` | resolve a need (with an option, or its default), or bring it back |
| `show KEY [--json]` | one need: where it stands, its options and the choice made |
| `decisions [--session S] [--peek] [--json]` | what the user did with this session's needs since its agent was last told. Then they count as told, except with `--peek`, or when the session was only guessed from the folder |
| `delay KEY --to DATE [--reason]` | put a need away until a date (`2026-12-20`, `tomorrow`, `3d`, `2w`); it comes back by itself |
| `archive KEY [--reason]` / `move KEY FOLDER [--set K=V] [--note] [--priority] [--due]` | put a need in a folder (`inbox` takes it out) |
| `move-session SESSION FOLDER [--set K=V] [--note] [--priority] [--due]` | put a whole session in a folder, with all its open needs (`inbox` takes it out) |
| `folder list` / `folder add NAME [--color] [--icon] [--field K:TYPE[:LABEL][!]] [--no-count]` / `folder edit` | your folders |
| `list --folder NAME` | the sessions and needs in one folder |
| `link KEY --depends-on OTHER --related-to OTHER [--remove]` / `edit KEY [--due] [--priority] [--session]` | links, due date, priority; `--session` attaches a need to a session |
| `open SESSION [--print]` | resume a session in its folder (`claude --resume` / `codex resume`); a unique start of the id is enough |
| `label TEXT` | name the current session |
| `md [--out FILE]` | write the tree as Markdown (`~/.waiting-on-you/INBOX.md`) |
| `project add NAME ROOT [--doc] [--link]` | group sessions under a project (see below) |
| `setup claude-code\|codex [--remove] [--dry-run]` | connect an agent tool |
| `doctor` | check the store, the hook script and each tool's hooks |

In VS Code: click a session to read its last message; the open icon opens it in Claude Code; **Reply** opens it with "Re ..." typed in; **Done**, **Dismiss** and **Undo** on each need. A need with options shows its default (`default: keep`). **Done** records the default, and **Choose an option...** records another (a need with no default asks for one). The notice after it has **Tell the agent now**, which opens the session with your answer typed in. Otherwise the agent is told on its next prompt, and until then the session's row, while it is in the list, shows "1 to tell the agent". **Add session to folder...** with Done asks for the option of each need that has no default. Codex sessions get their `codex resume` command copied. **Reply** on a need with no session offers a new chat in its project's folder with "Re ..." typed in (when that folder is not open in this window, the text is copied and the folder can be opened in a new window), or attaches the need to one of the project's sessions. A project row has **Start a chat in this project**.

A chat resumed in another folder (after you moved a project, for example) moves to that folder's project when it starts again. Its needs keep their project.

## Folders

Sort needs into folders. Three are built in:

| Folder | Fields | What it does |
|---|---|---|
| **Delayed** | Delayed to (date, required), Reason | The need leaves the list and the count, and comes back by itself on its date. Its default applies for now |
| **Done** | Note | The need is resolved, with its default (or the option you chose) |
| **Archived** | Reason | The need is kept, out of sight |

Add your own with a name, a colour, an icon and the fields you need (text, date, number or a choice):

```sh
waiting-on-you folder add "Waiting for vendor" --color purple --icon package --field "eta:date:ETA!" --field "size:choice=s|m|l"
waiting-on-you move pick-vendor "Waiting for vendor" --set eta=2026-12-20
waiting-on-you delay release-notes --to 3d --reason "after the freeze"
```

A need in your own folder still counts as waiting, unless the folder was made with `--no-count`. Every need can also have a **priority** (urgent, high, normal, low; the list is ordered by it), a **due** date (shown red when overdue), and links to other needs: **depends on** (it shows as blocked while the other is open) and **related to**. Agents can set all of these with `add --folder --set --priority --due --depends-on --related-to`.

**A whole session** can go in a folder too: every open need of it moves there with the same values, and an idle session in Delayed leaves the list until its date, then comes back. A need the agent adds later still arrives in the inbox.

```sh
waiting-on-you move-session a1b2c3d4 delayed --set delayed_to=2w --note "after the release"
waiting-on-you move-session a1b2c3d4 inbox
```

In VS Code, the sidebar has three sections: **Waiting On You**, **Folders (categories)** (each folder with its sessions and needs) and **Project Docs**. Right-click a need and pick **Add to folder...** (or Delay, Archive), or right-click a session and pick **Add session to folder...**. One form opens: pick a row to change it (the folder, its own fields, marked `*` when required, then the note, priority, due date and links), then **Save**. **Restore to inbox** takes a need out of its folder; **Take session out of its folder** does the same for a session and its open needs. Undo after the form puts back the folder and the values it changed.

## Appearance (VS Code)

Projects, sessions and needs look different by default: a project row has a coloured label and icon and a count badge; a session shows its state icon; a need shows its kind icon and a muted description. Run **Waiting On You: Customize appearance...** (also on the view's title bar) to change it:

- `waitingOnYou.layout`: `projects/sessions/needs` (default), `projects/needs`, or `needs` (one list).
- `waitingOnYou.style.project.*`, `.session.*`, `.need.*`: the icon, colour, label and description of each layer. Labels and descriptions are templates, for example `{name}` and `{count} waiting` for a project, or `{kind} · {age}` for a need.
- Colours take a name (`red`, `orange`, `yellow`, `green`, `blue`, `purple`, `gray`, `none`) or a theme colour id. For an exact colour, set `waitingOnYou.projectForeground` or `waitingOnYou.permissionForeground` in `workbench.colorCustomizations`.

## Projects

Without a project, each session's folder is its own project. To group the sessions of one repository and its worktrees, and to give the views links and docs:

```sh
waiting-on-you project add Shop ~/code/shop \
  --doc "Plans=docs/plans/*.md" --doc "Notes=notes/**/*.md" \
  --link '^#(\d+)$=>https://github.com/me/shop/issues/$1'
```

- A session in `~/code/shop/wt-checkout` then shows under **Shop** with the label `wt-checkout`.
- A need with `--ref "#42"` gets a link to issue 42.
- The **Project Docs** section in VS Code lists the newest files of each doc group.
- A project in the list with no docs set up shows a tip row, **Add project docs for <project>**. It does not count as waiting. Click it to ask the agent (or, with no chat in that project, start one in its folder with the request typed in), to set the docs up yourself, or to turn the tip off for that project (`project add NAME ROOT --docs-reminder off`).

## Privacy

Everything stays in `~/.waiting-on-you` on your computer. The store keeps the first 1,000 characters of each session's last prompt and the first 4,000 of its last message, so you can read them in the view. Nothing is sent anywhere. Delete the folder to remove it all.

## For tool builders

The store format is small and documented: [docs/SPEC.md](docs/SPEC.md). A viewer for another editor (JetBrains, Neovim, Zed, a menu bar app) needs only to read those files. Pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE): free to use, change and share.
