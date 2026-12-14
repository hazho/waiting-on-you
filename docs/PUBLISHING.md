# Publishing (maintainers)

A release is a tag `vX.Y.Z` on `main`. The **Release** workflow then:

1. checks that the tag, `__version__` in `src/waiting_on_you.py` and `vscode/package.json` agree;
2. runs the tests;
3. builds the Python package (sdist and wheel) and the `.vsix` (with `vsce`);
4. makes a GitHub release with those files;
5. publishes to each store that is set up (below). A store that is not set up is skipped.

```sh
# bump the version in src/waiting_on_you.py and vscode/package.json, add a CHANGELOG entry, then:
git tag v0.1.1 && git push origin v0.1.1
```

## One-time setup per store

### PyPI (`pipx install waiting-on-you`)

Trusted publishing: no token is stored.

1. Sign in at pypi.org. Under *Your account > Publishing*, add a **pending publisher**: project `waiting-on-you`, owner `hazho`, repository `waiting-on-you`, workflow `release.yml`, environment `pypi`.
2. In the GitHub repo, *Settings > Environments*: create the environment `pypi`.
3. *Settings > Secrets and variables > Actions > Variables*: add `PUBLISH_PYPI` = `true`.

### Open VSX (Cursor, Windsurf, VSCodium, Gitpod)

1. Sign in at open-vsx.org with GitHub, link an Eclipse account and sign the publisher agreement (the site leads you).
2. *Settings > Access Tokens*: make a token.
3. Add it to the GitHub repo as the secret `OVSX_PAT`. The workflow makes the `hazho` namespace on its first run.

### VS Code Marketplace

1. Sign in at marketplace.visualstudio.com/manage with a Microsoft account and create the publisher `hazho`.
2. Either upload the `.vsix` from the GitHub release by hand (*New extension > Visual Studio Code*), or make an Azure DevOps personal access token with the *Marketplace: Manage* scope and add it as the secret `VSCE_PAT`, so the workflow publishes.
