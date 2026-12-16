'use strict';
// The store rules, shared by the extension and its tests: no `vscode` import here.
// They are the same rules as build_view() in waiting_on_you.py (docs/SPEC.md); the parity test checks it.

const fs = require('fs');
const path = require('path');
const os = require('os');

const STALE_PERMISSION_MS = 5000;
const STATE_ORDER = { permission: 0, waiting: 1, working: 2, none: 3, closed: 4 };
const WIN = process.platform === 'win32';

function defaultHome() {
  return process.env.WAITING_ON_YOU_HOME || path.join(os.homedir(), '.waiting-on-you');
}
function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return null; }
}
function readDir(dir) {
  let names;
  try { names = fs.readdirSync(dir); } catch { return []; }
  return names
    .filter((n) => n.endsWith('.json') && !n.startsWith('.'))
    .sort()
    .map((n) => readJson(path.join(dir, n)))
    .filter((o) => o && typeof o === 'object' && !Array.isArray(o));
}
function safeName(v) { return String(v).replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 120); }
function isoNow() { return new Date().toISOString().replace(/\.\d{3}Z$/, 'Z'); }
function parseIso(s) { const t = Date.parse(s || ''); return Number.isNaN(t) ? 0 : t; }
function age(s, now = Date.now()) {
  const t = parseIso(s);
  if (!t) return '?';
  const secs = Math.max(0, Math.floor((now - t) / 1000));
  if (secs < 60) return `${secs}s`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h`;
  return `${Math.floor(secs / 86400)}d`;
}
function cleanPath(p, win = WIN) {
  let s = String(p || '').replace(/\\/g, '/');
  const m = win ? /^\/([A-Za-z])(\/|$)/.exec(s) : null;
  if (m) s = `${m[1]}:/${s.slice(3)}`;
  s = s.replace(/\/+/g, '/');
  if (s.length > 1 && s.endsWith('/') && !/^[A-Za-z]:\/$/.test(s)) s = s.replace(/\/+$/, '');
  return s;
}
function pathKey(p, win = WIN) {
  const s = cleanPath(p, win);
  return win || /^[A-Za-z]:/.test(s) ? s.toLowerCase() : s;
}
function sleepMs(ms) { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); }
function renameRetry(src, dst) {
  for (let i = 0; ; i++) {
    try { fs.renameSync(src, dst); return; } catch (e) {
      if (i >= 20 || !['EPERM', 'EBUSY', 'EACCES'].includes(e.code)) throw e;
      sleepMs(50);
    }
  }
}
function writeJsonAtomic(file, obj) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = path.join(path.dirname(file), `.tmp-${process.pid}-${Date.now()}.json`);
  fs.writeFileSync(tmp, JSON.stringify(obj, null, 1), 'utf8');
  renameRetry(tmp, file);
}
function resolveLink(ref, conf) {
  if (/^https?:\/\//.test(ref)) return ref;
  for (const rule of (conf && conf.links) || []) {
    let m;
    try { m = new RegExp(rule.pattern, 'y').exec(ref); } catch { continue; } // 'y': match at the start, like re.match
    if (m) return String(rule.url || '').replace(/\$(\d)/g, (_, d) => m[Number(d)] || '');
  }
  return null;
}
function lowerCompare(a, b) {
  const x = a.toLowerCase();
  const y = b.toLowerCase();
  return x < y ? -1 : x > y ? 1 : 0;
}

function effectiveState(s) {
  const state = s.state || 'waiting';
  if (state === 'permission' && s.transcript) {
    try {
      if (fs.statSync(s.transcript).mtimeMs > parseIso(s.since) + STALE_PERMISSION_MS) return 'working';
    } catch { /* keep the state */ }
  }
  return state;
}

function buildView(home, { idleHours = 12, now = Date.now() } = {}) {
  const cfg = readJson(path.join(home, 'config.json')) || {};
  const confs = Array.isArray(cfg.projects) ? cfg.projects : [];
  const sessions = new Map(readDir(path.join(home, 'sessions')).filter((s) => s.id).map((s) => [s.id, s]));
  const items = readDir(path.join(home, 'items', 'open'));
  const idleMs = Number(idleHours) * 3600000;
  const bySession = new Map();
  for (const it of items) {
    const sid = it.session && sessions.has(it.session) ? it.session : '';
    if (!bySession.has(sid)) bySession.set(sid, []);
    bySession.get(sid).push(it);
  }
  const projects = new Map();
  const entryFor = (name, root) => {
    if (!projects.has(name)) {
      const conf = confs.find((p) => p.name === name);
      projects.set(name, { name, root: (conf && conf.root) || root || '', conf, sessions: [], count: 0 });
    }
    return projects.get(name);
  };
  for (const [sid, s] of sessions) {
    const state = effectiveState(s);
    const its = (bySession.get(sid) || []).sort((a, b) => (String(a.created) < String(b.created) ? -1 : String(a.created) > String(b.created) ? 1 : 0));
    const recent = now - parseIso(s.updated) < idleMs;
    if (!(its.length || state === 'permission' || (state === 'waiting' && recent))) continue;
    const e = entryFor(s.project || '?', s.root);
    e.sessions.push({ session: s, state, items: its });
    e.count += its.length + (state === 'permission' ? 1 : 0);
  }
  for (const it of bySession.get('') || []) {
    const e = entryFor(it.project || '?', '');
    let orphan = e.sessions.find((x) => !x.session.id);
    if (!orphan) {
      orphan = { session: { id: '', label: 'no session', title: '', project: e.name }, state: 'none', items: [] };
      e.sessions.push(orphan);
    }
    orphan.items.push(it);
    e.count += 1;
  }
  for (const e of projects.values()) {
    e.sessions.sort((a, b) => (STATE_ORDER[a.state] ?? 5) - (STATE_ORDER[b.state] ?? 5)
      || b.items.length - a.items.length
      || parseIso(b.session.updated) - parseIso(a.session.updated));
  }
  const list = [...projects.values()].sort((a, b) => b.count - a.count || lowerCompare(a.name, b.name));
  return { count: list.reduce((n, p) => n + p.count, 0), projects: list, confs, known: sessions.size + items.length };
}

function summarize(view) {
  return {
    count: view.count,
    projects: view.projects.map((p) => ({
      name: p.name,
      count: p.count,
      sessions: p.sessions.map((e) => ({ id: e.session.id || '', state: e.state, items: e.items.map((i) => i.id) })),
    })),
  };
}

function globToRegex(glob, win = WIN) {
  let re = '';
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === '*') {
      if (glob[i + 1] === '*') {
        re += '.*';
        i++;
        if (glob[i + 1] === '/') i++;
      } else re += '[^/]*';
    } else if (c === '?') re += '[^/]';
    else re += c.replace(/[.+^${}()|[\]\\]/g, '\\$&');
  }
  return new RegExp(`^${re}$`, win ? 'i' : '');
}

function listDocs(root, glob, limit = 15) {
  const g = cleanPath(glob);
  const segs = g.split('/');
  const first = segs.findIndex((s) => /[*?]/.test(s));
  const base = first < 0 ? segs.slice(0, -1).join('/') : segs.slice(0, first).join('/');
  const deep = segs.includes('**');
  const depth = first < 0 ? 1 : segs.length - first;
  const re = globToRegex(g);
  const out = [];
  let seen = 0;
  const walk = (rel, level) => {
    if (seen > 5000) return;
    let ents;
    try { ents = fs.readdirSync(path.join(root, rel), { withFileTypes: true }); } catch { return; }
    for (const d of ents) {
      if (d.name.startsWith('.') || d.name === 'node_modules') continue;
      const r = rel ? `${rel}/${d.name}` : d.name;
      seen++;
      if (d.isDirectory()) {
        if (deep ? level < 8 : level < depth) walk(r, level + 1);
      } else if (re.test(r)) {
        try { out.push({ rel: r, mtime: fs.statSync(path.join(root, r)).mtimeMs }); } catch { /* gone */ }
      }
    }
  };
  walk(base, 1);
  return out.sort((a, b) => b.mtime - a.mtime).slice(0, limit);
}

// Moves an item file between items/open and items/resolved, as waiting_on_you.py does: nothing is deleted.
function moveItem(home, id, fromStatus, toStatus, update) {
  const src = path.join(home, 'items', fromStatus, `${safeName(id)}.json`);
  const cur = readJson(src);
  if (!cur) return null;
  const now = isoNow();
  if (!Array.isArray(cur.history)) cur.history = [];
  update(cur, now);
  cur.updated = now;
  writeJsonAtomic(src, cur);
  const dst = path.join(home, 'items', toStatus, `${safeName(id)}.json`);
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  renameRetry(src, dst);
  return cur;
}

function resolveItem(home, id, outcome, note, by = 'you') {
  return moveItem(home, id, 'open', 'resolved', (cur, now) => {
    Object.assign(cur, { status: outcome, note: note || '', resolved: now, resolved_by: by });
    cur.history.push({ at: now, what: `${outcome} by ${by}${note ? `: ${note}` : ''}` });
  });
}

function reopenItem(home, id, by = 'you') {
  return moveItem(home, id, 'resolved', 'open', (cur, now) => {
    cur.status = 'open';
    delete cur.resolved;
    cur.history.push({ at: now, what: `reopened by ${by}` });
  });
}

function versionOf(text) {
  const m = /__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"/.exec(text || '');
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}
function newerOrSame(a, b) {
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i];
  return true;
}

// Puts the bundled waiting_on_you.py in <store>/bin, where the hooks run it, unless a newer one is there.
function installCore(home, bundled) {
  const dst = path.join(home, 'bin', 'waiting_on_you.py');
  let mine;
  try { mine = fs.readFileSync(bundled, 'utf8'); } catch { return null; }
  let theirs = null;
  try { theirs = fs.readFileSync(dst, 'utf8'); } catch { /* not there yet */ }
  if (theirs === mine) return dst;
  const a = versionOf(mine);
  const b = versionOf(theirs);
  if (theirs && a && b && !newerOrSame(a, b)) return dst;
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  const tmp = path.join(path.dirname(dst), '.tmp-waiting_on_you.py');
  fs.writeFileSync(tmp, mine, 'utf8');
  renameRetry(tmp, dst);
  return dst;
}

// ------------------------------------------------------------------ appearance helpers

// Friendly colour names for settings and folders; anything else is taken as a VS Code theme colour id.
const COLOR_NAMES = {
  red: 'charts.red', orange: 'charts.orange', yellow: 'charts.yellow', green: 'charts.green',
  blue: 'charts.blue', purple: 'charts.purple', gray: 'disabledForeground', grey: 'disabledForeground',
};
function colorId(color) {
  if (!color) return '';
  const c = String(color).trim();
  if (c.toLowerCase() === 'none') return '';
  return COLOR_NAMES[c.toLowerCase()] || c;
}

// Fills {placeholders}. A literal made only of separators (": ", " · ", "(", ...) next to an empty
// value is dropped, so "{label}: {title}" with no title reads "main", not "main: ".
function fillTemplate(template, values) {
  const parts = String(template || '').split(/(\{\w+\})/);
  const out = parts.map((part, i) => {
    if (i % 2 === 0) return part;
    const v = values[part.slice(1, -1)];
    return v === undefined || v === null ? '' : String(v);
  });
  for (let i = 0; i < parts.length; i += 2) {
    const lit = out[i];
    if (!lit.trim() || !/^[\s·|:,;/()\[\]-]+$/.test(lit)) continue;
    const prevEmpty = i > 0 && out[i - 1] === '';
    const nextEmpty = i < parts.length - 1 && out[i + 1] === '';
    if (prevEmpty || nextEmpty) out[i] = '';
  }
  return out.join('').replace(/\s+/g, ' ').trim();
}

function badgeText(n) {
  const v = Number(n) || 0;
  if (v <= 0) return '';
  return v > 99 ? '99' : String(v);
}

module.exports = {
  STATE_ORDER, defaultHome, readJson, readDir, safeName, isoNow, parseIso, age, cleanPath, pathKey,
  resolveLink, effectiveState, buildView, summarize, globToRegex, listDocs, moveItem, resolveItem,
  reopenItem, installCore, versionOf, colorId, fillTemplate, badgeText,
};
