# Waiting On You

**What your AI coding agents wait on you for, in which session, of which project.**

You run several agent sessions: one per window, worktree or project. Each one stops now and then for you: a permission prompt, a question, a decision, a key only you have. Waiting On You keeps all of them in one list that is always on screen, so you do not have to ask each agent "what do you need from me?".

```
WAITING ON YOU                                         (badge 4)
v Shop                                                  3
  v wt-checkout: fix the refund bug      needs permission 1m
  v main: plan the release                         idle 4m
        approval  Ship 2.3 today, or wait for the fix?
        action    Add the new Stripe key to the staging vault
v Blog                                                  1
  v main: draft the launch post             idle 12m · Codex
        review    Read the draft in posts/launch.md

Status bar, every window:   (bell) 4 waiting
```

## Start

1. Open the **Waiting On You** view in the activity bar.
2. Click **Connect Claude Code** or **Connect Codex**. This adds small hooks to the agent's user settings, once, for all projects. A copy of the old settings file is kept. The hooks need **Python 3.9 or later**.
3. Start a new agent session. It shows in the view when it waits on you.

## What you get

- **Sessions, with no work by the agent.** Each Claude Code or Codex session shows its state (working, idle, waiting on a permission prompt), its title and its last message.
- **Needs the agent records.** An agent runs `waiting-on-you add --kind approval --title "..."` when it needs a decision, a yes, an answer, a key or a review. The need stays until it is done. Paste the [agent snippet](https://github.com/hazho/waiting-on-you/blob/main/docs/AGENTS-snippet.md) into your `CLAUDE.md` or `AGENTS.md`.
- **A badge and "N waiting" in the status bar** of every window. A notice in the focused window for each new need or permission prompt.
- **Click a session** to read its last message. **Open** it in Claude Code (Codex: its `codex resume` command is copied). **Reply** opens the session with "Re ..." typed in; a need with no session gets a new chat in its project's folder, or is attached to one of the project's sessions.
- **Done, Dismiss, Undo** on each need. Nothing is deleted.
- **Your answer goes back to the agent.** An agent can give a need options and a default, the option that needs no work (for example "keep"). **Done** records the default, **Choose an option...** records another, and **Delay** keeps the default for now. The agent is told with your next prompt in that session, or at once with **Tell the agent now**.
- **Folders:** Delayed (comes back on its date), Done, Archived, and your own folders with a colour and fields. Priorities, due dates, and "depends on" and "related to" links between needs.
- **Add to folder, one form:** right-click a need (**Add to folder...**, Delay, Archive) or a whole session (**Add session to folder...**: all its open needs go with it). Pick a row to set the folder's own fields and the note, priority, due date and links, then Save.
- **Folders (categories)** and **Project Docs** have their own sections. Project Docs shows the newest plans, reports or notes of each project; a project with none set up gets a tip row to ask the agent or set them up yourself.

## Private by design

Everything stays in `~/.waiting-on-you` on your computer: no server, no account, no network calls. The same store works in any terminal (`waiting-on-you watch`) and any editor (`INBOX.md`).

## Settings

Run **Waiting On You: Customize appearance...** to open them.

| Setting | Default | |
|---|---|---|
| `waitingOnYou.home` | `~/.waiting-on-you` | the store folder |
| `waitingOnYou.python` | `py -3`, `python` or `python3` | the Python used to connect the hooks |
| `waitingOnYou.idleHours` | 12 | how long an idle session shows |
| `waitingOnYou.statusBar` | on | "N waiting" in the status bar |
| `waitingOnYou.notify` | on | a notice for each new need |
| `waitingOnYou.layout` | projects/sessions/needs | how the tree is grouped (or projects/needs, or one list) |
| `waitingOnYou.style.project.*`, `.session.*`, `.need.*` | | icon, colour, label and description of each layer (templates with `{placeholders}`) |

Source, terminal use and the store format: [github.com/hazho/waiting-on-you](https://github.com/hazho/waiting-on-you). MIT license.
