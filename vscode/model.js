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
  try { return readJsonStrict(file); } catch { return null; }
}
// Like readJson, but a file that exists and cannot be read or parsed (after a few tries) throws.
function readJsonStrict(file) {
  for (let i = 0; ; i++) {
    let text;
    try {
      text = fs.readFileSync(file, 'utf8');
    } catch (e) {
      if (e.code === 'ENOENT') return null;
      if (i >= 4) throw e;
      sleepMs(30);
      continue;
    }
    try { return JSON.parse(text); } catch (e) {
      if (i >= 4) throw new Error(`${file} is not valid JSON; fix it first (nothing was changed)`);
      sleepMs(30);
    }
  }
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

// ------------------------------------------------------------------ folders, fields, links (same rules as waiting_on_you.py)

const PRIORITIES = ['urgent', 'high', 'normal', 'low'];
const PRIORITY_RANK = { urgent: 0, high: 1, normal: 2, low: 3 };
const FIELD_TYPES = ['text', 'date', 'number', 'choice'];
const INBOX = 'inbox';
const BUILTIN_FOLDERS = [
  {
    id: 'delayed', name: 'Delayed', color: 'yellow', icon: 'watch', builtin: true, counts: false,
    until: 'delayed_to', description: 'Not now. It comes back on its date.',
    fields: [{ key: 'delayed_to', label: 'Delayed to', type: 'date', required: true },
      { key: 'reason', label: 'Reason', type: 'text' }],
  },
  {
    id: 'done', name: 'Done', color: 'green', icon: 'check', builtin: true, counts: false,
    resolves: 'done', description: 'Finished.', fields: [{ key: 'note', label: 'Note', type: 'text' }],
  },
  {
    id: 'archived', name: 'Archived', color: 'gray', icon: 'archive', builtin: true, counts: false,
    resolves: 'archived', description: 'Kept, out of sight.', fields: [{ key: 'reason', label: 'Reason', type: 'text' }],
  },
];
const RESOLVED_FOLDER = { done: 'done', archived: 'archived', dismissed: 'archived' };
const RESOLVING = new Set(BUILTIN_FOLDERS.filter((f) => f.resolves).map((f) => f.id));
const NUMBER_RE = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const MAX_RELATIVE_DAYS = 36500;

function pad2(n) { return String(n).padStart(2, '0'); }
function dateIso(d) { return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`; }
function todayIso() { return dateIso(new Date()); }

function parseDate(value, today) {
  const v = String(value).trim().toLowerCase();
  const base = today ? new Date(`${today}T00:00:00`) : new Date();
  const plus = (days) => { const d = new Date(base.getFullYear(), base.getMonth(), base.getDate() + days); return dateIso(d); };
  if (v === 'today') return plus(0);
  if (v === 'tomorrow') return plus(1);
  const m = /^\+?(\d+)\s*([dw])$/.exec(v);
  if (m) {
    const days = Number(m[1]) * (m[2] === 'w' ? 7 : 1);
    if (days > MAX_RELATIVE_DAYS) throw new Error(`too far ahead: "${value}" (at most ${MAX_RELATIVE_DAYS} days)`);
    return plus(days);
  }
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v);
  if (iso) {
    const d = new Date(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]));
    if (dateIso(d) === v) return v;
  }
  throw new Error(`not a date: "${value}" (use YYYY-MM-DD, today, tomorrow, 3d or 2w)`);
}

function loadFolders(cfg) {
  const byId = new Map(BUILTIN_FOLDERS.map((f) => [f.id, JSON.parse(JSON.stringify(f))]));
  const order = BUILTIN_FOLDERS.map((f) => f.id);
  for (const f of (cfg && Array.isArray(cfg.folders) ? cfg.folders : [])) {
    if (!f || typeof f !== 'object' || !f.id) continue;
    const id = String(f.id);
    const base = byId.get(id);
    const fields = cleanFields(f.fields);
    if (base && base.builtin) {
      for (const k of ['name', 'color', 'icon', 'description', 'depends_on', 'related_to']) if (k in f) base[k] = f[k];
      const known = new Set(base.fields.map((x) => x.key));
      base.fields = base.fields.concat(fields.filter((x) => !known.has(x.key)));
      continue;
    }
    const entry = { name: id, color: '', icon: 'folder', description: '', counts: true, fields: [], depends_on: [], related_to: [], ...f };
    entry.fields = fields;
    for (const k of ['depends_on', 'related_to']) {
      entry[k] = Array.isArray(entry[k]) ? entry[k].filter((x) => typeof x === 'string' || typeof x === 'number').map(String) : [];
    }
    delete entry.resolves;
    entry.builtin = false;
    byId.set(id, entry);
    if (!order.includes(id)) order.push(id);
  }
  return order.map((id) => byId.get(id));
}

function cleanFields(value) {
  return Array.isArray(value) ? value.filter((x) => x && typeof x === 'object' && typeof x.key === 'string' && x.key) : [];
}

function findFolder(folders, ref) {
  const r = String(ref || '').trim().toLowerCase();
  return folders.find((f) => f.id.toLowerCase() === r) || folders.find((f) => String(f.name || '').toLowerCase() === r) || null;
}

// An open need is never in a resolving folder (Done, Archived): if an older version left one there, it is in
// the inbox. A resolved need is in its folder when that folder resolves, else in the folder of its status.
function folderOf(item) {
  const fid = item.folder || '';
  const status = item.status || 'open';
  if (status === 'open') return RESOLVING.has(fid) ? '' : fid;
  return RESOLVING.has(fid) ? fid : (RESOLVED_FOLDER[status] || 'archived');
}

function parseField(field, raw, today) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return '';
  const label = field.label || field.key;
  if (field.type === 'date') return parseDate(raw, today);
  if (field.type === 'number') {
    const text = String(raw).trim();
    const n = NUMBER_RE.test(text) ? Number(text) : NaN;
    if (!Number.isFinite(n)) throw new Error(`${label}: not a number: "${raw}"`);
    return n;
  }
  if (field.type === 'choice') {
    const choices = field.choices || [];
    if (!choices.includes(String(raw))) throw new Error(`${label}: one of ${choices.join(', ')}`);
    return String(raw);
  }
  return String(raw);
}

function applyFields(folder, current, values, today) {
  const out = { ...(current || {}) };
  const known = new Map((folder.fields || []).map((f) => [f.key, f]));
  for (const [k, v] of Object.entries(values || {})) out[k] = parseField(known.get(k) || { key: k, type: 'text' }, v, today);
  for (const f of folder.fields || []) {
    if (f.required && (out[f.key] === undefined || out[f.key] === null || out[f.key] === '')) throw new Error(`${folder.name} needs ${f.label || f.key}`);
  }
  return out;
}

// [waitsNow, back]: whether an open need waits on you today, and whether it came back from a folder with an "until" date.
function itemState(item, foldersById, today) {
  const fid = folderOf(item);
  const folder = fid ? foldersById.get(fid) : null;
  if (!folder) return [true, false];
  if (folder.until) {
    const when = ((item.fields || {})[fid] || {})[folder.until] || '';
    return !when || when <= today ? [true, true] : [false, false];
  }
  return [folder.counts !== false, false];
}

function itemFlags(item, foldersById, openRefs, today) {
  const blocked = (item.depends_on || []).filter((d) => openRefs.has(d) && openRefs.get(d).id !== item.id).map((d) => openRefs.get(d).id);
  const folder = foldersById.get(folderOf(item));
  return {
    folder: folder ? folder.id : '', blocked_by: blocked,
    overdue: Boolean(item.due) && item.due < today, back: itemState(item, foldersById, today)[1],
  };
}

function itemOrder(a, b) {
  const ra = PRIORITY_RANK[a.priority || 'normal'] ?? 2;
  const rb = PRIORITY_RANK[b.priority || 'normal'] ?? 2;
  if (ra !== rb) return ra - rb;
  const ca = String(a.created || '');
  const cb = String(b.created || '');
  return ca < cb ? -1 : ca > cb ? 1 : 0;
}

// Each folder with the number of needs in it, how many came back (an "until" folder), and its sessions.
function folderCounts(home, folders, openItems, today, sessionFolders) {
  const counts = new Map(folders.map((f) => [f.id, [0, 0, 0]]));
  const byId = new Map(folders.map((f) => [f.id, f]));
  for (const it of openItems) {
    const c = counts.get(folderOf(it));
    if (!c) continue;
    c[0] += 1;
    if (itemState(it, byId, today)[1]) c[1] += 1;
  }
  for (const it of readDir(path.join(home, 'items', 'resolved'))) {
    const c = counts.get(folderOf(it));
    if (c) c[0] += 1;
  }
  for (const r of (sessionFolders || new Map()).values()) {
    const c = counts.get(r.folder || '');
    if (c) c[2] += 1;
  }
  return folders.map((f) => ({
    id: f.id, name: f.name || f.id, color: f.color || '', icon: f.icon || 'folder',
    count: counts.get(f.id)[0], back: counts.get(f.id)[1], sessions: counts.get(f.id)[2],
  }));
}

// A folder and the needs in it: an "until" folder by that date, resolved folders newest first, others by priority, then age.
function folderItems(home, ref, today) {
  const folders = loadFolders(readJson(path.join(home, 'config.json')) || {});
  const folder = findFolder(folders, ref);
  if (!folder) throw new Error(`no folder "${ref}"`);
  if (folder.resolves) {
    const items = readDir(path.join(home, 'items', 'resolved')).filter((it) => folderOf(it) === folder.id);
    items.sort((a, b) => parseIso(b.resolved || b.updated) - parseIso(a.resolved || a.updated));
    return { folder, items };
  }
  const items = readDir(path.join(home, 'items', 'open')).filter((it) => folderOf(it) === folder.id);
  if (folder.until) {
    const when = (it) => String(((it.fields || {})[folder.id] || {})[folder.until] || '');
    const cmp = (x, y) => (x < y ? -1 : x > y ? 1 : 0);
    items.sort((a, b) => cmp(when(a), when(b)) || cmp(String(a.created || ''), String(b.created || '')));
  } else {
    items.sort(itemOrder);
  }
  return { folder, items, today: today || todayIso() };
}

function findItemFile(home, id) {
  for (const status of ['open', 'resolved']) {
    const file = path.join(home, 'items', status, `${safeName(id)}.json`);
    const item = readJson(file);
    if (item) return { status, file, item };
  }
  return null;
}

function writeItem(home, found, item, target) {
  writeJsonAtomic(found.file, item);
  if (found.status !== target) {
    const dst = path.join(home, 'items', target, `${safeName(item.id)}.json`);
    fs.mkdirSync(path.dirname(dst), { recursive: true });
    renameRetry(found.file, dst);
  }
  return item;
}

// Puts a need in a folder ("inbox" takes it out). Done and Archived resolve it; any other folder keeps it open.
// Done records the option chosen (option), else the need's default; Delayed records the default for now.
// note: a note given with the move (it becomes the need's note, and goes to the agent with the signal).
// own: the agent of the need's session made the move itself, so it is not told back.
// A need already done that moves to Done again with no option keeps its picked option (keep: false gives it its
// default, as an Undo that puts back a default choice needs).
function moveToFolder(home, id, folderRef, values, by = 'you', today, { option, note, own = false, keep = true } = {}) {
  const found = findItemFile(home, id);
  if (!found) return null;
  const folders = loadFolders(readJson(path.join(home, 'config.json')) || {});
  const foldersById = new Map(folders.map((f) => [f.id, f]));
  const toInbox = !folderRef || String(folderRef).toLowerCase() === INBOX;
  const folder = toInbox ? null : findFolder(folders, folderRef);
  if (!toInbox && !folder) throw new Error(`no folder "${folderRef}"`);
  const it = found.item;
  checkOption(it, option, Boolean(folder && folder.resolves === 'done'));
  const before = itemPlace(it, foldersById);
  const now = isoNow();
  if (folder) {
    it.fields = it.fields || {};
    it.fields[folder.id] = applyFields(folder, it.fields[folder.id], values, today);
  }
  it.folder = folder ? folder.id : '';
  let target = 'open';
  if (folder && folder.resolves) {
    Object.assign(it, { status: folder.resolves, resolved: it.resolved || now, resolved_by: by });
    const mine = it.fields[folder.id];
    if (mine.note || mine.reason) it.note = mine.note || mine.reason;
    target = 'resolved';
  } else {
    it.status = 'open';
    delete it.resolved;
  }
  if (note !== undefined && note !== null) it.note = String(note);
  const here = folder ? it.fields[folder.id] : {};
  const said = note ? String(note) : String(here.note || here.reason || ''); // this move's note, for the agent
  const fieldsShown = Object.entries(here).filter(([, v]) => v !== '').map(([k, v]) => `${k}=${v}`).join(', ');
  const shown = [fieldsShown, setChoice(it, foldersById, option, by, now, keep && before === 'done')].filter(Boolean).join('; ');
  it.updated = now;
  if (!Array.isArray(it.history)) it.history = [];
  it.history.push({ at: now, what: `moved to ${folder ? folder.name : 'Inbox'} by ${by}${shown ? ` (${shown})` : ''}` });
  writeItem(home, found, it, target);
  signalAgent(home, it, before, foldersById, by, now, { note: said, own });
  return it;
}

function linkItem(home, id, dependsOn = [], relatedTo = [], remove = false, by = 'you') {
  const found = findItemFile(home, id);
  if (!found) return null;
  const it = found.item;
  for (const [name, refs] of [['depends_on', dependsOn], ['related_to', relatedTo]]) {
    let current = Array.isArray(it[name]) ? [...it[name]] : [];
    for (const r of refs) {
      if (remove) current = current.filter((x) => x !== r);
      else if (!current.includes(r) && r !== it.id && r !== it.key) current.push(r);
    }
    it[name] = current;
  }
  const now = isoNow();
  it.updated = now;
  if (!Array.isArray(it.history)) it.history = [];
  it.history.push({ at: now, what: `links ${remove ? 'removed' : 'set'} by ${by}` });
  return writeItem(home, found, it, found.status);
}

// Changes a need's priority, due date ('none' clears it), note, or its link lists (replaced as given).
function editItem(home, id, changes, by = 'you') {
  const found = findItemFile(home, id);
  if (!found) return null;
  const it = found.item;
  if (changes.note !== undefined) it.note = String(changes.note);
  for (const k of ['depends_on', 'related_to']) {
    if (changes[k] !== undefined) it[k] = [...new Set((changes[k] || []).map(String).filter((x) => x && x !== it.id && x !== it.key))];
  }
  if (changes.priority !== undefined) {
    if (!PRIORITIES.includes(changes.priority)) throw new Error(`priority must be one of ${PRIORITIES.join(', ')}`);
    it.priority = changes.priority;
  }
  if (changes.due !== undefined) {
    const d = String(changes.due).trim().toLowerCase();
    it.due = d === '' || d === 'none' ? '' : parseDate(changes.due);
  }
  const now = isoNow();
  it.updated = now;
  if (!Array.isArray(it.history)) it.history = [];
  it.history.push({ at: now, what: `edited by ${by}` });
  return writeItem(home, found, it, found.status);
}

// Attaches a need to a session (a need added without one, for example), as `edit --session` does.
function attachItem(home, id, sessionId, by = 'you') {
  const found = findItemFile(home, id);
  if (!found) return null;
  const s = readJson(path.join(home, 'sessions', `${safeName(sessionId)}.json`));
  if (!s || !s.id) throw new Error(`no session "${sessionId}"`);
  const it = found.item;
  it.session = s.id;
  const now = isoNow();
  it.updated = now;
  if (!Array.isArray(it.history)) it.history = [];
  it.history.push({ at: now, what: `attached to session ${s.label || '?'} (${s.id.slice(0, 8)}) by ${by}` });
  return writeItem(home, found, it, found.status);
}

// ------------------------------------------------------------------ options, choices, signals to the agent (same rules as waiting_on_you.py)

function folderMap(home) { return new Map(loadFolders(readJson(path.join(home, 'config.json')) || {}).map((f) => [f.id, f])); }

// The options a need offers, in order. Entries that are not text (a hand edit) are skipped.
function itemOptions(it) {
  const out = [];
  for (const x of Array.isArray(it && it.options) ? it.options : []) if (typeof x === 'string' && x && !out.includes(x)) out.push(x);
  return out;
}

// The option that applies when the user marks the need done without choosing; '' when it has none.
function itemDefault(it) {
  const d = it && it.default;
  return typeof d === 'string' && d && itemOptions(it).includes(d) ? d : '';
}

// An option is chosen only when a need is done, and only one of its own options (checked before any write).
function checkOption(it, option, done) {
  if (option === undefined || option === null) return;
  if (!done) throw new Error('an option is chosen only when a need is done');
  if (!itemOptions(it).includes(option)) throw new Error(`not an option of this need: "${option}" (its options: ${itemOptions(it).join(', ') || 'none'})`);
}

// Where a need stands for its agent: open, delayed (in a folder with an "until" date), done, dismissed or archived.
function itemPlace(it, foldersById) {
  const status = it.status || 'open';
  if (status !== 'open') return status === 'done' || status === 'dismissed' ? status : 'archived';
  const folder = foldersById.get(folderOf(it));
  return folder && folder.until ? 'delayed' : 'open';
}

// The date a need in an "until" folder (Delayed) comes back; '' when none.
function folderUntil(it, foldersById) {
  const fid = folderOf(it);
  const folder = foldersById.get(fid) || {};
  const values = (it.fields || {})[fid];
  return folder.until && values && typeof values === 'object' && !Array.isArray(values) ? String(values[folder.until] || '') : '';
}

// The need's `choice` for where it stands now: done with the option picked ("picked"), else with its default
// ("default"); delayed with its default for now ("for-now", until the folder's date). Anywhere else, or with
// no default, it has none. Returns a few words for the history ('' when it has none).
// keep: the need was done before this move (a move within Done), so a picked choice stays as it is when no option
// is given, while it is still one of its options.
function setChoice(it, foldersById, option, by, now, keep = false) {
  const place = itemPlace(it, foldersById);
  const def = itemDefault(it);
  const prev = it.choice;
  if (keep && place === 'done' && (option === undefined || option === null) && prev && typeof prev === 'object'
    && prev.how === 'picked' && itemOptions(it).includes(prev.option)) return choiceWords(prev);
  let choice = null;
  if (place === 'done' && (option || def)) choice = { option: option || def, how: option ? 'picked' : 'default' };
  else if (place === 'delayed' && def) choice = { option: def, how: 'for-now', until: folderUntil(it, foldersById) };
  if (!choice) { delete it.choice; return ''; }
  Object.assign(choice, { at: now, by });
  it.choice = choice;
  return choiceWords(choice);
}

function choiceWords(choice) {
  if (!choice || typeof choice !== 'object' || !choice.option) return '';
  return `option "${choice.option}"${choice.how === 'for-now' ? ' for now' : ''}, ${choice.how === 'picked' ? 'chosen' : 'the default'}`;
}

// Whether this process runs in the need's own session ($WAITING_ON_YOU_SESSION): its agent made the change.
function writerIsAgent(it) {
  const env = process.env.WAITING_ON_YOU_SESSION || '';
  return Boolean(env) && safeName(env) === safeName(it.session || '');
}

function signalFile(home, sid, id) { return path.join(home, 'signals', safeName(sid), `${safeName(id)}.json`); }

function readSignal(home, sid, id) {
  const s = sid ? readJson(signalFile(home, sid, id)) : null;
  return s && typeof s === 'object' && !Array.isArray(s) ? s : null;
}

// What the agent of a need last knew from its signal file: the event it was last told, or made itself ('' when
// none, or when it last knew that the need is back in the list). A pending signal keeps it in `known`.
function signalKnown(old) {
  if (!old || typeof old !== 'object' || Array.isArray(old)) return '';
  if (old.told) return typeof old.event === 'string' && old.event !== 'reopened' ? old.event : '';
  return typeof old.known === 'string' ? old.known : '';
}

// Writes the signal that tells the need's session agent what happened to the need: done, dismissed, archived,
// delayed, or back in the list (reopened). One file per need holds the latest; it is pending until a hook (or
// `decisions`) tells the agent, and `known` keeps what the agent last knew meanwhile. A change the agent made
// itself (own, or $WAITING_ON_YOU_SESSION) is written as told. A need back in the list is told only when the agent
// knew something else about it; else its untold signal is withdrawn. note: the note given with this change.
function signalAgent(home, it, before, foldersById, by, now, { note = '', own = false } = {}) {
  const sid = it.session || '';
  const after = itemPlace(it, foldersById);
  if (!sid || (before === 'open' && after === 'open')) return null;
  const file = signalFile(home, sid, it.id);
  const old = readSignal(home, sid, it.id);
  const mine = own || writerIsAgent(it);
  const known = signalKnown(old);
  const signal = { session: sid, item: it.id, key: it.key || '', title: it.title || '' };
  if (after === 'open') {
    if (!known) {
      if (!old) return null; // its agent never heard of a change to this need: nothing to take back
      Object.assign(signal, { event: 'reopened', pending: false, told: '', known: '' }); // withdrawn
    } else {
      Object.assign(signal, { event: 'reopened', was: known, pending: !mine, told: mine ? now : '', known });
    }
  } else {
    Object.assign(signal, { event: after, pending: !mine, told: mine ? now : '', known });
    if (it.choice && typeof it.choice === 'object' && !Array.isArray(it.choice)) signal.choice = it.choice;
    if (after === 'delayed') signal.until = folderUntil(it, foldersById);
    if (note) signal.note = String(note).slice(0, 300);
  }
  Object.assign(signal, { by, at: now });
  writeJsonAtomic(file, signal);
  return signal;
}

// The signals a session's agent has not been told yet, oldest first.
function pendingSignals(home, sid) {
  const at = (s) => String(s.at || '');
  return readDir(path.join(home, 'signals', safeName(sid))).filter((s) => s.pending === true)
    .sort((a, b) => (at(a) < at(b) ? -1 : at(a) > at(b) ? 1 : 0));
}

// ------------------------------------------------------------------ session folders (same rules as waiting_on_you.py)

function sessionFolderFile(home, sid) { return path.join(home, 'session-folders', `${safeName(sid)}.json`); }

// session id -> its folder record ({ session, folder, fields, note, history }); hooks never write these.
// A record without a session id is skipped; a `folder` that is not text, or `fields` that are not an object, read as empty.
function loadSessionFolders(home) {
  const out = new Map();
  for (const r of readDir(path.join(home, 'session-folders'))) {
    if (typeof r.session !== 'string' || !r.session) continue;
    if (typeof r.folder !== 'string') r.folder = '';
    if (!r.fields || typeof r.fields !== 'object' || Array.isArray(r.fields)) r.fields = {};
    out.set(r.session, r);
  }
  return out;
}

// [shows, back] for an idle session: in Done or Archived, in a folder that does not count, or in Delayed
// before its date, it stays out of the list; it is back when the date has come.
function sessionFolderState(record, foldersById, today) {
  const fid = (record && record.folder) || '';
  const folder = fid ? foldersById.get(fid) : null;
  if (!folder) return [true, false];
  if (folder.resolves) return [false, false];
  if (folder.until) {
    const values = (record.fields || {})[fid];
    const when = values && typeof values === 'object' && !Array.isArray(values) ? String(values[folder.until] || '') : '';
    return !when || when <= today ? [true, true] : [false, false];
  }
  return [folder.counts !== false, false];
}

// The sessions recorded in a folder, newest first.
function folderSessions(home, folderId) {
  return [...loadSessionFolders(home).values()].filter((r) => r.folder === folderId)
    .sort((a, b) => parseIso(b.updated) - parseIso(a.updated));
}

// Puts a whole session in a folder: every open need of it moves there with the same values (and the note,
// priority and due date when given), and the session is recorded in session-folders/. "inbox" takes it out.
// Everything is checked before anything is written.
// picks: need id -> the option chosen for it, when the folder is Done.
function moveSessionToFolder(home, sessionId, folderRef, values, { note, priority, due, by = 'you', today, picks = {} } = {}) {
  const s = readJson(path.join(home, 'sessions', `${safeName(sessionId)}.json`));
  if (!s || !s.id) throw new Error(`no session "${sessionId}"`);
  const sid = s.id;
  const folders = loadFolders(readJson(path.join(home, 'config.json')) || {});
  const toInbox = !folderRef || String(folderRef).trim().toLowerCase() === INBOX;
  const folder = toInbox ? null : findFolder(folders, folderRef);
  if (!toInbox && !folder) throw new Error(`no folder "${folderRef}"`);
  if (priority && !PRIORITIES.includes(priority)) throw new Error(`priority must be one of ${PRIORITIES.join(', ')}`);
  let dueValue;
  if (due !== undefined && due !== null) {
    const d = String(due).trim().toLowerCase();
    dueValue = d === '' || d === 'none' ? 'none' : parseDate(due, today);
  }
  const file = sessionFolderFile(home, sid);
  let record = readJson(file);
  if (!record || typeof record !== 'object' || Array.isArray(record)) record = { session: sid, folder: '', fields: {}, note: '', history: [] };
  if (!record.fields || typeof record.fields !== 'object' || Array.isArray(record.fields)) record.fields = {};
  let shared = null;
  const current = folder ? record.fields[folder.id] : null;
  if (folder) shared = record.fields[folder.id] = applyFields(folder, current && typeof current === 'object' && !Array.isArray(current) ? current : undefined, values, today);
  const changes = {};
  if (priority) changes.priority = priority;
  if (dueValue !== undefined) changes.due = dueValue;
  const given = note !== undefined && note !== null ? String(note) : undefined;
  const needs = readDir(path.join(home, 'items', 'open')).filter((it) => it.session === sid);
  for (const it of needs) checkOption(it, picks[it.id], Boolean(folder && folder.resolves === 'done'));
  const moved = [];
  for (const it of needs) {
    moveToFolder(home, it.id, folder ? folder.id : INBOX, shared, by, today, { option: picks[it.id], note: given });
    if (Object.keys(changes).length) editItem(home, it.id, changes, by);
    moved.push(it.id);
  }
  const now = isoNow();
  Object.assign(record, { session: sid, folder: folder ? folder.id : '', updated: now });
  if (given !== undefined) record.note = given;
  if (!Array.isArray(record.history)) record.history = [];
  record.history.push({ at: now, what: `moved to ${folder ? folder.name : 'Inbox'} by ${by} (${moved.length} needs)` });
  writeJsonAtomic(file, record);
  return { record, moved };
}

function slug(text) { return String(text).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'folder'; }

// KEY[:TYPE[:LABEL]][!]; TYPE is text, date, number or choice=a|b|c; "!" makes it required.
function parseFieldSpec(spec) {
  let s = String(spec).trim();
  const required = s.endsWith('!');
  if (required) s = s.slice(0, -1);
  const parts = s.split(':');
  const key = (parts[0] || '').trim();
  let type = (parts[1] || '').trim() || 'text';
  const label = parts.slice(2).join(':').trim() || (key.charAt(0).toUpperCase() + key.slice(1).replace(/_/g, ' '));
  let choices = null;
  if (type.startsWith('choice=')) { choices = type.slice(7).split('|').filter(Boolean); type = 'choice'; }
  if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(key) || !FIELD_TYPES.includes(type) || (type === 'choice' && !choices.length)) {
    throw new Error(`bad field "${spec}": use KEY[:TYPE[:LABEL]][!], TYPE text, date, number or choice=a|b`);
  }
  const field = { key, label, type };
  if (required) field.required = true;
  if (choices) field.choices = choices;
  return field;
}

// Adds a user folder to config.json (built-in ids and existing ids are refused).
// A reminder to add project docs, for a project in the list that has none and has not turned it off.
// It shows under the project and does not count as waiting on you (same rule as waiting_on_you.py).
function docsReminders(entry, conf) {
  if (entry.name === '?' || (conf && conf.docs && Object.keys(conf.docs).length) || (conf && conf.docs_reminder === false)) return [];
  return [{ id: `docs:${entry.name}`, kind: 'docs', title: `Add project docs for ${entry.name}`, project: entry.name, root: entry.root || '' }];
}

// The usable project entries of config.json: objects (anything else, from a hand edit, is skipped).
function projectConfs(cfg) {
  return (cfg && Array.isArray(cfg.projects) ? cfg.projects : []).filter((p) => p && typeof p === 'object' && !Array.isArray(p));
}

// config.json for a writer: refuses a file that is not a JSON object or whose "projects" is not a list.
function configForWrite(file) {
  const cfg = readJsonStrict(file) || {};
  if (typeof cfg !== 'object' || Array.isArray(cfg)) throw new Error(`${file} is not a JSON object; fix it first (nothing was changed)`);
  if (cfg.projects !== undefined && cfg.projects !== null && !Array.isArray(cfg.projects)) {
    throw new Error(`${file}: "projects" is not a list; fix it first (nothing was changed)`);
  }
  if (!Array.isArray(cfg.projects)) cfg.projects = [];
  return cfg;
}

// Changes one project in config.json (made when missing); an unreadable config.json is never overwritten.
function updateProject(home, name, root, change) {
  const file = path.join(home, 'config.json');
  const cfg = configForWrite(file);
  let proj = cfg.projects.find((x) => x && x.name === name);
  if (!proj) {
    proj = { name, root: cleanPath(root) };
    cfg.projects.push(proj);
  }
  change(proj);
  if (!cfg.version) cfg.version = 1;
  writeJsonAtomic(file, cfg);
  return proj;
}

function setProjectDocs(home, name, root, docs) {
  return updateProject(home, name, root, (proj) => { proj.docs = { ...(proj.docs || {}), ...docs }; });
}

function setDocsReminder(home, name, root, on) {
  return updateProject(home, name, root, (proj) => { proj.docs_reminder = Boolean(on); });
}

function addFolder(home, { name, color = '', icon = 'folder', description = '', counts = true, fields = [] }) {
  const file = path.join(home, 'config.json');
  const cfg = configForWrite(file);
  if (!Array.isArray(cfg.folders)) cfg.folders = [];
  const id = slug(name);
  if (findFolder(loadFolders(cfg), id) || findFolder(loadFolders(cfg), name)) throw new Error(`folder "${name}" exists`);
  const entry = { id, name, color, icon, description, counts, fields };
  cfg.folders.push(entry);
  if (!cfg.version) cfg.version = 1;
  writeJsonAtomic(file, cfg);
  return entry;
}

function buildView(home, { idleHours = 12, now = Date.now(), today = todayIso() } = {}) {
  const cfg = readJson(path.join(home, 'config.json')) || {};
  const confs = projectConfs(cfg);
  const sessions = new Map(readDir(path.join(home, 'sessions')).filter((s) => s.id).map((s) => [s.id, s]));
  const allOpen = readDir(path.join(home, 'items', 'open'));
  const folders = loadFolders(cfg);
  const foldersById = new Map(folders.map((f) => [f.id, f]));
  const openRefs = new Map();
  for (const it of allOpen) {
    openRefs.set(it.id, it);
    if (it.key && !openRefs.has(it.key)) openRefs.set(it.key, it);
  }
  const items = allOpen
    .filter((it) => itemState(it, foldersById, today)[0])
    .map((it) => ({ ...it, _flags: itemFlags(it, foldersById, openRefs, today) }));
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
  const sessionFolders = loadSessionFolders(home);
  for (const [sid, s] of sessions) {
    const state = effectiveState(s);
    const its = (bySession.get(sid) || []).sort(itemOrder);
    const recent = now - parseIso(s.updated) < idleMs;
    const [shows, back] = sessionFolderState(sessionFolders.get(sid), foldersById, today);
    if (!(its.length || state === 'permission' || back || (state === 'waiting' && recent && shows))) continue;
    const e = entryFor(s.project || '?', s.root);
    const record = sessionFolders.get(sid) || {};
    e.sessions.push({ session: s, state, items: its, folder: foldersById.has(record.folder) ? record.folder : '', back, decisions: pendingSignals(home, sid).length });
    e.count += its.length + (state === 'permission' ? 1 : 0);
  }
  for (const it of bySession.get('') || []) {
    const e = entryFor(it.project || '?', '');
    let orphan = e.sessions.find((x) => !x.session.id);
    if (!orphan) {
      orphan = { session: { id: '', label: 'no session', title: '', project: e.name }, state: 'none', items: [], decisions: 0 };
      e.sessions.push(orphan);
    }
    orphan.items.push(it);
    orphan.items.sort(itemOrder);
    e.count += 1;
  }
  for (const e of projects.values()) {
    e.sessions.sort((a, b) => (STATE_ORDER[a.state] ?? 5) - (STATE_ORDER[b.state] ?? 5)
      || b.items.length - a.items.length
      || parseIso(b.session.updated) - parseIso(a.session.updated));
  }
  for (const e of projects.values()) e.reminders = docsReminders(e, e.conf);
  const list = [...projects.values()].sort((a, b) => b.count - a.count || lowerCompare(a.name, b.name));
  return {
    count: list.reduce((n, p) => n + p.count, 0), projects: list, confs, known: sessions.size + allOpen.length,
    folders: folderCounts(home, folders, allOpen, today, sessionFolders), folderDefs: folders, today,
  };
}

function summarize(view) {
  return {
    count: view.count,
    projects: view.projects.map((p) => ({
      name: p.name,
      count: p.count,
      reminders: (p.reminders || []).map((r) => r.id),
      sessions: p.sessions.map((e) => ({
        id: e.session.id || '', state: e.state, items: e.items.map((i) => i.id), folder: e.folder || '', back: Boolean(e.back),
        decisions: e.decisions || 0,
      })),
    })),
    folders: Object.fromEntries((view.folders || []).map((f) => [f.id, [f.count, f.back, f.sessions || 0]])),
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

// Done records the option chosen (option), else the need's default; its session's agent is told (signals/).
function resolveItem(home, id, outcome, note, by = 'you', option) {
  const foldersById = folderMap(home);
  let before = 'open';
  const it = moveItem(home, id, 'open', 'resolved', (cur, now) => {
    checkOption(cur, option, outcome === 'done');
    before = itemPlace(cur, foldersById);
    Object.assign(cur, { status: outcome, note: note || '', resolved: now, resolved_by: by, folder: RESOLVED_FOLDER[outcome] || 'archived' });
    const words = setChoice(cur, foldersById, option, by, now);
    cur.history.push({ at: now, what: `${outcome} by ${by}${words ? ` (${words})` : ''}${note ? `: ${note}` : ''}` });
  });
  if (it) signalAgent(home, it, before, foldersById, by, it.updated, { note: note || '' });
  return it;
}

function reopenItem(home, id, by = 'you') {
  const foldersById = folderMap(home);
  let before = 'open';
  const it = moveItem(home, id, 'resolved', 'open', (cur, now) => {
    before = itemPlace(cur, foldersById);
    cur.status = 'open';
    cur.folder = '';
    delete cur.resolved;
    setChoice(cur, foldersById, undefined, by, now);
    cur.history.push({ at: now, what: `reopened by ${by}` });
  });
  if (it) signalAgent(home, it, before, foldersById, by, it.updated);
  return it;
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
  STATE_ORDER, defaultHome, readJson, readJsonStrict, readDir, safeName, isoNow, parseIso, age, cleanPath, pathKey,
  resolveLink, effectiveState, buildView, summarize, globToRegex, listDocs, moveItem, resolveItem,
  reopenItem, installCore, versionOf, colorId, fillTemplate, badgeText, docsReminders, setProjectDocs, setDocsReminder,
  PRIORITIES, BUILTIN_FOLDERS, INBOX, todayIso, parseDate, loadFolders, findFolder, folderOf, parseField, applyFields,
  itemState, itemFlags, itemOrder, folderCounts, folderItems, moveToFolder, linkItem, editItem, parseFieldSpec, addFolder, slug,
  loadSessionFolders, sessionFolderState, folderSessions, moveSessionToFolder, attachItem, projectConfs,
  itemOptions, itemDefault, checkOption, itemPlace, folderUntil, setChoice, choiceWords, signalAgent, readSignal, pendingSignals,
};
