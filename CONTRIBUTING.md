# Contributing

Issues and pull requests are welcome.

Coding agents: read [AGENTS.md](AGENTS.md) first (Claude Code loads it through `CLAUDE.md`).

## Layout

| Path | What |
|---|---|
| `src/waiting_on_you.py` | the core: store, CLI, hooks, setup (one file, standard library only, Python 3.9+) |
| `vscode/` | the VS Code extension: `model.js` (store rules, no `vscode` import), `extension.js` (UI) |
| `docs/SPEC.md` | the store format: the contract both sides follow |
| `tests/` | Python unit tests; `parity_fixture.py` writes a store for the JavaScript parity test |
| `scripts/` | `build_vsix.py` (stage and pack the extension), `make_icon.py` |

## Rules

- No runtime dependencies: Python standard library, Node and VS Code APIs only.
- A hook never blocks or slows a session: it always exits 0 and does little work.
- Nothing in the store is deleted: needs move between `items/open/` and `items/resolved/`.
- A change to the store rules changes `docs/SPEC.md`, `waiting_on_you.py` and `model.js` together; the parity test checks that the two sides agree.

## Tests

```sh
python -m unittest discover -s tests -v
python tests/parity_fixture.py /tmp/parity && PARITY_DIR=/tmp/parity node --test vscode/test/model.test.js vscode/test/extension.test.js
python scripts/build_vsix.py          # dist/waiting-on-you-<version>.vsix
```

CI runs the Python tests on Linux, macOS and Windows, the JavaScript tests, and builds the `.vsix` with `vsce`.

## Releases

The maintainer tags a version (`vX.Y.Z`); the Release workflow tests, builds and publishes it. A pull request needs no version change.
