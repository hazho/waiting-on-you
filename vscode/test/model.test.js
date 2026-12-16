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

test('same view as the Python side', { skip: !process.env.PARITY_DIR && 'PARITY_DIR not set' }, () => {
  const dir = process.env.PARITY_DIR;
  const expected = JSON.parse(fs.readFileSync(path.join(dir, 'expected.json'), 'utf8'));
  const got = m.summarize(m.buildView(path.join(dir, 'store')));
  assert.deepStrictEqual(got, expected);
});
