# Text for your agent's instructions

Paste this into `CLAUDE.md`, `AGENTS.md` or your agent's rules file.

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

If you use only the VS Code extension (no `waiting-on-you` command on PATH), write the command as:

```
python3 ~/.waiting-on-you/bin/waiting_on_you.py add ...
```

(`python` in place of `python3` on Windows.)

## Kinds

| Kind | The user must |
|---|---|
| decision | choose between options |
| approval | say yes or no |
| answer | answer a question |
| action | do a step only they can do (a key, a login, a click) |
| review | read a change or a document |

## Good titles

- "Ship 2.3 today, or wait for the refund fix?" (decision)
- "Yes to drop the old `orders_v1` table?" (approval)
- "Add the new Stripe key to the staging vault" (action)

One need per thing to do. Put the reasons in `--detail`, not in the title. Put the answers the user can choose from in `--option` (one each, short), and the one that needs no work in `--default`.

## What the user did

| The user | The agent is told | `choice` on the need |
|---|---|---|
| marks it done | done; the default applies | `default` |
| chooses an option | done; the option chosen | `picked` |
| delays it | delayed until a date; the default applies for now | `for-now` |
| dismisses or archives it | no longer needed; do nothing | none |
| brings it back to the list | an earlier answer no longer stands; wait | none |

The Claude Code and Codex hooks give this to the agent on its next prompt (and when a session starts or resumes). A change the agent makes itself is not told back to it. That covers `add --folder`, and in Claude Code (which gives each session `$WAITING_ON_YOU_SESSION`) any command it runs in its own session. A Codex agent is told about its other changes too (`done`, `dismiss`, `delay`, `move`, ...), since Codex gives no session id.

`waiting-on-you decisions` counts what it shows as told only when it knows the session (`--session`, or `$WAITING_ON_YOU_SESSION`). When it guesses the session from the folder (as in Codex), it only shows the decisions, and the hook still gives them to the agent with its next prompt.
