'use strict';
// node --test vscode/test/extension.test.js
// Loads the real extension.js against a small stub of the VS Code API, activates it on a temporary
// store, and builds every row of every view in each layout. A function that is called but not
// defined, or any other error while drawing, fails here instead of in the user's editor.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');

const settings = {};
const trees = {};
const commands = {};

class EventEmitter { constructor() { this.event = () => ({ dispose() {} }); } fire() {} dispose() {} }
class TreeItem { constructor(label, collapsibleState) { this.label = label; this.collapsibleState = collapsibleState; } }
class ThemeIcon { constructor(id, color) { this.id = id; this.color = color; } }
class ThemeColor { constructor(id) { this.id = id; } }
class MarkdownString { constructor(value = '') { this.value = value; } appendMarkdown(s) { this.value += s; return this; } }
class FileDecoration { constructor(badge, tooltip, color) { Object.assign(this, { badge, tooltip, color }); } }
const Uri = {
  file: (p) => ({ scheme: 'file', fsPath: p, path: p, toString: () => `file://${p}` }),
  parse: (s) => ({ scheme: s.split(':')[0], path: s.slice(s.indexOf(':') + 1), toString: () => s }),
  from: (c) => ({ ...c, toString: () => `${c.scheme}:${c.path}?${c.query || ''}` }),
};
const disposable = { dispose() {} };
// Answers for quick picks and input boxes, in order: each is a function of what was shown.
const answers = { pick: [], input: [], info: [] };
const errors = [];
const executed = []; // [command id, ...arguments] for each executeCommand
const copied = [];
const vscode = {
  EventEmitter, TreeItem, ThemeIcon, ThemeColor, MarkdownString, FileDecoration, Uri,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  QuickPickItemKind: { Separator: -1, Default: 0 },
  StatusBarAlignment: { Left: 1, Right: 2 },
  Range: class { constructor(...a) { this.a = a; } },
  window: {
    createTreeView: (id, opts) => { trees[id] = opts.treeDataProvider; return { badge: undefined, dispose() {} }; },
    createStatusBarItem: () => ({ show() {}, hide() {}, dispose() {} }),
    createOutputChannel: () => ({ appendLine() {}, show() {}, dispose() {} }),
    registerFileDecorationProvider: (p) => { trees.decorations = p; return disposable; },
    showInformationMessage: (text, ...buttons) => Promise.resolve(answers.info.length ? answers.info.shift()(text, buttons) : undefined),
    showWarningMessage: () => Promise.resolve(undefined),
    showErrorMessage: (text) => { errors.push(text); return Promise.resolve(undefined); },
    showQuickPick: (items, opts) => Promise.resolve(answers.pick.length ? answers.pick.shift()(items, opts) : undefined),
    showInputBox: (opts) => Promise.resolve(answers.input.length ? answers.input.shift()(opts) : undefined),
    state: { focused: false },
  },
  workspace: {
    getConfiguration: () => ({ get: (k) => settings[k] }),
    registerTextDocumentContentProvider: (scheme, p) => { trees.previews = p; return disposable; },
    onDidChangeConfiguration: () => disposable,
    workspaceFolders: [],
  },
  commands: {
    registerCommand: (id, fn) => { commands[id] = fn; return disposable; },
    executeCommand: (id, ...args) => { executed.push([id, ...args]); return Promise.resolve(undefined); },
  },
  env: { clipboard: { writeText: (text) => { copied.push(text); return Promise.resolve(); } }, openExternal: () => Promise.resolve(true) },
};

const realLoad = Module._load;
Module._load = function load(request, ...rest) { return request === 'vscode' ? vscode : realLoad.call(this, request, ...rest); };

function walk(provider, node, depth = 0) {
  const rows = [];
  for (const child of provider.getChildren(node) || []) {
    const ti = provider.getTreeItem(child);
    assert.ok(ti && ti.label !== undefined, 'every row has a label');
    rows.push(child);
    if (depth < 4 && ti.collapsibleState) rows.push(...walk(provider, child, depth + 1));
  }
  return rows;
}

test('the extension activates and draws every view', async () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-ext-'));
  process.env.WAITING_ON_YOU_HOME = home;
  process.env.WAITING_ON_YOU_SESSION = 's1'; // as if VS Code was started from an agent's shell: activate() clears it
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
  const write = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  write('config.json', { version: 1, projects: [{ name: 'Shop', root: '/w/shop', docs: { Plans: 'plans/*.md' } }],
    folders: [{ id: 'vendor', name: 'Vendor', color: 'purple', fields: [{ key: 'eta', label: 'ETA', type: 'date' }] }] });
  write('sessions/s1.json', { id: 's1', tool: 'claude-code', project: 'Shop', root: '/w/shop', cwd: '/w/shop', label: 'main', title: 'fix it', state: 'waiting', since: now, updated: now, last_message: 'hi' });
  write('sessions/s3.json', { id: 's3', tool: 'claude-code', project: 'Blog', root: '/w/blog', cwd: '/w/blog', label: 'main', title: 'draft', state: 'waiting', since: now, updated: now });
  write('sessions/s2.json', { id: 's2', tool: 'codex', project: 'Shop', root: '/w/shop', cwd: '/w/shop/wt', label: 'wt', title: '', state: 'permission', permission: 'Bash: ls', since: now, updated: now });
  write('items/open/i1.json', { id: 'i1', key: 'k1', project: 'Shop', session: 's1', kind: 'approval', title: 'Ship it?', refs: ['#3'], created: now, updated: now, status: 'open', history: [] });
  write('items/open/i3.json', { id: 'i3', project: 'Shop', session: 's1', kind: 'review', title: 'Later', created: now, updated: now, status: 'open', folder: 'delayed', fields: { delayed: { delayed_to: '2999-01-01' } }, history: [] });
  write('items/open/i4.json', { id: 'i4', project: 'Shop', session: 's1', kind: 'answer', title: 'Parts', created: now, updated: now, status: 'open', folder: 'vendor', fields: { vendor: { eta: '2026-12-20' } }, priority: 'high', due: '2000-01-01', depends_on: ['k1'], history: [] });
  write('items/resolved/i5.json', { id: 'i5', project: 'Shop', session: 's1', kind: 'action', title: 'Old', created: now, updated: now, resolved: now, status: 'done', folder: 'done', fields: { done: { note: 'ok' } }, history: [] });
  write('items/open/i2.json', { id: 'i2', key: '', project: 'Shop', session: '', kind: 'action', title: 'No session', refs: [], created: now, updated: now, status: 'open', history: [] });

  const ext = require('../extension.js');
  const memento = new Map();
  const context = { subscriptions: [], extensionPath: path.join(__dirname, '..'),
    globalState: { get: (k) => memento.get(k), update: (k, v) => { memento.set(k, v); return Promise.resolve(); } } };
  ext.activate(context);
  assert.strictEqual(process.env.WAITING_ON_YOU_SESSION, undefined, 'the extension acts for the user, never as an agent');
  try {
    for (const layout of ['projects/sessions/needs', 'projects/needs', 'needs']) {
      settings.layout = layout;
      const rows = walk(trees['waitingOnYou.needs']);
      const kinds = rows.map((r) => r.kind);
      assert.ok(kinds.includes('item'), `${layout}: needs are drawn`);
      assert.ok(kinds.includes('session'), `${layout}: the permission session is drawn`);
      if (layout !== 'needs') assert.ok(kinds.includes('project'), `${layout}: projects are drawn`);
      for (const r of rows) if (r.treeItem.resourceUri) trees.decorations.provideFileDecoration(r.treeItem.resourceUri);
    }
    settings.layout = 'projects/sessions/needs';
    settings['style.project.label'] = '{name} ({count})';
    settings['style.need.description'] = '[{kind}] {age}';
    settings['style.project.emphasis'] = true;
    const project = walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'project');
    assert.strictEqual(project.treeItem.label.label, 'Shop (4)');
    for (const [id, provider] of Object.entries(trees)) if (id !== 'decorations' && provider.getChildren) walk(provider);
    assert.ok(commands['waitingOnYou.editStyle'], 'the appearance command is registered');
    assert.ok(trees['waitingOnYou.folders'], 'Folders (categories) is its own view');
    assert.strictEqual(memento.get('foldersSectionShown'), true, 'the one-time notice was given');
    settings.layout = 'projects/sessions/needs';
    assert.ok(!walk(trees['waitingOnYou.needs']).some((r) => r.kind === 'folder'), 'no folders in the main tree');
    const folderRows = walk(trees['waitingOnYou.folders']);
    assert.match(folderRows.find((r) => r.kind === 'folder' && r.folder.id === 'delayed').treeItem.description, /^1/);
    const names = folderRows.filter((r) => r.kind === 'folder').map((r) => r.folder.id);
    assert.deepStrictEqual(names, ['delayed', 'done', 'archived', 'vendor']);
    const inFolders = folderRows.filter((r) => r.kind === 'item').map((r) => r.it.id).sort();
    const vendorIcon = folderRows.find((r) => r.kind === 'folder' && r.folder.id === 'vendor').treeItem.iconPath;
    assert.strictEqual(vendorIcon.id, 'symbol-folder', 'the folder icon is not the file-icon theme one');
    for (const layout of ['projects/sessions/needs', 'projects/needs', 'needs']) {
      settings.layout = layout;
      const reminders = walk(trees['waitingOnYou.needs']).filter((r) => r.kind === 'reminder');
      assert.deepStrictEqual(reminders.map((r) => r.r.id), ['docs:Blog'], `${layout}: one reminder, for Blog (Shop has docs)`);
    }
    settings.layout = 'projects/sessions/needs';
    for (const id of ['waitingOnYou.docsReminder', 'waitingOnYou.docsAskAgent', 'waitingOnYou.docsSetUp', 'waitingOnYou.docsReminderOff', 'waitingOnYou.showFolders']) {
      assert.ok(commands[id], `${id} is registered`);
    }
    assert.deepStrictEqual(inFolders, ['i3', 'i4', 'i5']);
    settings.layout = 'projects/sessions/needs';
    const parts = walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'item' && r.it.id === 'i4');
    assert.match(parts.treeItem.description, /Vendor/);
    assert.match(parts.treeItem.description, /overdue 2000-01-01/);
    assert.match(parts.treeItem.description, /blocked/);
    for (const id of ['waitingOnYou.moveToFolder', 'waitingOnYou.delay', 'waitingOnYou.archive', 'waitingOnYou.restore', 'waitingOnYou.newFolder',
      'waitingOnYou.sessionToFolder', 'waitingOnYou.restoreSession', 'waitingOnYou.newChat']) {
      assert.ok(commands[id], `${id} is registered`);
    }

    // The folder form, on a need: Save first shows what is missing; then a field, the priority, and Save.
    const read = (rel) => JSON.parse(fs.readFileSync(path.join(home, rel), 'utf8'));
    const row = (id) => (items) => items.find((x) => x.id === id);
    const needRow = (id) => walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'item' && r.it.id === id);
    let formRows = null;
    answers.pick.push(row('save'), (items) => { formRows = items; return row('field:delayed_to')(items); }, row('priority'), () => 'high', row('save'));
    answers.input.push(() => '2999-01-01');
    await commands['waitingOnYou.delay'](needRow('i1'));
    assert.match(formRows[0].description, /Delayed needs Delayed to/, 'Save shows what is missing');
    assert.ok(formRows.some((x) => x.kind === -1), 'the form has sections');
    assert.ok(formRows.some((x) => x.id === 'depends_on'), 'a need has its links in the form');
    const i1 = read('items/open/i1.json');
    assert.deepStrictEqual([i1.folder, i1.fields.delayed.delayed_to, i1.priority], ['delayed', '2999-01-01', 'high']);
    assert.deepStrictEqual([answers.pick.length, answers.input.length], [0, 0], 'the form asked what was expected');

    // A whole session: pick the folder, set its field and a note, Save. It shows in Folders; then take it out.
    const sessionRow = () => walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'session' && r.e.session.id === 's1');
    answers.pick.push(row('vendor'), row('field:eta'), row('note'), row('save'));
    answers.input.push(() => '2026-12-24', () => 'parts first');
    await commands['waitingOnYou.sessionToFolder'](sessionRow());
    const record = read('session-folders/s1.json');
    assert.deepStrictEqual([record.folder, record.fields.vendor.eta, record.note], ['vendor', '2026-12-24', 'parts first']);
    for (const id of ['i1', 'i3', 'i4']) assert.strictEqual(read(`items/open/${id}.json`).folder, 'vendor', `${id} moved with its session`);
    assert.match(sessionRow().treeItem.description, /Vendor/);
    assert.strictEqual(sessionRow().treeItem.contextValue, 'session-in-folder');
    const vendorRow = walk(trees['waitingOnYou.folders']).find((r) => r.kind === 'folder' && r.folder.id === 'vendor');
    assert.match(vendorRow.treeItem.description, /1 session/);
    const inVendor = walk(trees['waitingOnYou.folders']).find((r) => r.kind === 'fsession');
    assert.strictEqual(inVendor.folder.id, 'vendor', 'the session shows under its folder');
    await commands['waitingOnYou.restoreSession'](inVendor);
    assert.strictEqual(read('session-folders/s1.json').folder, '');
    assert.strictEqual(read('items/open/i4.json').folder, '');
    assert.ok(!walk(trees['waitingOnYou.folders']).some((r) => r.kind === 'fsession'), 'no session left in a folder');

    // A need with no session: Reply offers a new chat in its project's folder, or a session to attach it to.
    const orphan = needRow('i2');
    assert.strictEqual(orphan.e.session.id, '', 'i2 has no session');
    let replyChoices = null;
    answers.pick.push((items) => { replyChoices = items; return items.find((x) => x.s && x.s.id === 's1'); });
    await commands['waitingOnYou.reply'](orphan);
    assert.ok(replyChoices.some((x) => x.id === 'new'), 'a new chat is offered');
    assert.ok(replyChoices.some((x) => x.s && x.s.id === 's2'), 'each open session of the project is offered');
    assert.strictEqual(read('items/open/i2.json').session, 's1', 'attached to the chosen session');
    // A new chat, when the project's folder is this window's: Claude Code opens it with the text typed in.
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: '/w/shop' } }];
    write('items/open/i6.json', { id: 'i6', key: 'k6', project: 'Shop', session: '', kind: 'answer', title: 'Port?', created: now, updated: now, status: 'open', history: [] });
    await commands['waitingOnYou.refresh']();
    answers.pick.push(row('new'));
    executed.length = 0;
    await commands['waitingOnYou.reply'](needRow('i6'));
    assert.deepStrictEqual(executed[0], ['claude-vscode.editor.open', undefined, 'Re "Port?" (k6): ']);
    assert.strictEqual(copied[copied.length - 1], 'Re "Port?" (k6): ', 'the text is also copied');
    executed.length = 0;
    await commands['waitingOnYou.newChat'](walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'project' && r.p.name === 'Shop'));
    assert.strictEqual(executed[0][0], 'claude-vscode.editor.open', 'Start a chat on a project row');
    vscode.workspace.workspaceFolders = [];

    // Undo after the form puts back the folder and the values the form changed.
    const beforeUndo = read('items/open/i1.json');
    answers.pick.push(row('vendor'), row('priority'), () => 'low', row('save'));
    answers.info.push((text, buttons) => { assert.match(text, /moved to Vendor/); return buttons[0]; });
    await commands['waitingOnYou.moveToFolder'](needRow('i1'));
    const undone = read('items/open/i1.json');
    assert.deepStrictEqual([undone.folder, undone.priority], [beforeUndo.folder, beforeUndo.priority], 'Undo restores folder and priority');

    // A session back from Delayed with no needs shows in every layout.
    write('session-folders/s3.json', { session: 's3', folder: 'delayed', fields: { delayed: { delayed_to: '2000-01-01' } } });
    await commands['waitingOnYou.refresh']();
    for (const layout of ['projects/sessions/needs', 'projects/needs', 'needs']) {
      settings.layout = layout;
      const s3 = walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'session' && r.e.session.id === 's3');
      assert.ok(s3, `${layout}: the session back from Delayed is drawn`);
      assert.match(s3.treeItem.description, /back from Delayed/);
    }
    settings.layout = 'projects/sessions/needs';

    // Needs with options (#21): the row shows the default; Done records it, and its agent is told.
    const decision = (id, key, title, options, def) => write(`items/open/${id}.json`, {
      id, key, project: 'Shop', session: 's1', kind: 'decision', title, options, default: def, created: now, updated: now, status: 'open', history: [],
    });
    decision('i7', 'drop-table', 'Drop the table?', ['keep', 'drop'], 'keep');
    decision('i8', 'port', 'Which port?', ['8080', '9090'], '');
    decision('i9', 'ship', 'Ship today?', ['wait', 'ship'], 'wait');
    decision('i10', 'old-api', 'Remove the old API?', ['keep', 'remove'], 'keep');
    await commands['waitingOnYou.refresh']();
    assert.match(needRow('i7').treeItem.description, /default: keep/);
    assert.strictEqual(needRow('i7').treeItem.contextValue, 'item-options');
    assert.match(needRow('i8').treeItem.description, /2 options/);
    answers.info.push((text, buttons) => {
      assert.match(text, /done: Drop the table\? \(option "keep", the default\)\. Its agent is told on its next prompt/);
      assert.deepStrictEqual(buttons, ['Undo', 'Tell the agent now']);
      return undefined;
    });
    await commands['waitingOnYou.done'](needRow('i7'));
    assert.strictEqual(read('items/resolved/i7.json').choice.how, 'default');
    assert.strictEqual(read('signals/s1/i7.json').pending, true);
    assert.match(sessionRow().treeItem.description, /1 to tell the agent/);
    // Done on a need with no default asks for its option; "Tell the agent now" opens its session with the answer typed in.
    vscode.workspace.workspaceFolders = [{ uri: { fsPath: '/w/shop' } }];
    answers.pick.push((items) => { assert.deepStrictEqual(items.map((x) => x.label), ['8080', '9090']); return items[1]; });
    answers.info.push((text, buttons) => buttons[1]);
    executed.length = 0;
    await commands['waitingOnYou.done'](needRow('i8'));
    const i8 = read('items/resolved/i8.json');
    assert.deepStrictEqual([i8.choice.option, i8.choice.how], ['9090', 'picked']);
    assert.deepStrictEqual(executed[0], ['claude-vscode.editor.open', 's1', 'Re "Which port?" (port): I chose "9090".']);
    vscode.workspace.workspaceFolders = [];
    // Delay a need with a default: the form says the default applies for now. Then choose another one from Folders.
    let delayRows = null;
    answers.pick.push((items) => { delayRows = items; return row('field:delayed_to')(items); }, row('save'));
    answers.input.push(() => '2999-01-01');
    await commands['waitingOnYou.delay'](needRow('i9'));
    assert.match(delayRows[0].description, /for now: wait \(the default\)/);
    assert.deepStrictEqual([read('items/open/i9.json').choice.how, read('signals/s1/i9.json').event], ['for-now', 'delayed']);
    const delayedRow = walk(trees['waitingOnYou.folders']).find((r) => r.kind === 'item' && r.it.id === 'i9');
    assert.strictEqual(delayedRow.treeItem.contextValue, 'fitem-options');
    assert.match(delayedRow.treeItem.description, /option "wait" for now, the default/);
    answers.pick.push((items) => items.find((x) => x.option === 'ship'));
    await commands['waitingOnYou.choose'](delayedRow);
    const i9 = read('items/resolved/i9.json');
    assert.deepStrictEqual([i9.choice.option, i9.choice.how], ['ship', 'picked']);
    // The form to Done has an Option row.
    let doneRows = null;
    answers.pick.push(row('done'), (items) => { doneRows = items; return row('option')(items); }, (items) => items.find((x) => x.option === 'remove'), row('save'));
    await commands['waitingOnYou.moveToFolder'](needRow('i10'));
    assert.match(doneRows.find((x) => x.id === 'option').description, /keep \(the default\)/);
    const i10 = read('items/resolved/i10.json');
    assert.deepStrictEqual([i10.choice.option, i10.choice.how], ['remove', 'picked']);
    assert.ok(commands['waitingOnYou.choose'], 'waitingOnYou.choose is registered');
    // The previews show the options, the choice, and what waits to be told to the agent.
    const preview = (type, id) => trees.previews.provideTextDocumentContent(vscode.Uri.parse(`waiting-on-you:/${type}/${id}.md`));
    const i7md = preview('item', 'i7');
    assert.match(i7md, /\*\*Options:\*\* \*\*keep\*\* \(default\) · drop/);
    assert.match(i7md, /\*\*Choice:\*\* option "keep", the default/);
    assert.match(i7md, /Its agent is told on its next prompt: done\./);
    assert.match(preview('session', 's1'), /## To tell the agent \(4\)/);
    // Restore a need whose option was picked, then Undo: the picked option comes back, not the default.
    const doneRow = walk(trees['waitingOnYou.folders']).find((r) => r.kind === 'item' && r.it.id === 'i8');
    assert.strictEqual(doneRow.treeItem.contextValue, 'fitem-resolved');
    answers.info.push((text, buttons) => { assert.match(text, /moved to Inbox/); return buttons[0]; });
    await commands['waitingOnYou.restore'](doneRow);
    const undone8 = read('items/resolved/i8.json');
    assert.deepStrictEqual([undone8.choice.option, undone8.choice.how], ['9090', 'picked']);
    // A whole session to Done: a need with options and no default asks for its option.
    decision('i11', 'theme', 'Which theme?', ['light', 'dark'], '');
    decision('i12', 'cache', 'Keep the cache?', ['keep', 'clear'], 'keep');
    for (const id of ['i11', 'i12']) write(`items/open/${id}.json`, { ...read(`items/open/${id}.json`), project: 'Blog', session: 's3' });
    await commands['waitingOnYou.refresh']();
    const s3row = walk(trees['waitingOnYou.needs']).find((r) => r.kind === 'session' && r.e.session.id === 's3');
    answers.pick.push(row('done'), row('save'), (items) => { assert.deepStrictEqual(items.map((x) => x.label), ['light', 'dark']); return items[1]; });
    await commands['waitingOnYou.sessionToFolder'](s3row);
    const i11 = read('items/resolved/i11.json');
    const i12 = read('items/resolved/i12.json');
    assert.deepStrictEqual([i11.choice.option, i11.choice.how, i12.choice.option, i12.choice.how], ['dark', 'picked', 'keep', 'default']);
    // A move within Done: the form's Option row starts at the pick; Undo puts the earlier choice back as it was.
    const doneItemRow = (id) => walk(trees['waitingOnYou.folders']).find((r) => r.kind === 'item' && r.it.id === id);
    let withinRows = null;
    answers.pick.push(row('archived'), row('folder'), row('done'), (items) => { withinRows = items; return row('save')(items); });
    await commands['waitingOnYou.moveToFolder'](doneItemRow('i8'));
    assert.strictEqual(withinRows.find((x) => x.id === 'option').description, '9090', 'the Option row starts at the pick');
    const kept8 = read('items/resolved/i8.json');
    assert.deepStrictEqual([kept8.choice.option, kept8.choice.how], ['9090', 'picked']);
    answers.pick.push(row('archived'), row('folder'), row('done'), row('option'), (items) => items.find((x) => x.option === 'drop'), row('save'));
    answers.info.push((text, buttons) => { assert.match(text, /moved to Done: Drop the table\? \(option "drop", chosen\)/); return buttons[0]; });
    await commands['waitingOnYou.moveToFolder'](doneItemRow('i7'));
    const back7 = read('items/resolved/i7.json');
    assert.deepStrictEqual([back7.choice.option, back7.choice.how], ['keep', 'default'], 'Undo put back the default choice');
    assert.deepStrictEqual(answers, { pick: [], input: [], info: [] }, 'every prepared answer was used');
    assert.deepStrictEqual(errors, [], 'no error was shown');
  } finally {
    for (const s of context.subscriptions) if (s && s.dispose) s.dispose();
    ext.deactivate();
  }
});
