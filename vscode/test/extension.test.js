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
const vscode = {
  EventEmitter, TreeItem, ThemeIcon, ThemeColor, MarkdownString, FileDecoration, Uri,
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  StatusBarAlignment: { Left: 1, Right: 2 },
  Range: class { constructor(...a) { this.a = a; } },
  window: {
    createTreeView: (id, opts) => { trees[id] = opts.treeDataProvider; return { badge: undefined, dispose() {} }; },
    createStatusBarItem: () => ({ show() {}, hide() {}, dispose() {} }),
    createOutputChannel: () => ({ appendLine() {}, show() {}, dispose() {} }),
    registerFileDecorationProvider: (p) => { trees.decorations = p; return disposable; },
    showInformationMessage: () => Promise.resolve(undefined),
    showWarningMessage: () => Promise.resolve(undefined),
    showErrorMessage: () => Promise.resolve(undefined),
    state: { focused: false },
  },
  workspace: {
    getConfiguration: () => ({ get: (k) => settings[k] }),
    registerTextDocumentContentProvider: () => disposable,
    onDidChangeConfiguration: () => disposable,
    workspaceFolders: [],
  },
  commands: {
    registerCommand: (id, fn) => { commands[id] = fn; return disposable; },
    executeCommand: () => Promise.resolve(undefined),
  },
  env: { clipboard: { writeText: () => Promise.resolve() }, openExternal: () => Promise.resolve(true) },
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
    for (const id of ['waitingOnYou.moveToFolder', 'waitingOnYou.delay', 'waitingOnYou.archive', 'waitingOnYou.restore', 'waitingOnYou.newFolder']) {
      assert.ok(commands[id], `${id} is registered`);
    }
  } finally {
    for (const s of context.subscriptions) if (s && s.dispose) s.dispose();
    ext.deactivate();
  }
});
