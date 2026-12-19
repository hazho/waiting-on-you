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
  assert.deepStrictEqual(view.folders.find((f) => f.id === 'delayed'), { id: 'delayed', name: 'Delayed', color: 'yellow', icon: 'watch', count: 1, back: 0, sessions: 0 });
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

test('a whole session in a folder; note and links on a need', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = m.isoNow();
  const put = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  put('sessions/s1.json', { id: 's1', project: 'P', root: '/p', cwd: '/p', label: 'main', state: 'waiting', since: now, updated: now });
  put('sessions/s2.json', { id: 's2', project: 'P', root: '/p', cwd: '/p', label: 'wt', state: 'waiting', since: now, updated: '2020-01-01T00:00:00Z' });
  for (const id of ['a', 'b']) put(`items/open/${id}.json`, { id, title: id, kind: 'action', status: 'open', session: 's1', project: 'P', created: now, history: [] });
  // everything is checked before anything is written
  assert.throws(() => m.moveSessionToFolder(home, 's1', 'delayed', {}), /Delayed needs Delayed to/);
  assert.throws(() => m.moveSessionToFolder(home, 's1', 'archived', {}, { due: 'someday' }), /not a date/);
  assert.throws(() => m.moveSessionToFolder(home, 's1', 'nowhere', {}), /no folder/);
  assert.throws(() => m.moveSessionToFolder(home, 'nobody', 'delayed', {}), /no session/);
  assert.strictEqual(m.loadSessionFolders(home).size, 0);
  assert.strictEqual(m.readJson(path.join(home, 'items', 'open', 'a.json')).folder, undefined);
  const { record, moved } = m.moveSessionToFolder(home, 's1', 'Delayed', { delayed_to: '2999-01-01' }, { note: 'later', priority: 'high', due: '2999-02-01' });
  assert.deepStrictEqual([record.folder, record.note, moved.sort()], ['delayed', 'later', ['a', 'b']]);
  const a = m.readJson(path.join(home, 'items', 'open', 'a.json'));
  assert.deepStrictEqual([a.folder, a.fields.delayed.delayed_to, a.note, a.priority, a.due], ['delayed', '2999-01-01', 'later', 'high', '2999-02-01']);
  let view = m.buildView(home);
  assert.deepStrictEqual(view.projects, [], 'idle and delayed: out of the list');
  assert.deepStrictEqual(m.summarize(view).folders.delayed, [2, 0, 1]);
  // an idle session that comes back from Delayed shows, however long it has been idle; it does not count
  m.moveSessionToFolder(home, 's2', 'delayed', { delayed_to: '2000-01-01' });
  view = m.buildView(home);
  const s2 = view.projects[0].sessions.find((e) => e.session.id === 's2');
  assert.deepStrictEqual([s2.folder, s2.back, view.count], ['delayed', true, 0]);
  assert.deepStrictEqual(m.folderSessions(home, 'delayed').map((r) => r.session).sort(), ['s1', 's2']);
  m.moveSessionToFolder(home, 's1', 'inbox', {});
  assert.strictEqual(m.readJson(path.join(home, 'items', 'open', 'a.json')).folder, '');
  assert.strictEqual(m.loadSessionFolders(home).get('s1').folder, '');
  m.editItem(home, 'a', { note: 'n', depends_on: ['b', 'a', 'b'], related_to: [] });
  const edited = m.readJson(path.join(home, 'items', 'open', 'a.json'));
  assert.deepStrictEqual([edited.note, edited.depends_on, edited.related_to], ['n', ['b'], []]);
});

test('attach a need to a session', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = m.isoNow();
  const put = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  put('sessions/s1.json', { id: 's1', project: 'P', root: '/p', cwd: '/p', label: 'main', state: 'waiting', since: now, updated: now });
  put('items/open/n.json', { id: 'n', title: 'Which port?', kind: 'answer', status: 'open', session: '', project: 'P', created: now, history: [] });
  assert.strictEqual(m.buildView(home).projects[0].sessions.find((e) => !e.session.id).items[0].id, 'n');
  assert.throws(() => m.attachItem(home, 'n', 'nobody'), /no session/);
  const it = m.attachItem(home, 'n', 's1');
  assert.strictEqual(it.session, 's1');
  assert.match(it.history[it.history.length - 1].what, /attached to session main/);
  const e = m.buildView(home).projects[0].sessions.find((x) => x.session.id === 's1');
  assert.deepStrictEqual(e.items.map((i) => i.id), ['n']);
  assert.strictEqual(m.attachItem(home, 'gone', 's1'), null);
});

test('0.3.0 review fixes: hand edits do not break the view or get overwritten', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = m.isoNow();
  const put = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  const cfg = path.join(home, 'config.json');
  put('config.json', { projects: [null, 'x', { name: 'P', root: '/p' }] });
  put('sessions/s1.json', { id: 's1', project: 'P', root: '/p', cwd: '/p', label: 'main', state: 'waiting', since: now, updated: now });
  put('session-folders/s1.json', { session: 's1', folder: ['x'], fields: [1] });
  put('session-folders/b.json', { session: 's2', folder: 'delayed', fields: { delayed: ['x'] } });
  put('session-folders/c.json', { folder: 'delayed' });
  let view = m.buildView(path.join(home));
  assert.deepStrictEqual(view.projects.map((p) => p.name), ['P']);
  assert.strictEqual(view.projects[0].sessions[0].folder, '');
  assert.deepStrictEqual(m.summarize(view).folders.delayed, [0, 0, 1]);
  const { record } = m.moveSessionToFolder(home, 's1', 'delayed', { delayed_to: '2999-01-01' });
  assert.deepStrictEqual(record.fields, { delayed: { delayed_to: '2999-01-01' } });
  fs.writeFileSync(cfg, '{"projects": null}');
  view = m.buildView(home);
  assert.strictEqual(view.confs.length, 0);
  fs.writeFileSync(cfg, '{"projects": {"a": 1}}');
  assert.throws(() => m.setDocsReminder(home, 'P', '/p', false), /not a list/);
  assert.throws(() => m.addFolder(home, { name: 'X' }), /not a list/);
  assert.strictEqual(fs.readFileSync(cfg, 'utf8'), '{"projects": {"a": 1}}');
  assert.deepStrictEqual(m.projectConfs({ projects: {} }), []);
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

test('options with a default; Done and Delayed record a choice; the agent is told', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = m.isoNow();
  const put = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  const sig = (id) => m.readSignal(home, 's1', id);
  delete process.env.WAITING_ON_YOU_SESSION;
  put('sessions/s1.json', { id: 's1', project: 'P', root: '/p', cwd: '/p', label: 'main', state: 'waiting', since: now, updated: now });
  const need = (id, extra = {}) => put(`items/open/${id}.json`, {
    id, key: `k-${id}`, title: id, kind: 'decision', status: 'open', session: 's1', project: 'P', created: now, history: [],
    options: ['keep', 'drop'], default: 'keep', ...extra,
  });
  for (const id of ['a', 'b', 'e']) need(id);
  need('c', { default: '' });
  // a hand edit: entries that are not text are skipped, a default that is not an option is none
  assert.deepStrictEqual(m.itemOptions({ options: ['x', 3, null, 'x', ''] }), ['x']);
  assert.strictEqual(m.itemDefault({ options: ['x'], default: 'y' }), '');
  // checked before anything is written
  assert.throws(() => m.resolveItem(home, 'a', 'done', '', 'you', 'rename'), /not an option/);
  assert.throws(() => m.resolveItem(home, 'a', 'dismissed', '', 'you', 'keep'), /only when a need is done/);
  assert.throws(() => m.moveToFolder(home, 'a', 'archived', {}, 'you', undefined, { option: 'keep' }), /only when a need is done/);
  assert.ok(fs.existsSync(path.join(home, 'items', 'open', 'a.json')));
  assert.strictEqual(sig('a'), null);
  // Done records the default; the signal waits for the agent
  const a = m.resolveItem(home, 'a', 'done', '');
  assert.deepStrictEqual([a.choice.option, a.choice.how, a.choice.by], ['keep', 'default', 'you']);
  assert.match(a.history[a.history.length - 1].what, /^done by you \(option "keep", the default\)$/);
  assert.deepStrictEqual([sig('a').event, sig('a').pending, sig('a').told, sig('a').choice.option], ['done', true, '', 'keep']);
  // an option picked (the form's way), and a need with no default
  const b = m.moveToFolder(home, 'b', 'done', {}, 'you', undefined, { option: 'drop' });
  assert.deepStrictEqual([b.choice.option, b.choice.how], ['drop', 'picked']);
  assert.strictEqual(m.resolveItem(home, 'c', 'done', 'n').choice, undefined);
  let view = m.buildView(home);
  assert.strictEqual(view.projects[0].sessions[0].decisions, 3);
  assert.strictEqual(m.summarize(view).projects[0].sessions[0].decisions, 3);
  assert.deepStrictEqual(m.pendingSignals(home, 's1').map((x) => x.item).sort(), ['a', 'b', 'c']);
  // Delayed records the default for now
  const e = m.moveToFolder(home, 'e', 'delayed', { delayed_to: '2999-01-01', reason: 'later' });
  assert.deepStrictEqual([e.choice.option, e.choice.how, e.choice.until], ['keep', 'for-now', '2999-01-01']);
  assert.deepStrictEqual([sig('e').event, sig('e').until, sig('e').note, sig('e').pending], ['delayed', '2999-01-01', 'later', true]);
  // taken back before the agent was told: withdrawn
  assert.strictEqual(m.moveToFolder(home, 'e', 'inbox', {}).choice, undefined);
  assert.deepStrictEqual([sig('e').event, sig('e').pending, sig('e').told], ['reopened', false, '']);
  // reopened after the agent was told: it is told the earlier answer no longer stands
  put('signals/s1/a.json', { ...sig('a'), pending: false, told: now });
  assert.strictEqual(m.reopenItem(home, 'a').choice, undefined);
  assert.deepStrictEqual([sig('a').event, sig('a').was, sig('a').pending], ['reopened', 'done', true]);
  // a need with no session has no agent to tell; the session's own agent needs no signal
  put('items/open/f.json', { id: 'f', title: 'f', status: 'open', session: '', project: 'P', created: now, history: [] });
  m.resolveItem(home, 'f', 'done', '');
  assert.deepStrictEqual(fs.readdirSync(path.join(home, 'signals')), ['s1']);
  need('g');
  process.env.WAITING_ON_YOU_SESSION = 's1';
  try { m.resolveItem(home, 'g', 'done', ''); } finally { delete process.env.WAITING_ON_YOU_SESSION; }
  assert.deepStrictEqual([sig('g').event, sig('g').pending, Boolean(sig('g').told)], ['done', false, true], 'its own change: written as told');
  m.reopenItem(home, 'g');
  assert.deepStrictEqual([sig('g').event, sig('g').was, sig('g').pending], ['reopened', 'done', true], 'then the user brings it back: told');
  assert.strictEqual(m.choiceWords({ option: 'keep', how: 'for-now' }), 'option "keep" for now, the default');
});

test('what the agent knew survives an untold signal; a pick and a note go with the move', () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'woy-'));
  const now = m.isoNow();
  const put = (rel, obj) => { fs.mkdirSync(path.dirname(path.join(home, rel)), { recursive: true }); fs.writeFileSync(path.join(home, rel), JSON.stringify(obj)); };
  const sig = (id) => m.readSignal(home, 's1', id);
  const told = (id) => put(`signals/s1/${id}.json`, { ...sig(id), pending: false, told: now });
  delete process.env.WAITING_ON_YOU_SESSION;
  put('sessions/s1.json', { id: 's1', project: 'P', root: '/p', cwd: '/p', label: 'main', state: 'waiting', since: now, updated: now });
  const need = (id, extra = {}) => put(`items/open/${id}.json`, {
    id, key: `k-${id}`, title: id, kind: 'decision', status: 'open', session: 's1', project: 'P', created: now, history: [],
    options: ['keep', 'drop'], default: 'keep', ...extra,
  });
  need('a');
  m.resolveItem(home, 'a', 'done', '');
  told('a'); // the agent knows: done, "keep"
  m.reopenItem(home, 'a');
  m.resolveItem(home, 'a', 'done', '', 'you', 'drop'); // pending done overwrites the pending reopened
  assert.strictEqual(sig('a').known, 'done');
  m.moveToFolder(home, 'a', 'inbox', {}); // Undo
  assert.deepStrictEqual([sig('a').event, sig('a').was, sig('a').pending], ['reopened', 'done', true]);
  // a picked option stays while the need stays done; a note given with the move reaches the signal
  need('b');
  m.resolveItem(home, 'b', 'done', '', 'you', 'drop');
  const b = m.moveToFolder(home, 'b', 'done', { note: 'and the backups' });
  assert.deepStrictEqual([b.choice.option, b.choice.how, sig('b').note], ['drop', 'picked', 'and the backups']);
  m.moveToFolder(home, 'b', 'inbox', {});
  m.moveToFolder(home, 'b', 'archived', {}, 'you', undefined, { note: 'a copy of #12' });
  assert.deepStrictEqual([sig('b').event, sig('b').note, m.readJson(path.join(home, 'items', 'resolved', 'b.json')).note], ['archived', 'a copy of #12', 'a copy of #12']);
  // a whole session to Done: an option per need, checked before anything is written; the note goes with each move
  need('c', { default: '', options: ['x', 'y'] });
  need('d');
  assert.throws(() => m.moveSessionToFolder(home, 's1', 'done', {}, { picks: { c: 'keep' } }), /not an option/);
  assert.ok(fs.existsSync(path.join(home, 'items', 'open', 'd.json')), 'nothing was written');
  m.moveSessionToFolder(home, 's1', 'done', {}, { picks: { c: 'y' }, note: 'all set' });
  const c = m.readJson(path.join(home, 'items', 'resolved', 'c.json'));
  const d = m.readJson(path.join(home, 'items', 'resolved', 'd.json'));
  assert.deepStrictEqual([c.choice.option, c.choice.how, d.choice.how, sig('d').note], ['y', 'picked', 'default', 'all set']);
  // a pick stays only within Done: a stale pick on an open need (an older writer keeps it) gives the default;
  // keep: false (an Undo that puts back a default choice) gives the default within Done too
  const pick = (it) => [it.choice.option, it.choice.how];
  need('e', { choice: { option: 'drop', how: 'picked' } });
  assert.deepStrictEqual(pick(m.resolveItem(home, 'e', 'done', '')), ['keep', 'default']);
  m.moveToFolder(home, 'e', 'done', {}, 'you', undefined, { option: 'drop' });
  assert.deepStrictEqual(pick(m.moveToFolder(home, 'e', 'done', {})), ['drop', 'picked']);
  assert.deepStrictEqual(pick(m.moveToFolder(home, 'e', 'done', {}, 'you', undefined, { keep: false })), ['keep', 'default']);
});

test('same view as the Python side', { skip: !process.env.PARITY_DIR && 'PARITY_DIR not set' }, () => {
  const dir = process.env.PARITY_DIR;
  const expected = JSON.parse(fs.readFileSync(path.join(dir, 'expected.json'), 'utf8'));
  const got = m.summarize(m.buildView(path.join(dir, 'store')));
  assert.deepStrictEqual(got, expected);
});
