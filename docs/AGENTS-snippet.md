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

One need per thing to do. Put the reasons and options in `--detail`, not in the title.
