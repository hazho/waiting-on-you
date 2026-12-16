'use strict';
// node --test vscode/test   (Node 18 or later; no packages)
// With PARITY_DIR set (python tests/parity_fixture.py DIR), it also checks the view against the Python side.

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const m = require('../model');

test('paths', () => {
  assert.strictEqual(m.cleanPath('/d/Work/x/', true), 'd:/Work/x');
  assert.strictEqual(m.cleanPath('D:\\Work\\wt-1', true), 'D:/Work/wt-1');
  assert.strictEqual(m.cleanPath('/a/b/', false), '/a/b');
  assert.strictEqual(m.pathKey('D:/Work', false), 'd:/work');
});

test('links match at the start, like re.match', () => {
  const conf = { links: [{ pattern: '#(\\d+)$', url: 'https://kb/$1' }, { pattern: '^x(\\d)$', url: 'https://x/$1/$5' }] };
  assert.strictEqual(m.resolveLink('#12', conf), 'https://kb/12');
  assert.strictEqual(m.resolveLink('a #12', conf), null);
  assert.strictEqual(m.resolveLink('x3', conf), 'https://x/3/');
  assert.strictEqual(m.resolveLink('https://a.b', null), 'https://a.b');
});

test('glob', () => {
  assert.ok(m.globToRegex('plans/*.md', false).test('plans/a.md'));
  assert.ok(!m.globToRegex('plans/*.md', false).test('plans/x/a.md'));
  assert.ok(m.globToRegex('docs/**/*.md', false).test('docs/a/b/c.md'));
});

test('items move, never vanish', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  fs.mkdirSync(path.join(home, 'items', 'open'), { recursive: true });
  fs.writeFileSync(path.join(home, 'items', 'open', 'i1.json'), JSON.stringify({ id: 'i1', title: 'T', status: 'open' }));
  const done = m.resolveItem(home, 'i1', 'done', 'yes');
  assert.strictEqual(done.status, 'done');
  assert.ok(fs.existsSync(path.join(home, 'items', 'resolved', 'i1.json')));
  assert.ok(!fs.existsSync(path.join(home, 'items', 'open', 'i1.json')));
  assert.strictEqual(m.resolveItem(home, 'i1', 'done', ''), null);
  const back = m.reopenItem(home, 'i1');
  assert.strictEqual(back.status, 'open');
  assert.deepStrictEqual(back.history.map((h) => h.what), ['done by you: yes', 'reopened by you']);
});

test('installCore keeps a newer copy', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const src = path.join(home, 'bundled.py');
  fs.writeFileSync(src, '__version__ = "0.2.0"\n');
  const dst = m.installCore(home, src);
  assert.strictEqual(fs.readFileSync(dst, 'utf8'), '__version__ = "0.2.0"\n');
  fs.writeFileSync(dst, '__version__ = "0.3.0"\n');
  m.installCore(home, src);
  assert.strictEqual(fs.readFileSync(dst, 'utf8'), '__version__ = "0.3.0"\n');
  fs.writeFileSync(dst, '__version__ = "0.1.0"\n');
  m.installCore(home, src);
  assert.strictEqual(fs.readFileSync(dst, 'utf8'), '__version__ = "0.2.0"\n');
});

test('templates drop separators next to empty values', () => {
  assert.strictEqual(m.fillTemplate('{label}: {title}', { label: 'main', title: '' }), 'main');
  assert.strictEqual(m.fillTemplate('{label}: {title}', { label: 'main', title: 'fix it' }), 'main: fix it');
  assert.strictEqual(m.fillTemplate('{kind} · {age}', { kind: '', age: '4m' }), '4m');
  assert.strictEqual(m.fillTemplate('{state} {age}{tool}', { state: 'idle', age: '2m', tool: ' · Codex' }), 'idle 2m · Codex');
  assert.strictEqual(m.fillTemplate('{name} ({count})', { name: 'Shop', count: '' }), 'Shop');
  assert.strictEqual(m.fillTemplate('{count} waiting', { count: 3 }), '3 waiting');
  assert.strictEqual(m.fillTemplate('[{unknown}] {title}', { title: 'x' }), 'x');
});

test('colours and badges', () => {
  assert.strictEqual(m.colorId('Blue'), 'charts.blue');
  assert.strictEqual(m.colorId('errorForeground'), 'errorForeground');
  assert.strictEqual(m.colorId(''), '');
  assert.strictEqual(m.colorId('none'), '');
  assert.strictEqual(m.badgeText(0), '');
  assert.strictEqual(m.badgeText(7), '7');
  assert.strictEqual(m.badgeText(250), '99');
});

test('dates', () => {
  assert.strictEqual(m.parseDate('tomorrow', '2026-12-31'), '2027-01-01');
  assert.strictEqual(m.parseDate('3d', '2026-12-30'), '2027-01-02');
  assert.strictEqual(m.parseDate('2w', '2026-12-01'), '2026-12-15');
  assert.strictEqual(m.parseDate('2026-02-03'), '2026-02-03');
  assert.throws(() => m.parseDate('2026-02-30'));
  assert.throws(() => m.parseDate('next friday'));
});

test('folders: built-ins, overrides, own folders', () => {
  const folders = m.loadFolders({ folders: [{ id: 'delayed', name: 'Later', counts: true, fields: [{ key: 'who', type: 'text' }] },
    { id: 'vendor', name: 'Waiting for vendor' }] });
  assert.deepStrictEqual(folders.map((f) => f.id), ['delayed', 'done', 'archived', 'vendor']);
  assert.strictEqual(folders[0].name, 'Later');
  assert.strictEqual(folders[0].counts, false);
  assert.deepStrictEqual(folders[0].fields.map((f) => f.key), ['delayed_to', 'reason', 'who']);
  assert.strictEqual(m.findFolder(folders, 'waiting FOR vendor').id, 'vendor');
  assert.deepStrictEqual(m.parseFieldSpec('eta:date:ETA!'), { key: 'eta', label: 'ETA', type: 'date', required: true });
  assert.deepStrictEqual(m.parseFieldSpec('size:choice=s|m').choices, ['s', 'm']);
  assert.throws(() => m.parseFieldSpec('bad key'));
});

test('move to folders, delay, resolve and back', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  fs.mkdirSync(path.join(home, 'items', 'open'), { recursive: true });
  const put = (id, extra = {}) => fs.writeFileSync(path.join(home, 'items', 'open', `${id}.json`),
    JSON.stringify({ id, title: id, status: 'open', session: '', project: 'P', created: `2026-12-16T00:00:0${id.length}Z`, ...extra }));
  put('a');
  put('bb', { priority: 'urgent' });
  assert.throws(() => m.moveToFolder(home, 'a', 'delayed', {}));
  m.moveToFolder(home, 'a', 'Delayed', { delayed_to: '2999-01-01', reason: 'later' });
  let view = m.buildView(home);
  assert.deepStrictEqual(view.projects[0].sessions[0].items.map((i) => i.id), ['bb']);
  assert.deepStrictEqual(view.folders.find((f) => f.id === 'delayed'), { id: 'delayed', name: 'Delayed', color: 'yellow', icon: 'watch', count: 1, back: 0 });
  view = m.buildView(home, { today: '3000-01-01' });
  const items = view.projects[0].sessions[0].items;
  assert.deepStrictEqual(items.map((i) => i.id), ['bb', 'a']);
  assert.strictEqual(items[1]._flags.back, true);
  const done = m.moveToFolder(home, 'a', 'done', { note: 'shipped' });
  assert.deepStrictEqual([done.status, done.folder, done.note], ['done', 'done', 'shipped']);
  assert.ok(fs.existsSync(path.join(home, 'items', 'resolved', 'a.json')));
  assert.deepStrictEqual(m.folderItems(home, 'done').items.map((i) => i.id), ['a']);
  const back = m.moveToFolder(home, 'a', 'inbox');
  assert.deepStrictEqual([back.status, back.folder], ['open', '']);
  m.linkItem(home, 'bb', ['a', 'bb']);
  view = m.buildView(home);
  const bb = view.projects[0].sessions[0].items.find((i) => i.id === 'bb');
  assert.deepStrictEqual(bb._flags.blocked_by, ['a']);
  m.editItem(home, 'a', { due: '2000-01-01', priority: 'low' });
  view = m.buildView(home);
  assert.strictEqual(view.projects[0].sessions[0].items.find((i) => i.id === 'a')._flags.overdue, true);
  const f = m.addFolder(home, { name: 'Waiting for vendor', color: 'purple', fields: [m.parseFieldSpec('eta:date')] });
  assert.strictEqual(f.id, 'waiting-for-vendor');
  assert.throws(() => m.addFolder(home, { name: 'Waiting for vendor' }));
  assert.throws(() => m.addFolder(home, { name: 'Done' }));
});

test('review fixes: config is never overwritten, folders, numbers, dates', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const cfg = path.join(home, 'config.json');
  fs.writeFileSync(cfg, '{"projects": [{"name": "P", "root": "/p"}],}');
  assert.throws(() => m.addFolder(home, { name: 'X' }), /not valid JSON/);
  assert.strictEqual(fs.readFileSync(cfg, 'utf8'), '{"projects": [{"name": "P", "root": "/p"}],}');
  assert.strictEqual(m.readJson(cfg), null);
  // an open need left in Done by an older version is in the inbox; a resolved need keeps a resolving folder only
  assert.strictEqual(m.folderOf({ status: 'open', folder: 'done' }), '');
  assert.strictEqual(m.folderOf({ status: 'open', folder: 'vendor' }), 'vendor');
  assert.strictEqual(m.folderOf({ status: 'done', folder: 'vendor' }), 'done');
  assert.strictEqual(m.folderOf({ status: 'dismissed' }), 'archived');
  const folders = m.loadFolders({ folders: [{ id: 'later', name: 'someday' }, { id: 'someday', name: 'Someday', fields: { key: 'x' } }] });
  assert.strictEqual(m.findFolder(folders, 'someday').id, 'someday');
  assert.deepStrictEqual(folders.find((f) => f.id === 'someday').fields, []);
  const num = { key: 'n', type: 'number' };
  for (const bad of ['inf', 'nan', '1e400', '0x10', '1_000', 'Infinity']) assert.throws(() => m.parseField(num, bad), new RegExp('not a number'));
  assert.strictEqual(m.parseField(num, '12.5'), 12.5);
  assert.strictEqual(m.parseField(num, '1e3'), 1000);
  assert.throws(() => m.parseDate('20261216'));
  assert.throws(() => m.parseDate('99999999w'), /too far/);
  assert.throws(() => m.applyFields(m.BUILTIN_FOLDERS[0], { delayed_to: null }, {}), /needs/);
});

test('project docs reminder', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z');
  fs.mkdirSync(path.join(home, 'sessions'), { recursive: true });
  for (const [id, project] of [['a', 'Docs'], ['b', 'NoDocs'], ['c', 'Quiet']]) {
    fs.writeFileSync(path.join(home, 'sessions', `${id}.json`), JSON.stringify({ id, project, root: `/w/${id}`, cwd: `/w/${id}`, label: 'main', state: 'waiting', since: now, updated: now }));
  }
  fs.writeFileSync(path.join(home, 'config.json'), JSON.stringify({ projects: [{ name: 'Docs', root: '/w/a', docs: { Plans: 'plans/*.md' } }, { name: 'Quiet', root: '/w/c', docs_reminder: false }] }));
  let view = m.buildView(home);
  const byName = Object.fromEntries(view.projects.map((p) => [p.name, p.reminders.map((r) => r.id)]));
  assert.deepStrictEqual(byName, { Docs: [], NoDocs: ['docs:NoDocs'], Quiet: [] });
  assert.strictEqual(view.count, 0, 'a reminder does not count');
  m.setProjectDocs(home, 'NoDocs', '/w/b', { Notes: 'notes/*.md' });
  view = m.buildView(home);
  assert.deepStrictEqual(view.projects.find((p) => p.name === 'NoDocs').reminders, []);
  fs.writeFileSync(path.join(home, 'config.json'), '{"projects": [],}');
  assert.throws(() => m.setDocsReminder(home, 'X', '/x', false), /not valid JSON/);
  assert.strictEqual(fs.readFileSync(path.join(home, 'config.json'), 'utf8'), '{"projects": [],}');
});

test('same view as the Python side', { skip: !process.env.PARITY_DIR && 'PARITY_DIR not set' }, () => {
  const dir = process.env.PARITY_DIR;
  const expected = JSON.parse(fs.readFileSync(path.join(dir, 'expected.json'), 'utf8'));
  const got = m.summarize(m.buildView(path.join(dir, 'store')));
  assert.deepStrictEqual(got, expected);
});
