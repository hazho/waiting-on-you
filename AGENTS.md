# Agent guide: Waiting On You

What your AI coding agents wait on you for, in which session, of which project. This file is for contributors and their coding agents. Users start with [README.md](README.md).

## Layout

| Path | What |
|---|---|
| `src/waiting_on_you.py` | The core: store, CLI, Claude Code and Codex hooks, `setup`. One file, standard library only, Python 3.9+ |
| `vscode/model.js` | The store rules for the extension (view, folders, moves), with no `vscode` import (tested with Node) |
| `vscode/extension.js` | The VS Code UI: views, commands, settings, decorations |
| `vscode/package.json` | The extension manifest: commands, menus, settings, colours |
| `docs/SPEC.md` | The store format: the contract both sides follow |
| `tests/test_core.py` | Python unit tests |
| `tests/parity_fixture.py` | Writes a store and the view Python builds from it; `vscode/test/model.test.js` checks that JavaScript builds the same view |
| `scripts/build_vsix.py` | Stages the core, LICENSE and CHANGELOG into `vscode/` and packs a `.vsix` |
| `.github/workflows/` | `ci.yml` (every push and pull request), `release.yml` (a `vX.Y.Z` tag) |

## Rules

1. **No runtime dependencies.** Python standard library, plain JavaScript, the VS Code API. Build tools (vsce, build) run only in CI.
2. **A hook never blocks or slows a session.** It always exits 0, does little work, and logs errors to `hook-errors.log`.
3. **The store is a contract.** A change to what is stored or how the view is built changes `docs/SPEC.md`, `waiting_on_you.py` and `model.js` in the same pull request, and the parity fixture covers it.
4. **Nothing in the store is deleted.** Needs move between `items/open/` and `items/resolved/`.
5. **Nothing leaves the computer.** No network calls, no telemetry.
6. **One version.** `__version__` in `src/waiting_on_you.py` and `version` in `vscode/package.json` always agree; a release tag must match them.
7. **Public files only.** Every committed file is for users or contributors. Personal notes go in `CLAUDE.local.md` or `.private/` (both ignored).

## Checks before a pull request

Static checks only; behaviour tests run in CI.

```sh
python -m py_compile src/waiting_on_you.py tests/test_core.py tests/parity_fixture.py scripts/build_vsix.py
node --check vscode/extension.js && node --check vscode/model.js && node --check vscode/test/model.test.js
python -c "import json; json.load(open('vscode/package.json'))"
```

## Tests

CI runs on every pull request: the Python tests on Linux, macOS and Windows (Python 3.9 to 3.13), the JavaScript tests with the parity check, the extension smoke test (`vscode/test/extension.test.js`: the real `extension.js` against a stub of the VS Code API, drawing every view), the `.vsix` build with `vsce`, and the Python package build with an install check. Merge only when every job is green.

UI code in `extension.js` has no other tests: when you add a view, a command or a row type, extend the smoke test so it runs that code.

## Documentation with each change

- `README.md`: what a user sees and runs (describe only what is live, not what is planned).
- `vscode/README.md`: the extension's store page.
- `CHANGELOG.md`: one entry per version.
- `docs/SPEC.md`: when the store changes.

## Releases

The maintainer bumps the version in both places, adds a CHANGELOG entry and pushes a `vX.Y.Z` tag. The Release workflow tests, builds, makes the GitHub release and publishes to the stores that are set up.
